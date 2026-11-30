import assert from 'node:assert/strict';
import test from 'node:test';
import {isVercelUiPreview} from '../lib/vercel-ui-preview.mjs';

test('only a DB-less built-in Vercel Preview is UI-only',()=>{
 const preview = {VERCEL:'1',VERCEL_ENV:'preview',VERCEL_TARGET_ENV:'preview'};
 assert.equal(isVercelUiPreview(preview),true);
 assert.equal(isVercelUiPreview({...preview,DATABASE_URL:'  '}),true);
 assert.equal(isVercelUiPreview({...preview,DATABASE_URL:'mock-configured-db'}),false);
 assert.equal(isVercelUiPreview({...preview,VERCEL_TARGET_ENV:'production'}),false);
 assert.equal(isVercelUiPreview({...preview,VERCEL_TARGET_ENV:'calendar-staging'}),false);
 assert.equal(isVercelUiPreview({VERCEL:'1',VERCEL_ENV:'production'}),false);
 assert.equal(isVercelUiPreview({VERCEL:'1'}),false);
 assert.equal(isVercelUiPreview({VERCEL_ENV:'preview'}),false);
});
