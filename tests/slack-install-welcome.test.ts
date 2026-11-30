import {test} from 'node:test';
import assert from 'node:assert/strict';
import {sendSlackInstallWelcome} from '../lib/slack-install-welcome.ts';
import {currentSlackWorkspace} from '../lib/slack-context.ts';

test('install welcome uses the installing workspace and privately addresses only the installer',async()=>{
 const installation={teamId:'TINSTALL',botToken:'xoxb-test-only',botUserId:'UBOT',installedBy:'UINSTALLER'};
 await sendSlackInstallWelcome(installation,async(user,message)=>{
  assert.equal(user,'UINSTALLER');
  assert.equal(currentSlackWorkspace()?.teamId,'TINSTALL');
  assert.match(message,/@Wharf schedule 30 minutes tomorrow afternoon/);
  assert.match(message,/Start each meeting in its own thread/);
 });
 assert.equal(currentSlackWorkspace(),undefined);
});
