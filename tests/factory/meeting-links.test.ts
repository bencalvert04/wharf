import assert from 'node:assert/strict';
import {test} from 'node:test';
import {meetingLinkBase,meetingLinkFixture,meetingLinkInput} from '../fixtures/meeting-link.ts';

// A valid UUID v4 used only in the isolated fixture. Real clients generate a random key.
const retryKey='a381f8b0-9d29-4f1c-97d4-9950196b7ed4';
const input={...meetingLinkInput,title:'Fixture team sync'};

type LinkResponse={id:string,invitationUrl:string,status:string,replayed:boolean,nextAction:{type:string}};

async function expectLink(response:Response){
 assert.equal(response.status,201);
 assert.equal(response.headers.get('Cache-Control'),'no-store');
 const body:LinkResponse=await response.json();
 assert.equal(body.status,'awaiting_responses');
 assert.equal(body.nextAction.type,'share_link');
 assert.equal(typeof body.id,'string');
 assert.ok(body.id.length>0);
 const url=new URL(body.invitationUrl);
 assert.equal(url.origin,meetingLinkBase);
 assert.equal(url.searchParams.get('meeting'),body.id);
 assert.ok(!JSON.stringify(body).includes(retryKey),'do not echo the private retry key');
 return body;
}

test('meeting-links journey: concurrent and sequential retries share one link without booking',async t=>{
 const {database,post}=await meetingLinkFixture();
 t.after(()=>database.close());

 // No cookie or authorization header. Simulate retries racing the first response.
 const responses=await Promise.all([post(retryKey,input),post(retryKey,input)]);
 const [first,second]=await Promise.all(responses.map(expectLink));
 assert.equal(first.id,second.id);
 assert.equal(first.invitationUrl,second.invitationUrl);
 assert.deepEqual([first.replayed,second.replayed].sort(),[false,true]);

 const sequential=await expectLink(await post(retryKey,input));
 assert.equal(sequential.id,first.id);
 assert.equal(sequential.invitationUrl,first.invitationUrl);
 assert.equal(sequential.replayed,true);

 const conflict=await post(retryKey,{...input,title:'Different fixture meeting'});
 assert.equal(conflict.status,409);
 assert.equal((await conflict.json()).error.code,'idempotency_conflict');
 const invalidKey=await post('not-a-uuid',input);
 assert.equal(invalidKey.status,400);
 assert.equal((await invalidKey.json()).error.code,'idempotency_key_required');

 const {rows}=await database.query<{id:string,constraints:string,final_time:unknown}>('SELECT id,constraints,final_time FROM requests');
 assert.equal(rows.length,1);
 assert.equal(rows[0].id,first.id);
 assert.equal(JSON.parse(rows[0].constraints).title,input.title);
 assert.equal(rows[0].final_time,null);
 for(const table of ['google_meeting_events','request_invitees','attendees']){
  assert.equal((await database.query(`SELECT * FROM ${table}`)).rows.length,0,`no records in ${table}`);
 }
});
