import {test} from 'node:test';
import assert from 'node:assert/strict';
import * as crypto from 'node:crypto';
import {ZodError} from 'zod';
import {PGlite} from '@electric-sql/pglite';
import {loadWithMocks} from '../module-fixture.ts';
import * as contract from '../../lib/agent-contract.ts';
import * as view from '../../lib/agent-view.ts';
import * as slots from '../../lib/agent-slots.ts';
import * as availability from '../../lib/availability.ts';
import * as access from '../../lib/calendar-access.ts';
import * as invitation from '../../lib/calendar-invitation.ts';
import * as calendarData from '../../lib/calendar-data.ts';
import * as eventPayload from '../../lib/google-event-payload.ts';
import * as vault from '../../lib/token-vault.ts';
import * as slackContext from '../../lib/slack-context.ts';
import * as discordContext from '../../lib/discord-context.ts';
import * as slackClient from '../../lib/slack-client.ts';
import * as slackSecurity from '../../lib/slack-security.ts';
import * as slackWorkflowBooking from '../../lib/slack-booking-flow.ts';
import * as slackSlotPrompt from '../../lib/slack-slot-prompt.ts';
import * as slackConnectPrompt from '../../lib/slack-connect-prompt.ts';
import * as slackAttendancePolicy from '../../lib/slack-attendance-policy.ts';
import * as slackProposal from '../../lib/slack-proposal.ts';
import * as slackWhen from '../../lib/slack-meeting-when.ts';
import * as slackNoticeText from '../../lib/slack-booking-notice-text.ts';
import {slackBookingNoticesSchema} from '../../db/slack-booking-notices-schema.mjs';

const base='https://wharf.example.test', clock='2030-01-07T16:00:00.000Z';
const workspace={teamId:'TWHARF',botUserId:'UWHARF',botToken:'fixture-bot-token'};
const channel='CWHARF', humans=['UALPHA','UBRAVO','UCHARLIE'];
const signingKey='fixture-not-a-slack-secret';
const signedTime=String(Date.parse(clock)/1000);
const thread=String(Number(signedTime)-2)+'.000001', mentionTime=String(Number(signedTime)-1)+'.000002';
const day='2030-01-08', busy=[{start:day+'T16:00:00.000Z',end:day+'T16:30:00.000Z'}];
const emails=['alpha@example.test','bravo@example.test','charlie@example.test'];
const load=<T=any>(path:string,mocks:Record<string,unknown>)=>loadWithMocks<T>(new URL(path,import.meta.url),mocks);

// Route-to-provider eval: real webhook, queued worker, roster, availability,
// authorization, SQL outbox and delivery. PGlite uses a minimal schema shaped
// like production. External Slack/model/Google responses never leave the test.
test('Slack mention proposes a shared time and only the requester can book it once',async t=>{
 t.mock.timers.enable({apis:['Date'],now:new Date(clock)});
 const env:Record<string,string|undefined>={SLACK_SIGNING_SECRET:signingKey,SLACK_APP_ID:undefined,SLACK_INTERPRETER:undefined,GOOGLE_TOKEN_ENCRYPTION_KEY:'1'.repeat(64)};
 for(const [name,value] of Object.entries(env)){
  const original=process.env[name];
  if(value===undefined)delete process.env[name];else process.env[name]=value;
  t.after(()=>{if(original===undefined)delete process.env[name];else process.env[name]=original});
 }
 const db=new PGlite();
 t.after(()=>db.close());
 await db.exec(`
 CREATE FUNCTION public.now() RETURNS timestamptz LANGUAGE SQL STABLE AS $$ SELECT '2030-01-07T16:00:00Z'::timestamptz $$;
 SET search_path=public,pg_catalog;
 CREATE TABLE requests(id text PRIMARY KEY,constraints text NOT NULL,created_at text NOT NULL,planner_key text NOT NULL UNIQUE,agent_request_id text,agent_input_hash text,revision integer DEFAULT 0,final_time jsonb,owner_session text,planner_name text);
 CREATE TABLE request_invitees(meeting_id text REFERENCES requests(id),id text,name text,position integer,token_hash text,google_sub text,PRIMARY KEY(meeting_id,id),UNIQUE(meeting_id,google_sub));
 CREATE TABLE attendees(meeting_id text REFERENCES requests(id),google_sub text,name text,busy jsonb,captured_at timestamptz DEFAULT now(),email text,PRIMARY KEY(meeting_id,google_sub));
 CREATE TABLE sessions(id text PRIMARY KEY,google_sub text,name text,email text,expires_at timestamptz);
 CREATE TABLE agent_calendar_authorizations(meeting_id text PRIMARY KEY,participant_id text,token_hash text,authorized_at timestamptz,authorized_sub text,FOREIGN KEY(meeting_id,participant_id) REFERENCES request_invitees(meeting_id,id));
 CREATE TABLE google_meeting_events(meeting_id text PRIMARY KEY REFERENCES requests(id),organizer_sub text,event_id text,payload jsonb,delivered_at timestamptz,lease_until timestamptz,html_link text,last_error text);
 CREATE TABLE slack_jobs(id text PRIMARY KEY,payload jsonb,status text DEFAULT 'pending',created_at timestamptz DEFAULT now(),lease_until timestamptz,attempts integer DEFAULT 0);
 CREATE TABLE slack_context(team_id text,channel_id text,thread_ts text,user_id text,messages jsonb,proposal jsonb,updated_at timestamptz DEFAULT now(),PRIMARY KEY(team_id,channel_id,thread_ts,user_id));
 CREATE TABLE slack_meetings(id text PRIMARY KEY,team_id text,channel_id text,thread_ts text,organizer_id text,draft jsonb,meeting_id text,key_cipher text,created_at timestamptz DEFAULT now(),pending_booking boolean DEFAULT false,ready_notified boolean DEFAULT false,invitation_ts text,UNIQUE(team_id,channel_id,thread_ts));
 CREATE TABLE slack_google_accounts(team_id text,user_id text,session_id text REFERENCES sessions(id),google_sub text,PRIMARY KEY(team_id,user_id));
 `);
 for(const statement of slackBookingNoticesSchema)await db.exec(statement);
 for(const [i,user] of humans.entries()){
  await db.query("INSERT INTO sessions VALUES($1,$2,$3,$4,now()+interval '1 day')",[`session-${i}`,user,user,emails[i]]);
  await db.query('INSERT INTO slack_google_accounts VALUES($1,$2,$3,$4)',[workspace.teamId,user,`session-${i}`,user]);
 }

 // Mirror Neon's lazy tagged queries: booking executes the query descriptors in one transaction.
 const sql=Object.assign((strings:TemplateStringsArray,...params:unknown[])=>{
  const query=strings.reduce((s,part,i)=>s+(i?'$'+i:'')+part,'');
  const run=async(connection:Pick<PGlite,'query'>)=> (await connection.query(query,params)).rows;
  return {run,then:(resolve:(rows:unknown[])=>void,reject:(reason:unknown)=>void)=>run(db).then(resolve,reject)};
 },{transaction:(queries:{run:(tx:Pick<PGlite,'query'>)=>Promise<unknown[]>}[])=>db.transaction(async tx=>{
  const results=[];for(const query of queries)results.push(await query.run(tx));return results;
 })});
 const hash=(s:string)=>crypto.createHash('sha256').update(s).digest('hex');
 const auth={sql:()=>sql,hash,keyMatches:(key:string,stored:string)=>stored==='sha256:'+hash(key),appUrl:()=>base,
  meeting:async(id:string)=>(await db.query('SELECT * FROM requests WHERE id=$1',[id])).rows[0]};
 const messages:Array<{method:string; body:Record<string,any>}>=[], unexpectedRequests:string[]=[];
 t.mock.method(globalThis,'fetch',async(url:string,options:RequestInit)=>{
  const target=new URL(url),method=target.pathname.slice('/api/'.length);
  if(target.origin!=='https://slack.com'){unexpectedRequests.push(url);throw Error('Unexpected fixture network destination: '+url)}
  assert.equal(new Headers(options.headers).get('authorization'),'Bearer '+workspace.botToken);
  if(method==='users.info'){
   const user=new URLSearchParams(String(options.body)).get('user');
   return Response.json({ok:true,user:{id:user,real_name:user,tz:'America/Denver',is_bot:user===workspace.botUserId}});
  }
  if(method==='conversations.members'){
   assert.equal(new URLSearchParams(String(options.body)).get('channel'),channel);
   return Response.json({ok:true,members:[...humans,workspace.botUserId]});
  }
  if(method==='chat.postEphemeral'||method==='chat.postMessage'){
   messages.push({method,body:JSON.parse(String(options.body))});
   return Response.json({ok:true,ts:`${signedTime}.${messages.length}`});
  }
  unexpectedRequests.push(method);throw Error('Unexpected Slack method: '+method);
 });
 const installs={
  slackInstallation:async(team:string)=>team===workspace.teamId?workspace:null,
  inSlackWorkspace:async(team:string,run:()=>unknown)=>{assert.equal(team,workspace.teamId);return slackContext.withSlackWorkspace(workspace,run)},
 };
 const api=load('../../lib/agent-api.ts',{'node:crypto':crypto,zod:{ZodError},'./auth':auth,'./agent-contract':contract,'./agent-slots':slots,'./agent-view':view});
 const participation=load('../../lib/meeting-participation.ts',{'./auth':auth,'./schedule-meeting-refresh':{scheduleMeetingRefresh:()=>{}},'./pending-meeting-store':{}});
 const postedEvents:eventPayload.GoogleEventPayload[]=[], freeBusyUsers:string[]=[];
 const provider={
  parseBusy:calendarData.parseBusy,
  google:()=>{
   let user='';
   return {
    setCredentials:({refresh_token}:{refresh_token:string})=>{user=refresh_token;assert.ok(humans.includes(user))},
    request:async({url,method,data,params}:{url:string;method:string;data:eventPayload.GoogleEventPayload;params?:{sendUpdates:string}})=>{
     const events='https://www.googleapis.com/calendar/v3/calendars/primary/events';
     if(url==='https://www.googleapis.com/calendar/v3/freeBusy'&&method==='POST'){
      freeBusyUsers.push(user);
      return {data:{calendars:{primary:{busy:user===humans[1]?busy:[]}}}};
     }
     assert.equal(user,humans[0]);
     if(url.startsWith(events+'/')&&method==='GET'){
      const found=postedEvents.find(event=>url===events+'/'+event.id);
      if(!found)throw {response:{status:404}};
      return {data:found};
     }
     assert.equal(url,events);assert.equal(method,'POST');assert.deepEqual(params,{sendUpdates:'all'});
     postedEvents.push(data);return {data:{...data,htmlLink:'https://calendar.google.com/calendar/event?eid=fixture'}};
    },
   };
  },
 };
 const connection={
  calendarConnection:async(sub:string)=>({refresh_token:vault.sealToken(sub,sub),granted_scopes:eventPayload.EVENT_SCOPE}),
  // Existing, opted-in fixture accounts have an initial empty free/busy snapshot;
  // the production refresh path below learns the conflict from the fake provider.
  joinWithSavedCalendar:async({id}:{id:string},sub:string,name:string,session:string,invitee:string)=>{
   await participation.persistCalendarSnapshot(id,sub,name,[],session,invitee);
   return true;
  },
 };
 const refresh=load('../../lib/agent-refresh.ts',{'./provider-connections':{providerConnection:async()=>null},'./auth':auth,'./agent-api':api,
  './calendar-connection':connection,'./google':provider,'./token-vault':vault,'./availability':availability,
  './calendar-intent':{captureAccountIntent:async()=>({expiresAt:'2030-01-07T16:02:00Z',accounts:[]}),runCalendarIntent:async(_:unknown,work:()=>unknown)=>work()}});
 const notice=load('../../lib/slack-booking-notice.ts',{'./slack-installations':installs,'./auth':auth,'./slack-client':slackClient,'./slack-booking-notice-text':slackNoticeText});
 const events=load('../../lib/google-meeting-events.ts',{'./slack-booking-notice':notice,'./auth':auth,'./calendar-connection':connection,'./google':provider,'./token-vault':vault,'./calendar-access':access,'./google-event-payload':eventPayload});
 const authz=load('../../lib/agent-calendar-authorization.ts',{'node:crypto':crypto,'./auth':auth,'./google-meeting-events':events,'./calendar-connection':connection,'./calendar-access':access,'./google-event-payload':eventPayload});
 const booking=load('../../lib/agent-booking.ts',{'./auth':auth,'./agent-api':api,'./agent-contract':contract,'./agent-calendar-authorization':authz,'./google-meeting-events':events,'./google-event-payload':eventPayload,'./agent-slots':slots,'./calendar-invitation':invitation});
 const attendance=load('../../lib/slack-attendance.ts',{'./slack-installations':installs,'./agent-api':api,'./agent-refresh':refresh,'./token-vault':vault,
  './slack-slot-prompt':slackSlotPrompt,'./slack-connect-prompt':slackConnectPrompt,'./slack-attendance-store':{},'./slack-attendance-policy':slackAttendancePolicy,'./auth':auth,'./calendar-connection':connection,'./slack-client':slackClient});
 const roster=load('../../lib/slack-roster.ts',{'./slack-client.ts':slackClient});
 const clarification=load('../../lib/slack-clarification.ts',{'./discord-context.ts':discordContext,'./slack-client.ts':slackClient});
 const workflow=load('../../lib/slack-workflow.ts',{
  './slack-installations':installs,'./slack-context':slackContext,'./slack-dismiss':{dismissSlackPrompt:async()=>{}},'./slack-proposal':slackProposal,
  './slack-jev-candidates':{},'./slack-jev':{},'./agent-contract':contract,'./agent-slots':slots,'./slack-clarification':clarification,
  './slack-roster':roster,'./slack-booking-flow':slackWorkflowBooking,'./agent-refresh':refresh,'./agent-calendar-authorization':authz,
  './slack-attendance':attendance,'./slack-meeting-when':slackWhen,'./slack-history':{slackHistory:async()=>'<@UBRAVO> replied to this thread'},
  './slack-meeting-name':{slackMeetingName:async()=>'Fixture planning'},'node:crypto':crypto,'./auth':auth,'./token-vault':vault,
  './agent-api':api,'./agent-booking':booking,'./slack-agent':{interpretOpenSlackRequest:async(text:string,zone:string,now:number)=>{
   assert.ok(text.includes('schedule 30 minutes'));assert.equal(zone,'America/Denver');assert.equal(now,Date.parse(clock));
   return {draft:{startDate:day,timezone:zone,durationMinutes:30,dayStart:'09:00',dayEnd:'11:00',openJoin:true}};
  }},'./slack-security':slackSecurity,'./slack-client':slackClient,
 });
 const jobs:Array<()=>Promise<void>>=[];
 const webhook=load('../../lib/slack-webhook.ts',{'./slack-installations':installs,'./slack-context':slackContext,'./slack-clarification':clarification,
  'node:crypto':crypto,'next/server':{after:(job:()=>Promise<void>)=>jobs.push(job)},'./auth':auth,'./slack-security':slackSecurity,'./slack-workflow':workflow});
 const eventsRoute=load<{POST:(req:Request)=>Promise<Response>}>('../../app/api/slack/events/route.ts',{'../../../../lib/slack-webhook':webhook});
 const actionsRoute=load<{POST:(req:Request)=>Promise<Response>}>('../../app/api/slack/interactions/route.ts',{'../../../../lib/slack-webhook':webhook});
 async function send(envelope:unknown,interactive=false){
  const encoded=JSON.stringify(envelope),body=interactive?new URLSearchParams({payload:encoded}).toString():encoded;
  const path=interactive?'interactions':'events';
  const signature='v0='+crypto.createHmac('sha256',signingKey).update(`v0:${signedTime}:${body}`).digest('hex');
  return (interactive?actionsRoute:eventsRoute).POST(new Request(`${base}/api/slack/${path}`,{method:'POST',body,headers:{
   'content-type':interactive?'application/x-www-form-urlencoded':'application/json','x-slack-signature':signature,'x-slack-request-timestamp':signedTime,
  }}));
 }
 async function drain(){
  while(jobs.length)await jobs.shift()!();
  assert.equal((await db.query("SELECT id FROM slack_jobs WHERE status<>'done'")).rows.length,0);
  assert.deepEqual(unexpectedRequests,[]);
 }
 async function nothingBooked(){
  assert.equal((await db.query('SELECT * FROM google_meeting_events')).rows.length,0);
  assert.deepEqual((await db.query('SELECT final_time FROM requests')).rows,[{final_time:null}]);
  assert.equal(postedEvents.length,0);
 }
 const mention={type:'event_callback',team_id:workspace.teamId,event_id:'EWHARF',event:{type:'app_mention',channel,user:humans[0],ts:mentionTime,thread_ts:thread,text:'<@UWHARF> schedule 30 minutes tomorrow between 9 and 11 am'}};
 assert.equal((await send(mention)).status,200);
 assert.equal((await send(mention)).status,200);
 assert.equal(messages.length,0,'Slack gets its acknowledgement before work starts');
 await drain();
 assert.deepEqual((await db.query('SELECT id FROM request_invitees ORDER BY id')).rows,humans.map(id=>({id})));
 assert.deepEqual((await db.query('SELECT thread_ts,organizer_id FROM slack_meetings')).rows,[{thread_ts:thread,organizer_id:humans[0]}]);
 assert.deepEqual([...freeBusyUsers].sort(),humans);
 assert.deepEqual((await db.query('SELECT attempts FROM slack_jobs')).rows,[{attempts:1}],'an exact delivery retry must not run another job');
 const suggestions=messages.flatMap(({body})=>body.blocks?.flatMap((block:{elements?:unknown[]})=>block.elements||[]).filter((item:{action_id:string})=>item.action_id==='wharf_book').map((button:{value:string})=>({recipient:body.user,value:button.value}))??[]);
 assert.equal(suggestions.length,1);
 assert.equal(suggestions[0].recipient,humans[0]);
 await nothingBooked();

 const button=(user:string,action_ts:string)=>({type:'block_actions',team:{id:workspace.teamId},channel:{id:channel},user:{id:user},actions:[{action_id:'wharf_book',action_ts,value:suggestions[0].value}]});
 assert.equal((await send(button(humans[1],signedTime+'.000003'),true)).status,200);
 await drain();
 assert.ok(messages.some(({body})=>body.user===humans[1]&&/Only the original requester/.test(body.text)));
 await nothingBooked();

 const chosen=button(humans[0],signedTime+'.000004');
 assert.equal((await send(chosen,true)).status,200);
 assert.equal((await send(chosen,true)).status,200);
 await drain();
 assert.equal((await send(button(humans[0],signedTime+'.000005'),true)).status,200);
 await drain();

 assert.equal(postedEvents.length,1,'exact retries and distinct requester re-clicks must not post another Google event');
 assert.equal(postedEvents[0].start.dateTime,day+'T16:30:00.000Z','the first candidate conflicts with a fetched free/busy interval');
 assert.equal(postedEvents[0].end.dateTime,day+'T17:00:00.000Z');
 assert.deepEqual(postedEvents[0].attendees.map(person=>person.email).sort(),emails.slice(1));
 assert.deepEqual((await db.query('SELECT event_id, delivered_at IS NOT NULL AS sent FROM google_meeting_events')).rows,[{event_id:postedEvents[0].id,sent:true}]);
 assert.equal(messages.filter(({method,body})=>method==='chat.postMessage'&&typeof body.client_msg_id==='string').length,1);
});
