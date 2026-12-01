import assert from 'node:assert/strict';
import {createHash, randomBytes, timingSafeEqual} from 'node:crypto';
import {test} from 'node:test';
import {PGlite} from '@electric-sql/pglite';
import * as availability from '../../lib/availability.ts';
import {guardCalendarDatabase} from '../../lib/calendar-intent.ts';
import {validEmail} from '../../lib/calendar-invitation.ts';
import * as demo from '../../lib/demo.ts';
import {availabilityRevision} from '../../lib/finalization.ts';
import * as manualAvailability from '../../lib/manual-availability.ts';
import {plannerAllowed} from '../../lib/planner-policy.ts';
import {isSameOrigin} from '../../lib/request-origin.ts';
import {loadWithMocks} from '../module-fixture.ts';

const origin = 'https://wharf.example.test';
const date = '2035-01-02';
const at = (time: string) => Date.parse(`${date}T${time}:00Z`);
const constraints: availability.Constraints = {
  title: 'Factory planning sync', start: date, end: date, duration: 30,
  zone: 'UTC', from: '09:00', to: '12:00', days: [2],
};
type Handler = (request: Request, context: {params: Promise<{id: string}>}) => Promise<Response>;
type Browser = Map<string, {value: string}>;

// Own data only: blank PGlite, separate cookie jars, and no real DB or provider driver.
test('web journey: create an invitation, enter guest availability, and show the true overlap', async t => {
  t.mock.timers.enable({apis: ['Date'], now: at('08:00')});
  const fetch = t.mock.method(globalThis, 'fetch', async () => {
    throw new Error('This journey must not contact any external service');
  });
  const db = new PGlite();
  t.after(() => db.close());
  await db.exec(`
    CREATE SCHEMA fixture_clock;
    CREATE FUNCTION fixture_clock.now() RETURNS timestamptz
      LANGUAGE SQL IMMUTABLE AS $$ SELECT '2035-01-02 08:00Z'::timestamptz $$;
    SET search_path TO fixture_clock, pg_catalog, public;
    CREATE TABLE sessions(id text PRIMARY KEY, google_sub text, expires_at timestamptz NOT NULL);
    CREATE TABLE requests(id text PRIMARY KEY, constraints text NOT NULL, created_at text NOT NULL,
      planner_key text NOT NULL, owner_session text, planner_name text, final_time jsonb,
      agent_request_id text, revision integer NOT NULL DEFAULT 0);
    CREATE TABLE attendees(meeting_id text REFERENCES requests(id), google_sub text, name text, email text,
      busy jsonb, captured_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY(meeting_id, google_sub));
    CREATE TABLE request_invitees(meeting_id text, id text, name text, token_hash text, google_sub text);
    CREATE TABLE slack_meetings(meeting_id text, organizer_id text, team_id text);
    CREATE TABLE slack_google_accounts(team_id text, user_id text, google_sub text);
    CREATE TABLE google_meeting_events(meeting_id text);
    CREATE TABLE invitation_outbox(meeting_id text);
  `);
  // Register the two genuinely independent browser sessions as the route calls switch users.
  const organizer: Browser = new Map(), guest: Browser = new Map();
  let browser = organizer;
  const sql = async (strings: TemplateStringsArray, ...values: unknown[]) => {
    const statement = strings.reduce((out, piece, index) => out + (index ? `$${index}` : '') + piece, '');
    return (await db.query(statement, values)).rows;
  };
  const app = (path: string) => new URL(`../../${path}`, import.meta.url);
  const auth = loadWithMocks<{hash(value: string): string}>(app('lib/auth.ts'), {
    './calendar-intent': {guardCalendarDatabase},
    './request-origin': {isSameOrigin},
    'node:crypto': {createHash, randomBytes, timingSafeEqual},
    'next/headers': {cookies: async () => {
      const jar = browser;
      return {get: (name: string) => jar.get(name), set: (name: string, value: string) => jar.set(name, {value})};
    }},
    '@neondatabase/serverless': {neon: (url: string) => {
      assert.equal(url, 'postgresql://fixture.invalid/wharf-web');
      return sql;
    }},
  });
  const fixtureEnv = {APP_URL: origin, DATABASE_URL: 'postgresql://fixture.invalid/wharf-web'};
  for (const [key, value] of Object.entries(fixtureEnv)) {
    const before = process.env[key];
    process.env[key] = value;
    t.after(() => {
      if (before === undefined) delete process.env[key];
      else process.env[key] = before;
    });
  }
  const planner = loadWithMocks(app('lib/planner-access.ts'), {
    './auth': auth, './planner-policy': {plannerAllowed},
  });
  const manualAttendee = loadWithMocks(app('lib/manual-attendee.ts'), {'./auth': auth});
  const refreshes: string[] = [];
  const create = loadWithMocks<{POST(request: Request): Promise<Response>}>(app('app/api/requests/route.ts'), {
    '@/lib/pending-meeting-store': {}, '@/lib/pending-meetings': {},
    '@/lib/auth': auth, '@/lib/availability': availability, '@/db': {}, '@/db/schema': {},
  });
  const manual = loadWithMocks<{GET: Handler; POST: Handler}>(app('app/api/requests/[id]/manual/route.ts'), {
    '@/lib/auth': auth, '@/lib/planner-access': planner, '@/lib/manual-attendee': manualAttendee,
    '@/lib/manual-availability': manualAvailability, '@/lib/calendar-invitation': {validEmail},
    '@/lib/schedule-meeting-refresh': {scheduleMeetingRefresh: (id: string) => refreshes.push(id)},
  });
  const meeting = loadWithMocks<{GET: Handler}>(app('app/api/requests/[id]/route.ts'), {
    '@/lib/auth': auth, '@/lib/planner-access': planner, '@/lib/manual-attendee': manualAttendee,
    '@/lib/availability': availability, '@/lib/demo': demo, '@/lib/finalization': {availabilityRevision},
    '@/lib/meeting-refresh': {meetingRefreshStatus: async () => ({checkedAt: null, error: null, refreshing: false})},
    '@/lib/google-meeting-events': {googleMeetingEvent: async () => null, calendarStatus: () => null},
  });
  const get = (path: string) => new Request(new URL(path, origin));
  const post = (path: string, input: unknown) => new Request(new URL(path, origin), {
    method: 'POST', headers: {'Content-Type': 'application/json', Origin: origin}, body: JSON.stringify(input),
  });

  const created = await create.POST(post('/api/requests', constraints));
  assert.equal(created.status, 201);
  const {id, plannerKey, invitationUrl} = await created.json();
  assert.equal(invitationUrl, `${origin}/?meeting=${id}`);
  assert.ok(plannerKey);
  assert.ok(organizer.has('wharf_session'));
  assert.equal(new URL(invitationUrl).searchParams.has('plannerKey'), false);

  // Emulate the organizer's already-connected free/busy snapshot; only the guest joins manually.
  await db.query('INSERT INTO attendees(meeting_id,google_sub,name,email,busy) VALUES($1,$2,$3,$4,$5)', [
    id, 'organizer-fixture', 'Organizer', 'organizer@example.test',
    JSON.stringify([{start: at('09:00'), end: at('10:00')}]),
  ]);

  browser = guest;
  const invitedId = new URL(invitationUrl).searchParams.get('meeting');
  assert.equal(invitedId, id);
  const ctx = {params: Promise.resolve({id: invitedId!})};
  const resource = `/api/requests/${encodeURIComponent(invitedId!)}`;
  const detail = () => meeting.GET(get(resource), ctx);
  const manualDetails = () => manual.GET(get(resource + '/manual'), ctx);
  const before = await detail();
  assert.equal(before.status, 200);
  const visitor = await before.json();
  assert.equal(visitor.canEnterManual, true);
  assert.equal(visitor.canView, false);
  assert.deepEqual(visitor.attendees, []);

  const offered = await manualDetails();
  assert.equal(offered.status, 200);
  const {windows, revision} = await offered.json();
  assert.deepEqual(windows, [{start: at('10:00'), end: at('12:00'), date}]);
  assert.equal(guest.has('wharf_session'), false);
  const slots = [at('10:30'), at('10:45')];
  const save = (selected = slots) => manual.POST(post(resource + '/manual', {
    name: 'Guest', email: 'guest@example.test', revision, slots: selected,
  }), ctx);
  assert.equal((await save([at('09:30'), at('09:45')])).status, 400);
  assert.equal(guest.has('wharf_session'), false);
  const saved = await save();
  assert.equal(saved.status, 200);
  assert.equal((await saved.json()).ok, true);
  assert.ok(guest.has('wharf_session'));
  assert.notEqual(guest.get('wharf_session')?.value, organizer.get('wharf_session')?.value);
  assert.equal((await save()).status, 409);
  assert.deepEqual(refreshes, [id]);
  const [row] = (await db.query<{google_sub: string; email: string}>(
    'SELECT google_sub,email FROM attendees WHERE meeting_id=$1 AND name=$2', [id, 'Guest'])).rows;
  assert.match(row.google_sub, /^manual:/);
  assert.equal(row.email, 'guest@example.test');

  const guestAfter = await detail();
  assert.equal(guestAfter.status, 200);
  const joined = await guestAfter.json();
  assert.equal(joined.joined, true);
  assert.equal(joined.canEnterManual, false);
  browser = organizer;
  const ownerAfter = await detail();
  assert.equal(ownerAfter.status, 200);
  const ownerView = await ownerAfter.json();
  assert.equal(ownerView.isPlanner, true);
  assert.deepEqual(ownerView.attendees.map((person: {name: string}) => person.name).sort(), ['Guest', 'Organizer']);
  assert.equal(ownerView.windows.length, 1);
  assert.deepEqual(
    {start: ownerView.windows[0].start, end: ownerView.windows[0].end},
    {start: at('10:30'), end: at('11:00')},
  );
  assert.equal(ownerView.finalTime, null);
  assert.equal((await db.query('SELECT * FROM google_meeting_events')).rows.length, 0);
  assert.equal((await db.query('SELECT * FROM invitation_outbox')).rows.length, 0);
  assert.equal(fetch.mock.callCount(), 0);
});
