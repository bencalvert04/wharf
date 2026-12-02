import * as crypto from 'node:crypto';
import {ZodError} from 'zod';
import {PGlite} from '@electric-sql/pglite';
import {loadWithMocks} from '../module-fixture.ts';
import * as contract from '../../lib/agent-contract.ts';
import * as agentView from '../../lib/agent-view.ts';
import {meetingSlots} from '../../lib/agent-slots.ts';
import {isSameOrigin} from '../../lib/request-origin.ts';

export const meetingLinkBase='https://wharf.example';
export const meetingLinkInput={startDate:'2035-01-08',timezone:'America/Denver'};
// Model only the route’s database boundary with disposable Postgres; never open Neon or call providers.
export async function meetingLinkFixture(){
 const database=new PGlite();
 try {
  await database.exec(`
  CREATE TABLE requests(id text PRIMARY KEY,constraints text NOT NULL,created_at text NOT NULL,planner_key text NOT NULL,agent_request_id text,agent_input_hash text,revision integer NOT NULL DEFAULT 0,final_time jsonb,owner_session text,planner_name text);
  CREATE UNIQUE INDEX requests_agent_idempotency ON requests(planner_key,agent_request_id) WHERE agent_request_id IS NOT NULL;
  CREATE UNIQUE INDEX requests_agent_key_scope ON requests(planner_key) WHERE agent_request_id IS NOT NULL;
  CREATE TABLE request_invitees(meeting_id text REFERENCES requests(id),id text,name text,position integer,token_hash text,google_sub text,PRIMARY KEY(meeting_id,id),UNIQUE(meeting_id,google_sub));
  CREATE TABLE attendees(meeting_id text REFERENCES requests(id),google_sub text,name text,busy jsonb,captured_at timestamptz DEFAULT now(),email text,PRIMARY KEY(meeting_id,google_sub));
  CREATE TABLE agent_calendar_authorizations(meeting_id text,participant_id text,authorized_at timestamptz,authorized_sub text);
  CREATE TABLE google_meeting_events(meeting_id text PRIMARY KEY REFERENCES requests(id),organizer_sub text NOT NULL,event_id text NOT NULL,payload jsonb NOT NULL,delivered_at timestamptz,html_link text,last_error text);
  CREATE TABLE sessions(id text,google_sub text,email text);
  CREATE TABLE slack_meetings(meeting_id text,draft jsonb);
  `);
  const sql=()=>async(strings:TemplateStringsArray,...values:unknown[])=>(await database.query(strings.reduce((s,p,i)=>s+(i?'$'+i:'')+p,''),values)).rows;
  const hash=(s:string)=>crypto.createHash('sha256').update(s).digest('hex');
  const auth={sql,hash,keyMatches:(key:string,stored:string)=>stored==='sha256:'+hash(key),appUrl:()=>meetingLinkBase,sameOrigin:(req:Request)=>isSameOrigin(req,meetingLinkBase)};
  const api=loadWithMocks<any>(new URL('../../lib/agent-api.ts',import.meta.url),{'node:crypto':crypto,zod:{ZodError},'./auth':auth,'./agent-contract':contract,'./agent-slots':{meetingSlots},'./agent-view':agentView});
  const links=loadWithMocks<any>(new URL('../../lib/agent-meeting-link.ts',import.meta.url),{'node:crypto':crypto,'./agent-api':api,'./agent-contract':contract});
  const discovery=loadWithMocks<any>(new URL('../../lib/agent-discovery.ts',import.meta.url),{'./agent-contract.ts':contract});
  const route=loadWithMocks<{POST:(request:Request)=>Promise<Response>}>(new URL('../../app/api/v1/meeting-links/route.ts',import.meta.url),{'@/lib/agent-api':api,'@/lib/agent-meeting-link':links,'@/lib/auth':auth,'@/lib/agent-discovery':discovery});
  const participation=loadWithMocks<any>(new URL('../../lib/meeting-participation.ts',import.meta.url),{'./schedule-meeting-refresh':{scheduleMeetingRefresh:()=>{}},'./auth':auth,'./pending-meeting-store':{}});
  const post=(key:string|null,body:unknown=meetingLinkInput,headers:Record<string,string>={})=>route.POST(new Request(meetingLinkBase+'/api/v1/meeting-links',{method:'POST',headers:{'Content-Type':'application/json',...(key?{'Idempotency-Key':key}:{}),...headers},body:typeof body==='string'?body:JSON.stringify(body)}));
  return {database,post,participation};
 }catch(error){
  await database.close();
  throw error;
 }
}
