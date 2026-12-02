# Wharf factory journey checks

Run `npm ci` and `npm run test:journeys` (Node 22.13 or later). The `check`
job in **Check Wharf** also runs the existing test suite, a local build, and
TypeScript. Each journey is listed explicitly so a missing file fails CI.

- **Web create and manual guest availability:** exercise the HTTP route handlers
  used by the web UI with separate organizer and guest sessions. The guest joins
  without a calendar, saves availability, and the resulting overlap is checked.
  This is route-level integration coverage, not a rendered-browser smoke test.
- **Slack mention and confirmation:** exercise the app mention and interaction
  handlers with synthetic Slack and calendar providers. Check the roster,
  proposed availability, requester confirmation, and exactly one booking.
- **Meeting links:** exercise anonymous `POST /api/v1/meeting-links` against a
  disposable database. Identical submissions return the same link, a conflicting
  payload is rejected, and retries never book a calendar event.

The fixtures are synthetic. They do not require Slack, Google, Vercel or Neon
credentials, a hosted workspace, or a connection to staging or production.
Do not substitute the production-backed `test:agents` or `test:mcp` scripts.
