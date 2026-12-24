# ghl-clone — working notes

Read **`DECISIONS.md` first each session.** It records locked decisions and the
measurements behind them. Do not re-litigate them without being asked.

A GoHighLevel replacement for one roofing company (Dream Team Roofing, Bradenton FL).
Single-tenant. Scope is Contacts · Conversations · Opportunities · Calendars ·
Reporting. Everything marketing-related, Payments, and the whole agency layer are
deliberately out.

## Safety contract

- **The live GHL account is read-only.** The `capture/` harness drives a real logged-in
  browser. Never click anything that writes, deletes or sends there. Full rules in
  `DECISIONS.md`.
- **No message leaves the building until somebody arms it.** There are two
  `MessageTransport` implementations. `get_transport()` returns `CrmLinkTransport` —
  which hands the message to owen-main for delivery over the real BulkVS DID
  **`+19547758492`** (it replaced `+19544829099` on 2026-09-16; that number is now fully
  unbound. ONE definition: `crmlink.DEFAULT_FROM_NUMBER` / `CRM_LINK_FROM_NUMBER`, reported
  to the browser as `our_line` on `GET /api/connection-status`) — only when **both** `CRM_LINK_BASE_URL` and `CRM_LINK_API_KEY` are
  set; otherwise `LoggingTransport` records `delivery_status = LOGGED_ONLY` and transmits
  nothing. `GET /api/health` reports which one is live (`"crm_link": true|false`) — ask
  it rather than assume. **With the link armed and SMS switched on in owen-main (10DLC is
  approved, 2026-09-15), every send is a REAL text** — that is what the `--yes` guard has
  always been for. owen-main still refuses opted-out (STOP), blocked and switched-off
  sends with a sentence, recorded REFUSED on the thread.
- **No automatic texts at all — only texts a person sends** (2026-09-15). Rules 1, 3 and
  4 in `app/automations.py` (missed-call text-back, appointment reminders, stage-change
  texts) are OFF by module flag: the hook answers with a sentence, enqueues nothing, and
  the worker refuses a job of that type left in a queue. Settings → Automations shows them
  Off with the reason (`GET /api/automations`). Tests that pin the kept mechanics ask for
  `rule_3_armed` / `rule_4_armed` by name. **One owner-approved exception (2026-10-19): the
  auto-reply** (`app/autoreply/`, next-to-last section) texts a customer whose Zuper text or
  missed call sat unanswered 5 minutes — from Zuper, off by default, test mode by default. **No test reaches owen-main**:
  `tests/owen_guard.py` strips `CRM_LINK_*` / `OWEN_*` and refuses any connection to an
  owen-main host or whatever the link is pointed at, failing the test that tried.
  **ONE lift (2026-10-08, Owen):** appointment reminder texts from Zuper's job status —
  the day before (from 10 AM) and 4 h before a visit in a confirmed column — `app/reminders/`.
  Off unless `ZUPER_REMINDERS_ENABLED=true` AND an ADMIN sets Settings → Automations →
  Test / On (typed "TURN ON"). **A second lift (2026-10-09, Owen):** one text when an AHS -
  Inspection job MOVES to "Submit To AHS For Approval" / "Awaiting AHS Decision" (once per job,
  its own Off / Test / On, `reminders/stage_texts.py`), and **a third** for a move to "AHS
  Approved" ("AHS has authorized the repair"). Each column text is a row in
  `reminders/config.STAGE_TEXTS`. Nothing else became automatic. **These automatic texts go out
  from +1 786-920-0331** (`ZUPER_REMINDERS_FROM_NUMBER`; owen-main's
  `CRM_LINK_SEND_ONLY_NUMBERS`), whose calls the Retell agent answers and whose replies stay on
  owen-main — staff texts stay on the CRM line (2026-10-09).
- **Never run `python -m app.seed` against the working database.** It calls
  `drop_all()`. It is in the `deny` list in `.claude/settings.json`.
- **No AI agent acts by itself, and no test reaches a model provider.** Every agent is
  created Off, Settings → AI Connections has "Pause all AI agents", and an agent's text goes
  through the same `get_transport()` as a staff text. `tests/ai_guard.py` refuses any lookup of
  api.anthropic.com / api.openai.com during pytest and fails the test that tried.

## Running it

```bash
uv sync --all-groups                          # repo root; also installs the `ghl` CLI
uv run alembic upgrade head                   # from backend/ — the schema lives here now

cd backend
uv run uvicorn app.main:app --port 8000       # API
uv run python -m app.worker                   # queue drainer, separate terminal
cd ../frontend && npm run dev                 # UI on :5173
```

**Restarting the backend on Windows:** free the port from PowerShell. `pkill` silently
does nothing here and leaves stale code serving, which has already nearly caused a false
verification once (`DECISIONS.md`).

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen |
  Where-Object { (Get-Process -Id $_.OwningProcess).ProcessName -eq 'python' } |
  ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
```

## Auth

Every `/api` route requires a credential. The only exceptions are `/api/health`,
`/api/auth/login`, `/api/auth/refresh`, `/api/auth/logout` and `/api/zuper/webhook` (its own
shared token in `X-Webhook-Token`; 503 while the Zuper sync is off — 2026-09-16).

- **Browser** — JWT in an httpOnly cookie, 15 min access + 7 day refresh, plus a
  double-submit CSRF token on cookie-authenticated writes.
- **CLI and machines** — `Authorization: Bearer ghl_pat_...`, revocable from Settings.
  Bearer requests skip CSRF; an `Authorization` header cannot be sent ambiently.

Enforcement is one app-level dependency (`app/auth.py:require_auth`), so **a route added
later is protected by default**. `test_auth.py` enumerates `app.routes` and fails if any
route answers without a credential — if you add an endpoint and that test fails, that is
the system working.

Note `/docs` and `/openapi.json` are *not* covered by the gate: FastAPI registers them as
plain Starlette routes with no dependant. Verified, deliberate, and pinned by a test.

Roles are `ADMIN` / `DISPATCHER` / `TECH`. Broadly: everyone reads, staff write, admin
deletes and manages users. A TECH can move an opportunity between stages and send a
message, but cannot edit records. **Internal notes (`NOTE`, `INTERNAL_COMMENT`) are
STAFF-only** as of 2026-09-10, on every path — the thread view, `/api/messages`,
`/api/search` and the composer. Asking for them by name gets 403; an unfiltered read
is just narrower. See `DECISIONS.md`. The same rule, through the same predicate
(`auth.sees_internal`), covers an opportunity's own notes (2026-09-13): the modal's Notes
tab, `/api/opportunities/{id}/notes` and the board card's note count.
An appointment's `notes` are the Book appointment modal's "Internal notes" and follow
the same rule (2026-09-13): a TECH gets `notes: null, notes_visible: false` and reads
`description` / `location` instead.

Machine tokens can be scoped (`events:write` for the telephony feed) — a scoped token
can never exceed its owner's role.

**Pipelines can be restricted to named users** (Opportunities → Pipelines → ⋮ → Manage
permissions; nobody selected = everyone, ADMIN always). A user without access must not
see that pipeline or any deal in it anywhere, so **every route that reads opportunities
or pipelines goes through `app/pipeline_access.py`** and answers 404, never 403, for a
hidden id. `test_pipeline_permissions.py` enumerates the routes: add one that touches
deals without recording how it enforces access and that test fails. See the
2026-09-13 amendment in `DECISIONS.md`, which also records that deleting a stage or
pipeline now MOVES its deals (no automation, one transaction) instead of refusing.

**Locked out?** `uv run python -m app.bootstrap set-password --email you@example.com`
(from `backend/`), then `list-users` to check who can sign in.

## Use the `ghl` CLI, not ad-hoc curl or psql

```bash
uv run ghl --help                 # every group, self-describing
uv run ghl exit-codes             # what a non-zero exit means
```

Conventions worth knowing before you start:

- **`--json` works anywhere on the line** and prints the raw API payload and nothing
  else, so `... --json | jq` is always safe. Errors go to stderr as JSON.
- **Names work wherever ids do**: `--contact "jane doe"`, `--stage "Inspection"`.
  An ambiguous name exits **5** and lists every candidate with its id — it never
  guesses. This matters: the real pipeline has two distinct stages both called
  "Call Back".
- **Exit codes**: `0` ok · `2` needs `--yes` · `3` not authenticated · `4` not found ·
  `5` ambiguous · `6` backend down · `7` forbidden · `8` rejected.
- **`--yes` is required** for anything customer-facing or destructive (`msg send`,
  `contacts delete`, `opps delete`, `appts cancel`). Without it the command refuses
  with exit 2 and makes no network call.

There is also a **ctrl+K palette** in the browser (cmd+K on a Mac), backed by one
endpoint, `GET /api/search?q=...&limit=5`. It returns contacts, opportunities and
message bodies grouped and capped, reporting each group's true `total`. It does
**not** search call transcripts — use `ghl calls list --q` for those.

```bash
uv run ghl contacts list --q smith --json
uv run ghl calls list --since 7d --direction INBOUND --status no-answer
uv run ghl calls list --q skylight            # searches call TRANSCRIPTS
uv run ghl convos show "jane doe"
uv run ghl msg send -c "jane doe" -b "We can be there Tuesday" --yes
uv run ghl opps create -t "Jane roof" -c "jane doe" --stage "New Lead" --value 9500
uv run ghl opps move 42 --stage "Inspection"
uv run ghl jobs list --status pending         # did the automation fire?
```

## Texting is live: manual texts only, and New message (2026-09-15)

Conversations → the compose icon beside "Call a number" opens `components/NewMessageDialog.tsx`:
number (formats as you type, `textProblem` in `lib/dialPad.ts` = `text_problem` in `main.py`),
message with a character / segment count (`lib/smsSegments.ts`), "Sending from …" — the
CONFIGURED line, from `useOurLine()` (`lib/ourLine.ts`), never a constant —
Send. `POST /api/messages/new`: a number a contact holds is a send on the contact's conversation
(DND suppresses); anyone else's goes on the number-only thread (found or created, never a
contact). A restricted technician may text only their own jobs' customers. Quo is never a sender
— no route takes a `from_number`. Under a bubble: owen-main's REFUSED sentence; FAILED says it
can be retried and has Retry. An inbound MMS arrives as text plus `[N attachments — view in
OWEN]`; the note is stripped and, since 2026-09-16, the pictures themselves are shown — see
the next section. A message whose pictures the CRM does not hold still shows the count
(`lib/mmsNote.ts`).
`uv run python -m tests.browser_sms` (from `backend/`) drives it in headless Chromium with
owen-main replaced by a recorder; it is not collected by pytest. See DECISIONS.md.

## Pictures in text messages, both directions (2026-09-16)

An inbound MMS shows its **pictures** in the thread — thumbnails in the bubble, click for a
viewer with next/previous, sender and time — and the composer and New message accept images
(drag, paste or pick), preview them and send them with the text.

- **The CRM keeps its own copy**, because carrier media links expire. The bytes are on disk
  under `MEDIA_ROOT`, content-addressed (`app/attachments.py`), one `message_attachments`
  row each (`app/message_media.py`). In production that is the named `media` volume at
  `/var/lib/ghl-clone/media`, set in `Dockerfile.api` — **do not set `MEDIA_ROOT` in
  `.env.prod`**. `GET /api/health` reports `"media_writable"`; check it after a deploy.
- **Inbound is a queued job, not part of the ingest.** `POST /api/events` takes `num_media`,
  writes PENDING rows and enqueues `fetch_message_media`; the worker asks owen-main
  (`GET /api/crm-link/messages/{id}/media/{i}`), sniffs the bytes and stores them. **A
  failed fetch never loses the text** — the bubble says "Picture unavailable" with a Retry.
- **Nothing public.** `GET /api/attachments/{id}` is the only way a picture reaches a
  browser; it follows the THREAD's rule through `message_media.visible` and answers 404,
  never 403. The browser never sees a carrier URL or an owen-main token.
- **Outbound: owen-main publishes, this repo never does.** The composer uploads
  (`POST /api/attachments` → a DRAFT), the send passes `attachment_ids`, and the bytes go to
  owen-main, which mints an unguessable, signed, 30-minute, single-object URL for BulkVS.
  A picture the phone system will not take **stops the send entirely**.
- **Type is decided by the magic number** (jpeg/png/gif/webp/heic), never the header; 5 MB
  each, 10 inbound and 5 outbound per message. **Nothing attaches a picture automatically**
  — no rule and no AI agent has a draft to pass.
- `uv run python -m tests.browser_pictures` (from `backend/`) drives the thread, the viewer
  and the composer in headless Chromium; not collected by pytest. See DECISIONS.md,
  2026-09-16, for the outbound URL's security note and the operator steps.

## Delivery receipts are receipts, not messages (2026-09-16)

BulkVS posts carrier DLRs to the SAME webhook as an inbound text. owen-main stored them as
inbound messages and relayed them, so customers' threads held texts they never wrote
(`id:... stat:UNDELIV err:255 text:...`). Fixed on both sides:

- **owen-main** recognises one at `/webhooks/bulkvs/message` (`providers/bulkvs.py`
  `parse_delivery_receipt`), never stores or relays it, and applies it as a receipt
  (`services/dlr.py`). **The DLR `id` is NOT the /messageSend RefId** (4551F89F vs
  1162999967) — it correlates on our DID + recipient + text echo + submit time, and says so.
- **The CRM** refuses to file one on ingest too (`app/dlr.py`), because the two systems
  deploy separately. A carrier failure reads as a sentence: "The carrier rejected it
  (error 255)."
- **Existing junk:** `python -m app.scripts.backfill_dlrs` (owen, hides — never deletes) and
  `uv run python -m app.dlr_cleanup` (CRM, removes them from threads and repairs the unread
  badge). Both dry-run by default, counts only. See DECISIONS.md.

## The CRM's line lives in ONE place (2026-09-16)

`+19547758492` replaced `+19544829099`, which is now fully unbound. `crmlink.DEFAULT_FROM_NUMBER`
/ `CRM_LINK_FROM_NUMBER` is the only definition; `GET /api/connection-status` reports it as
`our_line`; the browser reads it through `lib/useOurLine.ts`. "Sending from", "Calling from",
the AI escalation copy and "it cannot text itself" all follow it. **History keeps its own
number** — an event's source chip reads the event's `source_number`, never the configured line.

## Unknown numbers are threads, not contacts (2026-09-13)

An inbound call or text from a number no contact holds creates **no contact, no deal and no
job**. It lands on a `number_threads` row that shows in the inbox beside contact threads
(`kind: "number"`, `key: "n<id>"` — select rows by `key`, ids collide across the two kinds).
The moment a contact exists with that number, by any path, a `before_flush` listener moves
the whole history onto the contact's thread (`app/number_threads.py`). The missed-call
auto text-back is **off**. Converting the old auto-created contacts back:
`uv run python -m app.convert_auto_contacts` (dry run; `--commit` writes). See DECISIONS.md.

## AHS work-order emails become cards (2026-09-14)

owen-main posts each American Home Shield work order it parses to `POST /api/ahs-jobs` (and
cancellations to `/api/ahs-jobs/cancellations`), with the `events:write` token. One card per
AHS job in Dream Team Roofing AHS / New Lead, the contact matched or **created**, the work order
as a staff-only note, **nothing enqueued**. `custom_fields.ahs_job_id` is the idempotency key and
the reserved read-only namespace `ahs_job_*` (not `ahs_` — "AHS claim number" is the owner's own
field). The Workiz importer finds these cards by `created_by = "AHS email"` + `ahs_job_id` + no
`workiz_id`. Off by default on owen-main (`CRM_LINK_EMAIL_JOBS_ENABLED`). See DECISIONS.md.

## The call Checklist (2026-09-14)

The Checklist is custom fields in one tab named "Checklist", with three per-question
settings on `custom_field_defs` (`script`, `linked_field`, `details_when`; a details answer
is stored under `<key>__details`). Create it with `uv run python -m app.checklist_seed`
(dry run; `--commit` writes; idempotent, never undoes the owner's edits). Add opportunity
is GoHighLevel's modal (`components/AddOpportunityModal.tsx`): contact required in the UI,
not in the API. AHS card titles are name-first. See DECISIONS.md.

## CompanyCam job photos (2026-09-14)

Photos stay in CompanyCam; the CRM stores only which project belongs to which card
(`companycam_links`), a heartbeat, a review list and creation requests. `app/companycam.py` is
the ONLY code that talks to CompanyCam, and its `_request` refuses every non-GET except
`POST /projects` — **creating a project is the one write this package can ever send**.

```bash
COMPANYCAM_API_TOKEN=...               # empty = feature off, Photos tab says so, nothing sent
COMPANYCAM_CREATE_PROJECTS=true        # DEFAULT TRUE once a token is set
COMPANYCAM_SYNC_ENABLED=false          # hourly linking check; turn on after the first run
uv run python -m app.companycam_link            # DRY RUN, counts only
uv run python -m app.companycam_link --commit   # link existing projects to cards
uv run python -m app.companycam_link --status   # the hourly check's heartbeat
```

- **Linking order:** a project named `Workiz <job #> - ...` links to the card with that
  `workiz_id` (`workiz_job`); everything else by address (card's, else contact's) to one or
  ALL matching cards; a name-only match goes on Settings → CompanyCam → Review, never linked.
- **Creation** (worker, every minute): a card made by `POST /api/opportunities` or by an AHS
  email, with an address — or given its first address — gets a project. It SEARCHES first and
  links what exists. A Workiz-imported card never creates. Named `CRM <id> - <customer>` /
  `AHS <ahs_job_id> - <customer>`.
- **The browser never gets an image URL or the token**: `/api/companycam/photos/{id}/{variant}`
  relays the bytes, and only for a project linked to a card the reader can see.
- The worker runs CompanyCam on its own thread; a CompanyCam outage is a heartbeat error, never
  a crash. See the 2026-09-14 CompanyCam amendment in `DECISIONS.md`.

## Answering a call in the browser (the softphone)

The CRM can be a ring destination. `+19544829099` already rings two mobiles in parallel
and the first to answer takes the call; a signed-in browser now rings alongside them.

**It is off unless the deployment is told where the phone system is:**

```bash
OWEN_BASE_URL=http://callmon_app:8000      # OWEN, on the internal docker network
OWEN_SOFTPHONE_KEY=owen_sk_...             # an OWEN API key with the `crm_link` scope
```

With either unset, `POST /api/softphone/credentials` answers 503 without making a
request and the status dot's phone row says browser calling is not set up. That is the default in tests and in a fresh checkout,
so nothing here can reach a live telephony service by accident.

On the OWEN side the user's email must also be listed in `CRM_LINK_SOFTPHONE_OPERATORS`
**and** have an `[operator-<slug>]` trio in `asterisk/pjsip.conf`. An email that is not
provisioned gets a 403 saying so — we never invent an operator.

- `frontend/src/lib/softphone.ts` — the SIP.js hook. Registration state comes only from
  a SIP registration callback, never from "register() did not throw".
- `frontend/src/components/Softphone.tsx` — the incoming-call card. Mounted once in
  `App.tsx`; it is deliberately not part of any page.
- **The status dot** (2026-09-14) replaced the floating bottom-right dock:
  `components/StatusIndicator.tsx`, top right on every page, the worst of three checks —
  this browser's phone, the link to owen-main, Quo sync. Hover or focus opens a card with
  Switch off/on and, during a call, Mute / Hang up. The browser polls
  `GET /api/connection-status` (`app/connection_status.py`), which asks owen-main's
  `GET /api/link-status` server-side with the `crm_link` key, 3s timeout, 30s cache, and
  answers 200 even when owen-main is down. Colours and sentences: `lib/connectionStatus.ts`.
- **Only one tab can be the phone.** The operator AOR holds one contact, so a second tab
  evicts the first. The tabs elect a holder over a BroadcastChannel and the others say so.
- Answering does **not** cancel the mobiles from here — OWEN's ring group already hangs
  up every losing leg before it bridges. Do not add a second mechanism.
- **No real call has ever been placed through it.** See the 2026-09-11 entry in
  `DECISIONS.md` and `.qa/state/softphone-done` for exactly what is unverified.
- **Dialling out** (2026-09-14): Conversations → the phone icon in the Team inbox header opens
  `components/CallNumberDialog.tsx`; every call button goes through `lib/callLauncher.ts`, which
  marks the outbound intent (`lib/outboundIntent.ts`) BEFORE the request and sends
  `ring_browser: true` only while the phone is Ready. `POST /api/calls/dial` is the server half.
  One in-call window for every browser call: `components/InCallWindow.tsx`. No hold/transfer —
  owen-main exposes nothing the CRM key can drive (DECISIONS.md lists what it would need).
  `uv run python -m tests.browser_dialer` (from `backend/`) drives it in headless Chromium with
  the SIP user faked (`frontend/e2e/`) and owen-main replaced; it is not collected by pytest.

## Appointment reminder texts from Zuper (2026-10-08) — built OFF

`backend/app/reminders/` (read `__init__.py` first). While Zuper's own texting waits for its
10DLC approval, the CRM texts a customer **the day before** a visit (10 AM–8 PM) and **4 hours
before** it (only 8 AM–8 PM; a visit before noon gets no 4-hour text), when the Zuper job sits in
a confirmed column (`reminders/config.COLUMNS`: Retail "Scheduled"; AHS - Inspection "Scheduled",
"Inspection: Day-Before…", "Inspection: Same-Day…" — prefix match; the repair board is not on it).

- **Reads `dispatch_jobs`**, the Dispatch pass's copy, so it sends no request to Zuper; runs on
  the worker's Zuper thread after that pass. A copy older than 10 min = nothing sent.
- **Exactly once:** the `appointment_reminders` row (key = job + visit start + kind) is
  COMMITTED before the text is handed over and never retried. A reschedule is a new key.
  More than 40 due in one pass = nothing sent (a person looks first).
- **Sends like a staff text:** the Zuper customer's MOBILE (`dispatch_jobs.mobile`); a contact
  holding it gets it on their thread (DND honoured), else a number-only thread. STOP is
  owen-main's refusal, recorded.
- **Language:** `reminders/language.py` reads the customer's own texts and Quo/CRM call
  transcripts, saves `customer_languages` per number; a person's choice (contact panel →
  "Reminder language") always wins; English when unknown.
- **Off three ways:** `ZUPER_REMINDERS_ENABLED` unset; mode Off (the default; Test texts only
  the test numbers and records the rest as "would send"); the Dispatch reader off. Switch it
  Off when Zuper's workflows take over. `uv run python -m app.reminders.service` is a dry run.

## Everything that runs against Zuper by itself (2026-10-08)

`docs/ZUPER-AUTOMATIONS.md` lists every cron, container and worker thread on dispatch and
owen-main that reads or writes Zuper, its state, and how to pause it. `bash
ops/zuper-automations-status.sh` checks all of them read-only. Add a row there when you add one.

## Zuper's history, kept for the KPI reports (2026-09-30)

`app/zuper/history.py` — two **append-only** tables: `zuper_status_history` (every column move,
Zuper's own time, who, the checklist answered; captured by `engine.pull` and the daily pass) and
`zuper_record_versions` (a full copy of each job, quote/proposal, invoice, payment, commission,
added only when it changed). **Reads Zuper only; never update or delete a row in either.** The
daily pass runs on the worker's Zuper thread after 02:00 New York; `uv run python -m
app.zuper.history` is a dry run, `--commit` writes. **Owner's rule for this work: in Zuper we
only ADD** — never move a job between columns, never touch gallery pictures, ask before any
change to a job. The team's new Zuper questions: `docs/ZUPER-KPI-SETUP.md`. See DECISIONS.md.

**The nightly KPI Excel** (`app/kpi_report.py`, right after the history pass): one
`KPI-YYYY-MM-DD.xlsx` a night in `/opt/santiagoproperties/ghl-clone-kpi/reports` on owen-main,
never overwritten, job numbers only. The Workiz / AHS exports it reads for the months before
Zuper are REAL customer data in `.../ghl-clone-kpi/input` (root-only, mounted read-only) —
never copy them anywhere else. By hand: `docker exec ghl_clone_worker python -m app.kpi_report`.

**A signed proposal's option goes onto its job** (2026-10-02, `app/zuper/proposals.py`): the
job's line items are the ONE source for upsells and sales. After each sweep, a proposal's accepted
option is added to its own job (never twice, never over an upgrade a person added, $0 options
skipped), through `client.proposal_lines()` — one `PUT /jobs` with only job_uid / products /
job_total. Off unless `ZUPER_PROPOSAL_LINES=true`. Dry run: `python -m app.zuper.proposals`.

## It is deployed

Live at **https://crm.dreamteamroofingfl.com** on the `owen-main` VPS, behind the shared
Traefik. Origin is the private `github.com/OwenUSA/ghl-clone`; the server pulls.

```bash
ssh owen-main
cd /opt/santiagoproperties/ghl-clone
./deploy.sh                     # fast-forward and rebuild
./deploy.sh --with-migrations   # ...and allow new Alembic revisions to apply
docker compose --env-file .env.prod -f docker-compose.prod.yml logs -f api
```

`deploy.sh` refuses a dirty tree or a non-fast-forward, and refuses to apply a migration
unless you ask. Migrations do **not** run on container start, so restarting is safe.

**Production is NOT empty any more** (corrected 2026-09-09; it previously said the database
stays empty until an export lands). It holds 12 contacts, 10 opportunities, 6 calls, 8
appointments and 1 pipeline. The 268 contacts you see locally are a different, synthetic
set. Anything that touches production must assume real records exist and must never modify
or delete a record it did not create itself — see the triage decisions at the end of
`DECISIONS.md`. `app.seed` appears in no container command — it calls `drop_all()`.

The host Postgres on that box is shared with the telephony project (`callmon`) and
craigslist. We have our own `dtr_ghl_clone` database on it, not a shared schema — see the
amendment in `DECISIONS.md`.

## Importing the Workiz data

The owner's real business data arrives through `backend/app/workiz_import.py`. The
exports live at `~/workiz/` (chmod 600) and hold **real customers' names, phones,
emails and home addresses** — do not copy them, do not paste rows anywhere, do not
commit them.

```bash
cd backend
uv run python -m app.workiz_import                 # DRY RUN. Writes nothing.
uv run python -m app.workiz_import --commit        # ...and this one writes.
uv run python -m app.workiz_import --json | jq     # the same numbers, for a machine
```

- **Dry run is the default.** It prints counts by pipeline and stage, contacts
  created vs updated vs merged, appointments, and every skipped row with its reason.
  The report deliberately carries **no customer data** — it is safe to paste into a
  ticket, and a test asserts that.
- **An import can never text a customer.** It does not import `app.automations` or
  `app.queue`, and it counts the `jobs` table before and after inside the
  transaction — one new row rolls the whole import back. Do not "simplify" either
  guard. **Every scheduled job gets one appointment, past or future** (2026-09-15, reversing
  "future only"): a re-import moves, retitles or cancels (status, never delete) only a visit
  still exactly as the importer left it — `workiz_appointment` on the card records that — and
  lists a visit a person changed as LEFT ALONE. Older visits with no record are adopted.
- **The `Tech` column** (2026-09-15) lands on the card as read-only `workiz_tech` and assigns
  the job's appointment, past or future (kept on the Workiz calendar), to the first technician that maps
  to an active user — `--tech-map techs.json` (`{"Workiz name": "email"}`), else an exact full
  name. Owners never change; a person's assignment is never overwritten (the card's
  `workiz_tech_assigned_user_id` says which ones are the importer's). See DECISIONS.md.
- **`workiz_id` is the idempotency key**, in the reserved `workiz_*` namespace
  alongside `owen_*`. It is read-only through the API in every direction: editing one
  by hand makes the next import create a second copy of that customer. Records made
  in the CRM by hand have no `workiz_id`, which is expected.
- **It has never been run against production.** See the 2026-09-11 entry in
  `DECISIONS.md` for what a human must check first.
- **A job whose customer is not in the clients file makes its own contact**
  (2026-09-14). It has no `workiz_id`; it carries `workiz_from_jobs` and a re-run finds
  it by Job #, then phone, then email. Opportunities the export no longer mentions are
  listed and left untouched. A new Workiz AHS job attaches to the ONE AHS email card
  (`created_by` "AHS email", `ahs_job_id` set, no `workiz_id`) for the same customer
  within 3 days — that is a contract with ahsmail. See `DECISIONS.md`.

## Schema changes go through Alembic

`create_all()` no longer owns the Postgres schema — `alembic upgrade head` does. SQLite
(tests, bootstrap) still self-creates via the `AUTO_CREATE_ALL` guard in `main.py`.

```bash
cd backend
uv run alembic revision --autogenerate -m "what changed"
uv run alembic check          # fails if models and database have drifted
uv run alembic upgrade head
```

Declare `server_default` on any new non-nullable column, or the `ALTER TABLE` fails
against existing rows.

## Tests

```bash
uv run pytest                        # backend + CLI, PENDING_COUNT tests
uv run ruff check .                  # must pass clean
uv run python capture/capture_ours.py contacts Contacts            # regenerate OUR side
uv run python capture/capture_ours.py conversations Conversations
uv run python capture/diff.py        # 37/37 landmark properties must still match
uv run python capture/diff_panel.py  # 35/35 for the contact panel
```

> **Regenerate `captures/ours/` before either diff, and pass the nav argument.**
> `captures/ours/` is gitignored, so a fresh checkout has none and both diffs print
> `missing capture(s)` — a stale tree is worse, because they compare old data and
> report a pass. And since the app now lands on **Dashboard** rather than Contacts,
> `capture_ours.py contacts` with no nav argument captures the Dashboard: every
> landmark still *matches*, but four are NOT FOUND and the score silently reads
> **24/37 with 0 differ**. Read the NOT FOUND block, not just the differ count.

**CI runs `ruff check`, `pytest`, the frontend typecheck/build and both Docker builds**
on every push to `main` and every PR (`.github/workflows/ci.yml`). Ruff is pinned exactly
and its rule set is declared in `pyproject.toml` — do not float the version, or the rule
set moves under the project and hundreds of findings appear overnight. Nothing under
`capture/` runs in CI: it needs a live GHL login, a hand-started Chrome, and
`references/`, which is gitignored.

> **`ui_check.py` WRITES to whatever database it is pointed at.** Two of its checks mutate
> real records (a contact rename and an opportunity stage move). Both now capture the
> original value and restore it in a `finally`, printing `!! RESTORE FAILED` loudly if the
> undo does not land — but that is damage control. Point `DATABASE_URL` at a disposable
> database before running it. An earlier version hardcoded its restore value and silently
> renamed real contacts to "Kimberly"; three corrupted records were recovered from their
> seed email addresses.

The scripts that drive a browser (`ui_check.py`, `audit_ours.py`, `capture_ours.py`,
`components.py`, `deep.py`, `shot_ours.py`, `shot_contact_panel.py`) now sign in first
via `capture/login.py`, which needs:

```bash
export GHL_APP_PASSWORD=...          # the app password for GHL_APP_EMAIL
```

`ui_check.py` additionally attaches to a Chrome you started yourself with
`--remote-debugging-port=9222` (see `capture/attach.py`) — it does not launch one.

Tests assert behaviour, not status codes: a filter must actually narrow the set, a 403
must not have mutated anything, a suppressed send must write no row. Please keep that
standard — a test that only checks a status code would have missed three of the bugs
found while building this.

## Things that have bitten us

- An ISO timestamp's `+00:00` decodes as a space if concatenated into a URL, and the
  date filter then silently fails. Always pass query params properly encoded.
- Reminder jobs dedupe on `dedupe_key`. Anything that reschedules must cancel the old
  jobs and use a key that includes the new time, or the customer gets no reminder.
  **Cancelling by status is not enough:** `enqueue()` refuses a key that exists
  whatever its status, so a retired job must also *release* its key
  (`dedupe_key = None`) — otherwise moving a booking away and back again hits the
  first key and the customer silently gets nothing. See the 2026-09-10 amendment in
  `DECISIONS.md`. `_drop_pending_reminders()` in `main.py` is the one place that does
  this; use it rather than writing the loop again.
- `Conversation`, `Opportunity` and `Appointment` are **not** cascade-deleted from
  `Contact`, and `conversations.contact_id` is NOT NULL. Deleting a contact has to be
  explicit about all three: conversations are deleted, opportunities and appointments are
  **detached** (`contact_id = None`), and the delete is refused with a 409 naming them
  until `force=true`. Missing the appointments is what returned a raw 500 on production —
  see the 2026-09-11 amendment in `DECISIONS.md`. `DELETE /api/appointments/{id}` is a
  cancel, not a delete: the row survives and the body says `deleted: false`.
- **The Day/Week grid lays overlapping visits side by side** (2026-09-15):
  `calendarGrid.layoutDay` decides lanes and `bucketByOverlap` puts a multi-day job on every day
  it touches — both executed under node in `test_calendar_layout.py`; the page must not
  re-derive either. It opens on 7 AM–7 PM (`hourPxFor`). `uv run python -m
  tests.browser_calendar_week` (from `backend/`) draws the measured Monday in headless Chromium.
- **Appointment times are picked in the ACCOUNT's timezone** (America/New_York), not the
  browser's — `frontend/src/lib/accountTime.ts`, executed under node in
  `test_account_time.py`. Never format or build a booking's time with
  `toLocaleString()` / `new Date(y, m, d, h)`: that is the laptop's zone. Incoming
  times are normalised to UTC before storage, because SQLite drops an offset.
- **Blocked off time** (`/api/blocked-times`) is its own table, sends nothing, and makes
  `POST`/`PATCH /api/appointments` answer **409** until `allow_blocked_time: true` is sent.
  A booking's `{{contact.name}}` title and "Calendar default" location are resolved on
  save and stored as text. See the 2026-09-13 Book appointment amendment in `DECISIONS.md`.
- `Opportunity.custom_fields.owen_call_id` is a live join key to the telephony project.
  Never delete opportunities as a side effect of tidying something else.

## "Only assigned data" and My Staff (2026-09-15)

A per-user switch (`users.only_assigned_data`, ON by default for a new TECH, never for an ADMIN)
limits a user to THEIR JOBS — deals they own, or with a non-cancelled visit on their calendar or
assigned to them — and to those jobs' contacts, threads (no number-only threads), calendar entries,
blocked time, tasks, notes and photos; Dashboard, Reporting and Forecast answer 403. **Every route
that reads a customer record goes through `app/assigned_access.py`** (by id: 404, never 403), and
`test_only_assigned_data.py` enumerates EVERY `/api` route — add one without recording how it
enforces this and that test fails. A restricted TECH may answer questions, move the stage, add notes
(opportunity notes only — thread notes stay STAFF) and tasks, and complete their own tasks, on their
own job. Settings → **My Staff** (ADMIN) manages users: deactivate never deletes, an admin-set
password forces a change at next sign-in (`auth.PASSWORD_CHANGE_PATHS`, server-enforced), a new
technician gets a calendar, and the last active admin cannot be removed. See DECISIONS.md.

## AI Agents, phase 1 — the foundation (2026-09-15)

`backend/app/ai/` (read `__init__.py` first) and the AI Agents page. Text/Chat agents, and since
2026-09-25 Voice agents (next section). **Every agent is created Off**; Suggest turns every write into a
pending suggestion staff approve (`POST /api/ai/suggestions/{id}/approve`, exactly once); Auto-pilot
(ADMIN, confirmed) executes. Try-it runs the draft with real reads and never writes.

- **Providers:** ONE interface (`providers.py`), official `anthropic` and `openai` SDKs (both on
  `httpx2`). Tests mock at the HTTP boundary with `providers.HTTP_CLIENT_FACTORY` — see
  `tests/ai_support.py`. Never send `temperature`/`top_p`/thinking budgets to Claude.
- **Keys:** Fernet under `AI_SECRETS_KEY` (unset = connections cannot be saved, with a sentence).
  Only "•••• last4" is ever returned; the key is never logged or put in a run's transcript.
- **Every write goes through the staff services** — `main.move_to_stage`, `main.book_appointment`,
  `main.edit_appointment`, `main.cancel_appointment_record`, `main.answer_questions`,
  `opportunity_workspace.add_note` / `add_task`, `automations.send_outbound` — as a DISPATCHER-level
  system principal with no user id. `actions.py` refuses anything outside the run's own contact /
  opportunity, and the records it writes carry `ai_agent_id` ("AI: <agent name>").
- **Triggers** (`triggers.py`) enqueue `ai_agent_run` jobs through `app.queue` from the contact branch
  of `POST /api/events`, `automations.on_opportunity_stage_changed` and the appointment services. A
  number no contact holds never triggers. A staff text or call (`_send_to_contact`, `_place_call`)
  puts sleeping agents to sleep on that customer and cancels their queued runs, RELEASING the job's
  dedupe key like `_drop_pending_reminders`. A hook never breaks the request that called it.
- **Access:** `/api/ai/*` is ADMIN + DISPATCHER and 403 for a TECH or any restricted user; logs,
  metrics, gaps, connections and settings are ADMIN. `test_ai_permissions.py` enumerates the router.
- The worker runs agent runs as ordinary jobs; a failed run is logged as `error` and never retried
  (a retry could text a customer twice). See the 2026-09-15 AI Agents amendment in `DECISIONS.md`.

## Voice agents are edited here and published to owen-main (2026-09-25)

A Voice agent is created and edited in AI Agents; owen-main runs the call. **`app/ai/voice.py` is
the ONE place** a CRM config meets owen-main's `agent_versions.config` (its docstring is the key
table). A voice agent may have only `transfer_call`, `end_call`, `capture_lead` — **never
`send_text`** (owen-main refuses `send_sms` on owen_voice) — and no triggers, schedule, AI
connection, knowledge bases or escalation users: the API refuses them (`voice.clean`), not just
the UI. **Knowledge over 6,000 characters refuses to publish**, with the number.

- **Publish never waits on owen-main.** It writes the version, an `ai_voice_pushes` row and one
  `ai_voice_push` job (`app/ai/push.py`); the worker sends `POST /api/crm-link/agent-versions`.
  Unreachable → retried by `app.queue` (10 attempts); a 4xx → refused, not retried. Until owen-main
  answers with the version it stored the agent reads **"Published · not yet live on the phone
  system"** — never "live". Retry: `POST /api/ai/agents/{id}/push` (ADMIN). A newer publish
  supersedes a push in flight and releases its dedupe key.
- **owen-main** (`app/integrations/crm/agent_versions.py`): finds the agent by NAME and never
  creates one (404), validates as activation does (422), and is idempotent on `crm_version` —
  pushing CRM version 7 twice makes one owen-main version.
- **Import the live agent once** (from `backend/`): `uv run python -m app.ai.import_voice_agent`
  (DRY RUN; `--commit` writes; `--agent NAME`). Creates the agent ANSWERING calls with mode
  Off (phase 2c) + version 1, recorded live only when it maps back to exactly the live config;
  never overwrites an existing CRM agent; never writes to owen-main; prints no persona or
  knowledge. See DECISIONS.md.

### Answering calls is its own switch (phase 2c, 2026-09-25)

A voice agent has TWO controls and they never stand for each other: **"Answering calls"**
(`ai_agents.answering_calls`, default false; does owen-main have this agent's version ACTIVE?)
and the mode, shown as **"What it may write here"** (Off / Suggest / Auto-pilot — CRM writes
only). `POST /api/ai/agents/{id}/answering` `{"on", "confirm"}` is ADMIN only and confirmed both
ways; a text agent refuses it (400). On → the published version is activated on owen-main (no
new version there); Off → owen-main's `{"agent_name", "deactivate": true}`, and a caller then
reaches the flow's fallback (voicemail) — not a failed call. Publish sends `activate =
answering_calls` and never deactivates by itself. All of it rides the ONE queued push in
`app/ai/push.py`. The chip is the server's label ("Answering calls", "Not answering calls",
"Answering calls — not with this version", "Published · not yet live on the phone system", …);
never "Answering" unless owen-main said THIS version is active. The import creates the live
agent **answering, mode Off**. Making Off block activation was tried and rejected — the import
would have read "off" about the live receptionist. See DECISIONS.md.

## Retell voice agents (2026-10-06)

Plan and the cross-repo contract (C1–C7): `docs/RETELL-PLAN.md`, the same file in owen-main.
Retell's dashboard owns how an agent talks; the CRM owns the business. **The CRM never talks to
Retell** — owen-main holds the key; `tests/retell_guard.py` refuses any retellai.com lookup.

- **Config** (`app/ai/voice.py`): `engine` ("" / owen_voice / retell), `retell_agent_id` (required
  to publish a Retell agent; persona, voice, model and knowledge are then neither required nor
  sent), `request_change` (Retell only), and `context_sources` — six switches, all OFF, **never
  sent to owen-main**. Agent edits are ADMIN-only, so are the switches.
- **The brief** (`app/agent_context.py`): with `agent_name` naming a voice agent, the answer is
  built from its PUBLISHED switches, and a Zuper-only customer can be known (`source: "zuper"`,
  via `dispatch_jobs.phones`). Without it: the 2026-09-24 answer, byte for byte. The matching rule
  (`identify`) is in the module docstring and DECISIONS.md — two people on a line is unknown.
- **Change requests** — `POST /api/agent-requests` (`app/agent_requests.py`, `events:write`): an
  urgent task on the caller's card ("AI: <agent>"), else a Dispatch item `ai_change_request` + the
  bell. Idempotent (`ai_agent_requests`), nothing queued, `zuper_quiet`.
- **Phone numbers / spend cap** — AI Agents → Phone numbers (ADMIN): `/api/ai/phone-numbers`,
  `/api/ai/agent-spend`, relayed through `crmlink`; nothing asked while the link is unset; an
  after-hours assignment needs hours (none invented); a hand-built flow is replaced only after a
  second confirmation (owen-main's 409).
- The thread shows Retell's summary, cost and "Retell v<n>" (`ai_call`); a live AI call is also a
  desktop notification once (`lib/desktopAlerts.ts` `showCall`). See DECISIONS.md, 2026-10-06.
- **AI Agents → Calls** (2026-12-18): every call an agent answered, newest first, from contact AND
  number-only threads (`GET /api/ai/calls`, `app/ai/calls.py`; `GET /api/calls` reads contact threads
  only) — player, Retell summary, transcript, "Open conversation"; filters agent / outcome / dates /
  search; by default only calls Retell answered with a recording, and the next one plays by itself.
  Module audience (`api.VIEW`), reads only. `uv run python -m tests.browser_ai_calls`.
- **The office is texted after every AI call** (`app/ai_call_notify.py`, job `ai_call_notify`) —
  the ONE exception to "no automatic texts", because it is INTERNAL: recipients ONLY from
  `AI_CALL_NOTIFY_NUMBERS` (empty = off), a number any contact holds is refused, never the
  caller, one text per call, through `get_transport()`, ~120 s after the call. The link is the
  conversation deep link `CRM_PUBLIC_URL/conversations?thread=<c12|n3>` (no default; opens the
  call's player after sign-in) — never the recording relay's URL. Format (2026-10-08): blocks
  with blank lines, header with the caller as `+1 XXX-XXX-XXXX`, "Recording: <link>" or
  "Recording not available yet. The call is on:" + link. See DECISIONS.md, 2026-10-06 (AI call
  notifications) and its 2026-10-08 amendment.

## A live AI call: Listen / Take over (2026-09-23)

While an AI agent is on a call, `components/LiveAgentCall.tsx` (mounted once in `App.tsx`, left of
the bell) shows "AI is on a call with …" with **Listen** and **Take over** (confirmed first). It
polls `GET /api/live-calls` every 5s, and only for `canOpenAiAgents`. `app/live_calls.py` relays to
owen-main's `/api/crm-link/live-calls[/{linkedid}/listen|takeover]` through `crmlink`, ADMIN /
DISPATCHER only (`ai.api.VIEW`), always with the SIGNED-IN user's email — owen-main rings that
user's `PJSIP/operator-<slug>` browser line, and refuses an email not on its softphone roster.
Unconfigured link: `{"calls": []}`, no request. Never exercised on a real call. See DECISIONS.md.

## The voice agent knows who is calling (2026-09-24)

`POST /api/agent-context` (`app/agent_context.py`) — owen-main asks it as a voice agent answers,
with the feed's `events:write` token (`auth.EVENTS_WRITE_PATHS`; a TECH or a restricted owner is
refused). Body: `{"caller_number"}` only (any other key is 422). Last ten digits, exactly ONE
contact: none, a fragment, or a household of two is `{"known": false}` and nothing else. Known:
`contact{first_name,last_name}`, the most recently updated OPEN card's `{title,stage,pipeline}`,
the next visit not cancelled `{starts_at,title}`, `last_contact_at` (call/text/email/WhatsApp,
never a note, never an unsent text). **Never** money, notes of any kind, Checklist, email,
address. Pipelines hidden from the token's owner (`pipeline_access`) are hidden here too.
owen-main renders it (`integrations/crm/caller_brief.py`, `context_provider.kind: crm_link`).
See DECISIONS.md.

## Zuper: the source of truth for jobs — built, switched OFF (2026-09-16)

`backend/app/zuper/` (read `__init__.py` first). The CRM captures customers; Zuper owns jobs,
quotes, invoices, payments and reports. Every rule: the 2026-09-16 Zuper amendment in `DECISIONS.md`.

- **What reaches Zuper:** a Retail card only when an ADMIN / unrestricted DISPATCHER presses **Send
  to Zuper** (`POST /api/opportunities/{id}/zuper/send`; name, phone and the JOB's address first);
  an AHS email card automatically; the day-one load (`python -m app.zuper.load`, dry run; all AHS +
  Retail Scheduled / Inspection / Estimate / Estimate Sent open / Invoice open+won); new qualifying
  Workiz jobs before cutover (the sweep). Leads never. An AI agent only SUGGESTS a send.
- **A sent card is a mirror — `app/zuper/locks.py`.** Stage, visits, job address, value, title,
  status, pipeline, owner, and its customer's name / phone / email / address answer **409 "Change
  this in Zuper"** on every path. A new route that edits any of them must call the lock. Notes,
  Checklist answers and tasks still sync both ways. Agents turn change requests into urgent tasks.
- **No automations on Zuper jobs:** paid → Won and declined → task were dropped;
  `app/zuper/outcomes.py` is the switched-off hook.
- **Lead outcome** (`app/lead_outcomes.py`, CRM-only): required when a never-booked card is closed
  lost / abandoned; "Other" needs a note; modal, bulk, AI action, `GET /api/reports/lead-outcomes`.
- **Off three ways:** `ZUPER_SYNC_ENABLED` (default false — zero requests, nothing queued, the
  webhook 503), the Settings → Zuper switch (refused until the setup check passes and every
  confirm-by-hand item is ticked), and `ZUPER_API_KEY` / `ZUPER_API_KEY_FILE`.
- **`app/zuper/client.py` is the only code that talks to Zuper:** a denylist (texting, calling,
  every send, portal invites, notifications, any write to money documents) and an allowlist are
  checked before a request exists. **No test reaches Zuper:** `tests/zuper_guard.py`; mock with
  `tests/zuper_fake.py` (fixtures `fake`, `zworld`, `armed`, `loaded` in conftest).
- **CRM changes are queued by a flush listener** after the ROOT commit (a SAVEPOINT commit does
  not count). A session with `info["zuper_quiet"]` queues nothing (the sync, the Workiz importer);
  the 15-minute sweep finds those by content hash. `zuper_*` jobs run on the worker's Zuper thread,
  never the main drainer.
- **Deletes are mirrored both ways** for sent jobs / customers, snapshotted first, restorable from
  Settings → Zuper; a contact with unsent cards or conversations is never deleted by Zuper.
- **Workiz cutover date** (Settings → Zuper): before it the importer's job changes are pushed; on
  and after it the importer refuses (exit 10).

**The CRM imitates Zuper (2026-09-23).** The direction is reversed: Zuper's boards are the
truth and the CRM copies them — same AHS / Retail pipelines, same stage names in Zuper's order,
same job information, every change replicated by webhook (instant) and the 15-minute sweep
(backstop). `ZUPER_PULL_ONLY=true` makes it one way: the engine drops what it would have
written, the listener queues no push, the sweep runs its Zuper half only, Send to Zuper answers
409, and `client.request` refuses every non-GET before a connection exists — except registering
the webhook from the operator's command. `python -m app.zuper.mirror` (dry run; `--commit`)
lines the two sides up: `boards` (stages become the category's statuses; a renamed stage keeps
its deals — `mirror.ALIASES`), `links` (job ↔ card by Workiz job number, customer ↔ contact),
`backfill` (pull every job). See the 2026-09-23 amendment in `DECISIONS.md`.

**An AHS work-order email is the ONE thing that still creates a job in Zuper (2026-09-28).**
Zuper has no email ingest at all — no endpoint, and a workflow is only ever started by a record
event — so the CRM creating the job is the only path that exists, and the owner lifted the
read-only rule for this path only. `ZUPER_AHS_EMAIL_CREATES_JOBS=true` (with `ZUPER_PULL_ONLY`)
turns it on. `engine.may_create_in_zuper` decides, from the CARD: the switch, `created_by = "AHS
email"` + its `ahs_job_id`, and still on the pipeline `CATEGORIES` maps to **AHS - Inspection**.
`client.ahs_create()` is the only scope a write gets through, and only three POSTs are on
`AHS_CREATE_WRITES` — customer, job, note. **No PUT and no DELETE anywhere on that list**, no
status is ever named, and the visit and tasks are not sent. Any other card still answers with
the pull-only sentence. **Since 2026-11-06 the job is created on "AHS Simple Flow"**
(`ZUPER_AHS_EMAIL_BOARD`, found by name; missing = nothing created), so it lands in that board's
NEW column "Got a job from AHS"; each field carries its Zuper group. **Since 2026-11-25**, with
`ZUPER_AHS_EMAIL_TASKS=true`, the BOARD's own task list (not the CRM's tasks) rides inside the
same `POST /jobs` — Zuper adds none to an API-created job by itself; refused = the job is made
again without them. The CRM's AHS pipeline still mirrors AHS - Inspection. See the 2026-09-28,
2026-11-06 and 2026-11-25 amendments in `DECISIONS.md`;
`tests/test_ahs_email_creates_job.py` pins it. **Since 2026-12-23** a
person Zuper already has (two of email / phone / full name agree, `zapi.find_same_customer`) gets the
job under THAT customer, which is never changed.

**Six regional boards (2026-09-24)** — Miami / Sarasota repair, roof replacement and gutters —
are in `mapping.MIRROR_ONLY_CATEGORIES`: `mirror --phase boards` makes a CRM pipeline for each
one the account has, and links / backfill / webhook / sweep pull their jobs. Setup, its check, the
load and Send to Zuper still know `CATEGORIES` (AHS, Retail) only; a regional card is never sent.
**AHS Simple Flow is mirrored too (2026-12-18)** — it is on `MIRROR_ONLY_CATEGORIES`, so a card
whose job is on that board moves to a CRM pipeline of that name and stage, and its visits come with
it. `mirror --board NAME` (repeatable) limits all three phases to the named pipelines, so one board
can be lined up without making every other mirror-only board.

```bash
uv run python -m app.zuper.mirror           # DRY RUN; --commit; --phase boards|links|backfill
uv run python -m app.zuper.setup            # DRY RUN checks; --commit makes the AHS / Retail categories
uv run python -m app.zuper.load             # DRY RUN day-one load; --commit sends, resumable
uv run python -m app.zuper.webhook          # DRY RUN lists Zuper's webhooks; --commit registers ours
```
The load STOPS on the first record of a kind Zuper refuses (the bodies are unverified), with Zuper's
message; later refusals are counted with their reason. The webhook command makes one webhook per
(module, event) in `webhook.EVENTS` (UNVERIFIED names — fix that one constant on a refusal), with
the `X-Webhook-Token` header (`TOKEN_IN = "url"` puts `?token=` on the URL instead); never prints
the token. Zuper did not list webhooks on the first live check, so every webhook the CRM registers
is also a `zuper_mappings` row (crm_type "webhook", "creating" before the POST): no duplicates even
unlisted, and the setup check's webhook item passes on those rows. Category / status create bodies
are UNVERIFIED: `zapi.create_first_accepted` tries each candidate shape only while Zuper REFUSES
(live: the wrapped category body got "Category Name Missing"), and the setup report names the one
accepted.

## The Dispatch page (2026-09-30, phase 1 — reads Zuper, writes nothing)

`backend/app/dispatch/` (read `__init__.py` first) and Dispatch in the left menu. What the office
must do next — new jobs nobody called, inspections / repairs just finished (pictures stopped for
20 min), missed calls and texts, visits to book, Zuper not updated after a conversation, today's
visits, jobs gone quiet — from Zuper's three pipelines and every call (Quo + CRM line, already
here; Zuper Connect, read by the pass). Every rule and limit: the 2026-09-30 Dispatch amendment
in `DECISIONS.md`.

- **Off unless `DISPATCH_ENABLED=true`**, and only while the Zuper sync is armed. The pass runs
  on the worker's Zuper thread every `DISPATCH_POLL_SECONDS` (150); a failure is the page's
  heartbeat error, never a crash. By hand: `uv run python -m app.dispatch.service` (dry run;
  `--commit` keeps what it found).
- **Rules are pure** (`rules.py`, `tests/test_dispatch_rules.py`). An item's `key` names its
  evidence; Done / Wrong stand until NEW evidence makes a new item; an open item the rules stop
  finding is `resolved`. A finished column must be named in `config.CLOSED` (by name, never by
  Zuper's status type); items about the customer (`rules.OUTLIVES_JOB`) never close with the job.
- **Zuper Connect is still denylisted.** `client.connect_read` allows exactly the call-history
  search and call details; nothing else on that host.
- **The bell rings once per event** (`dispatch_events`); the first pass after a deploy rings
  nothing. Desktop notifications: `frontend/src/lib/desktopAlerts.ts` ("Turn on desktop alerts"
  in the bell).
- **Access:** ADMIN + unrestricted DISPATCHER; pipeline permissions hide boards here too.
- A stage Zuper gains later produces no item until it is named in `dispatch/config.py`; the
  page's header lists stages it does not know.
- **Phase 2 — the AI** (`dispatch/ai.py`, routes in `dispatch/assist.py`): explanations, field
  suggestions (Approve = "I'll do it in Zuper"; never applied), 3 booking slots
  (`dispatch/booking.py`, pure), the Ask chat. OFF until an ADMIN picks a connection and switches
  it on in Dispatch → Settings; "Pause all AI agents" and the daily cap stop it too — and then no
  request leaves. Change `dispatch/playbook.py` when the team changes a board.
- **The assistant's chats are SAVED** (2026-10-01, `dispatch/chats.py`, `dispatch_chats` /
  `dispatch_chat_messages`): every question, answer, tool step (what it looked up and got back),
  model, tokens, error and the person's thumbs up / down + note — for reviewing and improving it.
  The server keeps the history (the browser sends only the new question). Own chats only; an
  ADMIN reads everyone's, read-only. "Delete" only archives.
- **Check Zuper, no AI** (2026-10-13, `dispatch/briefs.py`, `GET /api/dispatch/check`, the
  "Check Zuper" tab): fixed English/Spanish patterns read every call and text into signals
  (confirmed, cancel, on the way, done, sent to AHS, a day agreed) and fixed rules say what Zuper
  needs, each with its evidence; a fix only where unambiguous, through the OFF write switches,
  never a board move; test jobs skipped. The chat's `zuper_check` / `customers` tools read the same
  briefs — start there, `search_comms` only for one conversation. The availability reader retries
  a failure only on new messages or after 6 h, with its own 150 a day. See DECISIONS.md.
- **Scheduling in the chat** (2026-10-14): `booking_options` (3 best times for one job, with
  fit / why, respecting the customer's limits from calls — `briefs.booking_limits`) and
  `plan_schedule` (week-by-week plan; leaves out holds / visits that happened / visits on the
  customer's other job; `flags` = who cannot do which times). Shown as cards under the answer
  (`BookingOptionsCard`, `PlanCard`, lazy Leaflet `PlanMap`); no booking buttons. Since 2026-11-19
  every plan follows the owner's rules (Simple Flow + Retail by default, repairs only with the
  customer's OK, CALL FIRST, one-day customers first, crew days, rain flagged) — see "Technician
  routes" below. See DECISIONS.md.
- **Spreadsheets in the chat** (2026-10-01): "Attach Excel" (`POST /api/dispatch/chats/files`,
  .xlsx/.xlsm/.csv, 10 MB) — `dispatch/sheets.py` reads every sheet top to bottom (header = first
  row with text), `dispatch/compare.py` matches each row to a Zuper job (job # → phone → name →
  address) and names every difference; the chat's `read_file` / `compare_file` tools, and
  `GET /api/dispatch/chats/files/{id}/comparison.xlsx`. Only the parsed rows are stored.
- **It reads like the office** (2026-10-08, `dispatch/lookups.py`): `day_schedule`,
  `compare_schedule` (an Excel's dated visits vs Zuper and the calls), `search_comms` (any
  number, full transcripts on ask), `activity_log`, `job_notes`, `tech_day`. The reader keeps
  note TEXT (`dispatch_notes`) and Zuper's activity log (`dispatch_activity`); a line with
  source `API_KEY` is OUR script, shown in Zuper under Owen's name — never say Owen did it.
  Zuper has no live location. A visit is confirmed only by a call or text. Runs on a
  **DeepSeek** connection (provider `deepseek`) — customer data goes to DeepSeek; see the
  2026-10-08 amendment in `DECISIONS.md`.
- **Remaking the schedule** (2026-10-08, `dispatch/scheduling.py` + `planner.py`): every job that
  needs a visit (to book, rescheduled, or a visit that passed / has no time), AHS boards by
  default, unreached customers as CALL FIRST, the customers' limits from the calls; the most
  jobs with the least driving (multi-start + local search). Kept in `dispatch_plans`; the
  Excel (`/api/dispatch/plans/{id}/schedule.xlsx`) and the week calendar show the same plan.
  Driving is an estimate (the owner's choice). See the second 2026-10-08 amendment.
  **What each customer said about WHEN** (`dispatch/availability.py`, `dispatch_availability`):
  the AI reads all their calls and texts (21 days, whole transcripts) once per change, saves
  limits + quotes, and every plan applies them; the office can correct one (it stands).
- **Phase 3 — the agent applies a confirmed change in Zuper** (`dispatch/writes.py`, routes in
  `dispatch/act.py`): BUILT AND OFF. Needs `DISPATCH_ZUPER_WRITES=true` AND an ADMIN's master +
  per-action switch (typed "TURN ON", every flip in `dispatch_write_log`); writes only through
  `client.dispatch_write()` (four requests, no DELETE), reads the job back, never retries.
- Never a closing stage or another board; the job-address body is UNVERIFIED. The boss agrees and
  `zsafety.py` passes before anything is switched on — see the phase 3 amendment in `DECISIONS.md`.


## Speed to lead (2026-10-15) — Reporting → Speed to lead, read only

`backend/app/dispatch/speed.py` (docstring first), `GET /api/dispatch/speed-to-lead`, the Reporting
tab (`components/SpeedToLeadReport.tsx`, Dispatch audience only) and two sheets in the nightly KPI
Excel. A lead is a Zuper job on AHS - Inspection / AHS Simple Flow (only with an AHS Job ID —
hand-made repairs there have none; 2026-12-07) / Retail / a regional board (never Repair &
Review, never "TEST…"). The clock starts at the job's creation — or the customer's own call / text
in the 3 days before — and stops at the first call, text or answered call by a PERSON (an AI
agent's answer never counts: `comms.by_ai`). **Business minutes** (the Dispatch clock), the
owner's targets (`dispatch/config.SLA_MINUTES`: AHS 120, Retail 60, missed call 30). It reads the
Dispatch copy, asks Zuper for nothing, writes nothing. Blind spots (Zuper Connect texts, personal
cells, Connect calls before 2026-09-23) are printed under the report. What Zuper itself can show —
only a queue and a breach count, each a write the owner must approve — is
`docs/ZUPER-SPEED-TO-LEAD.md`. A Quo call mirrored while still running arrives "completed", 0 s;
its later recording / transcript now fill the real length (`main._enrich`) — kept as 0 it read
as a MISSED call everywhere (2026-12-07). `uv run python -m tests.browser_speed_to_lead` (from `backend/`)
drives the tab in headless Chromium. See DECISIONS.md.

## The auto-reply to unanswered Zuper texts (2026-10-19, OFF by default)

`backend/app/autoreply/` (read `__init__.py` first). A customer's text or call to the Zuper
Connect line (954) 420-7373 that no PERSON has answered for 5 minutes, around the clock, gets ONE
polite text from that line, written by the "Deepseek" connection from the whole Zuper
conversation, Quo / CRM-line history (with transcripts) and the Zuper job — and a private note
on the job. **It sends by itself**: the owner lifted "no automatic texts" and Zuper's read-only
rule for this feature only. Every rule: the 2026-10-19 amendment in `DECISIONS.md`.

- **Off three ways:** `ZUPER_AUTOREPLY_ENABLED` (server; off = nothing read, nothing sendable),
  Dispatch → Settings → Auto-reply (off), "Pause all AI agents". **Test mode is the default** —
  only `config.TEST_CUSTOMERS`; real customers need an ADMIN to type "TURN ON". 30 a day.
- **The send is still denylisted.** `client.autoreply_write()` is the ONE way past, for
  `POST /customers/{uid}/send` in its exact shape `{"type": "SMS", "sms": {"body", "to"}}`, plus
  `POST /jobs/{uid}/note`; every other non-GET in that scope is refused. Zuper sends from its
  System Notification Number — checked before every send; not 19544207373 = nothing sent.
- **Rules are pure** (`rules.py`, `tests/test_autoreply_rules.py`): workflow texts (matched by
  wording — Zuper labels them "Owen" / "Zuper") are not a person answering; ok / thanks / C /
  STOP open nothing; once per stretch; one text per number per 24 h; nothing older than a day or
  from before the switch-on.
- **The text is guarded** (`writer.refused`): no money, no "approved", no links or other
  numbers, the after-hours words after hours, no fact when upset. Anything refused — or no model
  — sends the fixed wording (`writer.TEMPLATES`, en / es). Phones, emails, addresses are removed
  before the model sees anything (`context.redact`).
- **Exactly once:** `autoreply_log` is unique per stretch and the row is committed "sending"
  before the send; nothing is ever retried. Connect reads it uses: `client.CONNECT_READS`.
- Tests mock Zuper and the model at the HTTP boundary (`tests/test_autoreply_service.py`).

## The agent registry (2026-10-21)

`backend/app/registry/` (read `__init__.py` first) and AI Agents → **Overview** / **Activity**.
Every bot and automation in one list under the boss's ten roles, each with a scope of work, and
a level per action: **Never → Shadow → Approve each → Automatic**. The design is the 2026-10-21
"agent system" amendment in `DECISIONS.md`; what is built is the amendment after it.

- **What an entry IS is code** (`registry/catalog.py`): purpose, covers, channels, never-list,
  actions and which levels each may take. People set role, owner, test flag, daily limit, notes
  and the levels. Only an ADMIN changes anything; more freedom needs a reason + typed PROMOTE.
- **A module asks before it acts:** `registry.service.refusal(db, key, action)` (level + spend
  limits) or `level_refusal` (level only). The auto-reply and the Dispatch assistant's Zuper
  changes are wired. **A new agent or automation must be added to the catalog and ask the
  registry** — the registry itself never sends, calls or writes to Zuper.
- AI Agents rows (`ai_agent:<id>`) mirror their own switches and are never set from here.
- Spend: each entry's tokens × its connection's price; overall limit $25/day by default.
  The first failure of the day rings the bell for admins + the entry's owner.

## The call follow-up (2026-10-21)

`backend/app/followup/` (read `__init__.py` first): when the team's call to a customer goes
unanswered, a text through Zuper from (954) 420-7373, then - no reply after the wait - Anisa
calls from the CRM line through owen-main's `/api/crm-link/agent-calls`. "Call follow-up" in AI
Agents -> Overview: its settings (test only, test numbers, wait, wording, caller ID) and its two
levels (texts, calls) live there. Off unless `CALL_FOLLOWUP_ENABLED`; starts at Shadow on test
customers only; Anisa really dials only when owen-main also has `AGENT_OUTBOUND_ENABLED`. Rules
are pure (`rules.py`). See the 2026-10-21 call follow-up amendment in `DECISIONS.md`.

## The inspection-documentation agent (2026-10-21)

`backend/app/inspection_docs/` (read `__init__.py` first): after an inspection or repair visit,
checks the job has where the leak is, tools & materials, time to complete, photos and a video -
from fields, checklist answers, notes and the technician's reply (AI values must quote their
source) - and raises a `missing_docs` Dispatch item + bell, texts the technician (Shadow by
default) and later can have "DTR Inspection Assistant" call them (Never by default). Reads Zuper
only. Off unless `INSPECTION_DOCS_ENABLED`; settings (technician phones, waits, test jobs) in AI
Agents -> Overview. See the 2026-10-21 inspection-documentation amendment in `DECISIONS.md`.

## The post-inspection report (2026-10-21)

`backend/app/inspection_report/` (read `__init__.py` first): when an inspection's pictures have
been quiet for 30 minutes, a vision model picks the key pictures and writes a DRAFT report (title,
summary, findings) for Dispatch -> Reports, where the office edits and approves it. Nothing is sent
to the customer; nothing is written to Zuper. Off unless `INSPECTION_REPORT_ENABLED`; needs a
vision connection (OpenAI / Anthropic) in AI Agents -> Overview -> its settings. See the
2026-10-21 post-inspection report amendment in `DECISIONS.md`.

## The field technician briefing (2026-10-21)

`backend/app/tech_briefing/` (read `__init__.py` first): at 6 PM the day before, one text per
technician with tomorrow's visits - time, place, what the inspection found, time to complete and
what to bring (an AI suggestion only when nothing was recorded, marked so). Phones come from the
Inspection documentation settings. Off unless `TECH_BRIEFING_ENABLED`; Shadow and test
technicians first. See the 2026-10-21 field technician briefing amendment in `DECISIONS.md`.

## Payments & collections - the "Collections" page (2026-10-21)

`backend/app/payments/` (read `__init__.py` first) and **Collections** in the left menu: what each
customer agreed to pay and when (50/50 and other splits), due / overdue parts as Dispatch items in
"Payments to collect", proof screenshots, suggestions from Zuper's invoices and from customers'
pictures that a person confirms, and a chat that updates it all - every change through
`payments/ledger.py`, the latest undoable; an amount the person never typed is refused in code.
**Not "Payments":** GoHighLevel's Payments module stays removed (`tests/test_frontend_nav.py`).
Background pass off unless `PAYMENTS_ENABLED`; customer reminders need the registry level AND
`PAYMENTS_TEXTS_ENABLED`. See the 2026-10-21 payments amendment in `DECISIONS.md`.

## Daily report & insights - Reporting → Insights (2026-10-22, agent #10)

`backend/app/insights/` (read `__init__.py` first) and the **Insights** tab on Reporting (Dispatch's
audience). The AI reads every call and text ONCE (`conversation_reads`) and tags it - still
leaking, asked us back, complaint, upsell interest, payment issue, praise, schedule change - each
tag with the customer's EXACT words (`conversation_signals`; an invented quote is dropped).
`metrics.py` is the ONE place every KPI is computed (callbacks charged to the ORIGINAL job's
technician, as `kpi_report`), over Day / Week / Month / Quarter vs the previous period. Still
leaking / come back / complaint → ONE Dispatch item in "Customer issues" (`customer_issue`, a
fed kind) + the bell; still leaking resolves itself when a visit is booked. "Ask for a KPI" only
composes the fixed metrics (never a query) and flags any number the tools did not return; a
result can be pinned (`insight_saved_kpis`). Excel with native charts, CSV per table. Reading is
off unless `INSIGHTS_ENABLED`; the report works regardless. Nothing is sent, nothing reaches
Zuper. See the 2026-10-22 insights amendment in `DECISIONS.md`.

## Reviews & QC - agent #9 (2026-10-22, OFF)

`backend/app/reviews/` (read `__init__.py` first). Two days after a job reaches Repair Complete,
if the customer said nothing unhappy (Insights signals, open issues, a callback job, money due,
STOP, asked in 90 days), it texts from the Zuper line: how did we do, 1-5. A 5 gets a thank-you +
the Google review link; 1-4 or a leak gets "what could we have done better?" + a `low_rating`
item in Dispatch "Customer issues" + the bell, and once they answer, the link too. **The link
goes to EVERY customer who answers, never only the happy ones (Google's review-gating rule).**
Its own Zuper send scope `client.reviews_write()`; the auto-reply leaves a customer alone while
this agent talks to them (`reviews.service.active_on`). Off unless `REVIEWS_ENABLED`; texts need
`REVIEWS_TEXTS_ENABLED` AND the registry's "Text customers" (Shadow by default); calls at Never;
test customers only; no link until `review_link` is set. Never moves a Zuper column.

## The weather agent (2026-10-22, OFF)

`backend/app/weather/` (read `__init__.py` first). Every 3 hours, the National Weather Service's
hourly forecast at each job's 2.5 km grid (`nws.py` is the ONLY code that calls api.weather.gov;
only rounded positions leave the CRM) and Florida's official alerts. Dispatch "Weather" items: a
booked visit at 50%+ rain in its hours, heavy rain over open leaks, roofs to check after a storm;
the bell within 48 h; texts only to the numbers in its settings (Shadow first). It also feeds
scheduling: `booking.slots(rain=...)` skips rainy times, and the assistant has a `weather` tool.
Off unless `WEATHER_ENABLED`. No test reaches the NWS (conftest's refusing transport).

## Speak instead of type in the AI chats (2026-10-22)

`components/MicButton.tsx` sits beside the box of every AI chat - the Dispatch assistant,
Collections, Insights' "Ask for a KPI", an agent's Try it - and a new chat box gets one too.
Press, talk, press again: the browser records (MediaRecorder; MP4 on an iPhone), `POST
/api/speech/transcribe` (`app/speech.py`, Dispatch's audience) transcribes it with the OpenAI
connection (the one picked for transcription in Dispatch → Settings, else the first OpenAI one),
and the words are ADDED to the box for the person to read and send. Nothing is sent by itself;
the recording is not kept; 2 minutes / 10 MB; "Pause all AI agents" stops it.

## Owen AI creates new customers and jobs, on Approve (2026-11-19)

Owen pastes a lead in an Owen AI chat; `propose_new_lead` (`app/owen_ai/leads.py`) stores a PENDING
customer + job (board Retail by default, title `<First Last> Retail`, the lead as a private note) after a
duplicate check (email, full name, CRM phone). **Only Owen's Approve** (Proposals tab → New customers)
creates them, inside `client.owen_ai_lead_create()`: at most `POST /customers_new`, `POST /jobs` for that
customer (no status, visit or technician — it lands in the board's NEW column) and one wrapped private
note on that job; no PUT, no DELETE. Off unless `OWEN_AI_LEADS_ENABLED=true`; registry action
`zuper_create`. See DECISIONS.md.

## Owen AI changes Zuper when Owen says "do it" in the chat (2026-11-21)

`backend/app/owen_ai/changes.py` (docstring first). From the calls and texts Owen AI proposes what
Zuper needs — a column on the job's OWN board (any, closing ones included, with that column's
questions answered), the visit time, the technicians (+ the Technician field), one job field, the
job's address, the customer's names / email / phones / address, a private note, pictures Owen
dropped in the chat ADDED to the gallery. `propose_zuper_changes` reads Zuper and stores ONE pending
`owen_ai_change_sets` row per chat; it writes nothing. **The OK is Owen's own later message in the
same chat** — no button: `apply_zuper_changes` refuses unless the message being answered is kind
`chat`, newer than the list, in that chat, and quoted in `owen_said` (`changes.answering_message`,
set by the runner). Then the gate, the registry, a safety read (no customer notification rule, no
customer feedback requests, system texts only from (954) 420-7373), an atomic claim, a re-read
(changed since = SKIPPED), the writes inside `client.owen_ai_change()` (that change's requests only,
no DELETE, no board change, nothing that sends), a read-back, never a retry. 24 h, then expired.

- Off unless `OWEN_AI_ZUPER_CHANGES_ENABLED=true`; registry action `zuper_change` on `owen_ai`.
- Pictures: `POST /api/owen-ai/threads/{id}/uploads` (owner, JPEG / PNG / WebP / HEIC sniffed;
  WebP / HEIC become JPEG), on the owen_ai_pictures volume under `chat-uploads/`
  (`app/owen_ai/uploads.py`); the message carries `upload_ids`; Claude Reads them.
- The UI: `components/owenAi/ChangeSetCard.tsx` under the answer that listed it; the attach button,
  paste and drop on the composer. Owen AI's rules: `owen-ai/.claude/skills/zuper-changes`.
- Tests: `tests/test_owen_ai_changes.py`, `tests/test_owen_ai_changes_ui.py`. See DECISIONS.md.

## Technician routes: the owner's scheduling rules, in Owen AI and Dispatch (2026-11-19)

Owen AI's `plan_routes` (`app/owen_ai/routes.py`) makes the SAME DRAFT plan as Dispatch → Remake
the schedule and its chat's `plan_schedule` (`dispatch/scheduling.make_plan` → `planner.plan`), kept in
`dispatch_plans` (source `owen_ai`) and drawn under the answer from the plan link
`/dispatch?tab=book&plan=N` (`lib/owenAi.ts` `PLAN_LINK`, `PlanCard` + its lazy Leaflet map). **Nothing
is booked and nothing reaches Zuper.** One set of rules for every plan:

- **Boards:** `boards="active"` (default) = AHS Simple Flow + Retail (+ regional copies); `ahs` adds the
  old AHS boards; `all`. Simple Flow's columns mean something only to the planner
  (`scheduling.simple_flow_need`) — its first column also holds booked inspections, so it is in no
  `BOOK` / `NEEDS_DATE` group. It IS in `config.BOARDS` now (no more `off_board` items for it).
- **A repair goes in only with the customer's OK** (`dispatch/readiness.py`): an accepted / signed
  proposal (`ZuperDocument`, `ZuperProposalLine`), AHS's authorization (an "AHS Approved" move or
  column, Simple Flow's move into Proposal Creation after the inspection, an AUTHO # in a note, the
  "AHS authorized" field, the AHS email event), Retail's "Option chosen", or a yes passed in
  `agreed` with the customer's own words — remembered 21 days through `dispatch_plans.params`. A
  newer DECLINED proposal wins. The rest are `waiting_ok`, with what was checked. Callbacks too.
- **An inspection nobody verified by phone is CALL FIRST:** a talked call (30 s+, a person, after the
  job came in), "Service address verified", or a welcome call followed by a booking.
- **One-day customers first** (`planner` score + start order); **crew** in `dispatch_settings.technicians`
  (`dispatch/crew.py`): `on_call` + `only` ranges (Owen), `off` ranges, per-range `max`; `booking.works`
  / `day_max` also drive the one-job booking options. The Settings page never sends those keys back
  (`forPageSave`; the server merges). Seed the decided crew: `python -m app.dispatch.crew` (dry run,
  finds Marx's exact Zuper name) then `--marx "Name" --commit`.
- **Rain is a flag only** (`scheduling.weather_flags`, the kept NWS forecast; off with `WEATHER_ENABLED`).
- Tests: `test_dispatch_route_rules.py`, `test_dispatch_planner.py`, `test_owen_ai_routes*.py`. See
  DECISIONS.md.

## AHS authorized a repair → Dispatch (2026-10-01, OFF on owen-main)

`backend/app/ahs_authorizations.py`, `POST /api/ahs-jobs/authorizations` (the feed's
`events:write` token, in `auth.EVENTS_WRITE_PATHS`). owen-main recognises ONE note template as
AHS approving a repair — `Note Added in Frontdoor System NCC $#### Net Total $#### AUTHO #
####RNCL Thanks for being the best!` — and "items to service have been updated" as a maybe, and
posts them here only while `CRM_LINK_AHS_AUTHORIZATIONS_ENABLED=true` over there (default false).
**Only one real sample existed when this was built — watch the first ones.**

- `authorization` → a `DispatchEvent` + the bell (`dispatch.alerts.fire`, kind `ahs_approved`,
  "AHS approved #<n>: $<net>") + a `DispatchItem` in "Book a visit". `authorization_possible` →
  the item only (`ahs_items_updated`), no bell. No table, no migration.
- **Idempotent** per `ahs_auth:<job>:<autho>` (per email for the maybe): a repeat is 200
  `existing`, writes nothing. **Nothing reaches Zuper and nothing is queued** (jobs counted).
- The job is looked up (AHS email card's `ahs_job_id` → its Zuper job → a Dispatch job with the
  number) and never required: not found still rings, with the AHS number in the item.
- **A Dispatch pass never resolves these items** (`rules.FED_KINDS`); Done / Wrong close them.
  See the 2026-10-01 amendment in `DECISIONS.md`.


## Follow-ups: Hatch-style sequences after a no-answer (2026-11-11, OFF until switched on)

`backend/app/cadences/` (read `__init__.py` first) and Follow-ups in the left menu. A customer a
person called who did not answer (any line) is followed up by a SEQUENCE - Text / Call (me) / AI
call - until they text or call back, someone reaches them, or a person stops it. A CSR's text is
recorded, never a stop. The owner approved automatic texts, AI calls and Zuper notes **for this
module only**. Every rule: the 2026-11-11 Follow-ups amendment in `DECISIONS.md`.

- **Off unless `FOLLOWUPS_ENABLED=true`**, and never together with the old `CALL_FOLLOWUP_ENABLED`
  (both set = neither sends). Registry entry `followups`: texts and AI calls start at **Shadow**,
  test customers only. Sends only from the worker's pass; the page never sends.
- One open follow-up per phone number. Sequences are ADMIN-edited; a running one keeps its copy.
- Zuper writes only inside `client.followups_write()` (the send + a private note). Right before
  each send the Connect conversation is read again. `tests/test_cadences_*.py` pin it.

## Frontdoor, AHS's contractor portal: READ only (2026-11-12, OFF on the server)

`backend/app/frontdoor/` (read `__init__.py` first). Owen AI reads contractor.frontdoorhome.com —
a dispatch's status and what AHS authorized (to us, and what the customer owes on AHS's estimate),
the dispatch list, the invoices — through a headless Chromium logged in as the company. **Nothing
is ever submitted.** `client.py` is the ONLY code that touches Frontdoor; its route guard aborts
every write to a frontdoorhome.com host except the login form and the OAuth token exchange, and
fails the read if the page tries one. Customer names, phones, addresses and note text never leave
the page. The join key is the dispatch number = Zuper's "AHS Job ID".

```bash
FRONTDOOR_READ_ENABLED=true                       # default off: no browser, a sentence
FRONTDOOR_USER=... FRONTDOOR_PASSWORD=...         # or FRONTDOOR_CREDENTIALS_FILE (root-only)
uv run python -m app.frontdoor.service check      # from backend/
uv run python -m app.frontdoor.service dispatch 99913749
uv run python -m app.frontdoor.service dispatches --since 2026-11-01
uv run python -m app.frontdoor.service invoices
```

Tools: `frontdoor_dispatch` / `frontdoor_dispatches` / `frontdoor_invoices`; the inspection report
fills a missing AHS credit from it and warns on a different one. Also gated by the registry's
owen_ai "ahs_read". **No test reaches Frontdoor** (`tests/frontdoor_guard.py`). See DECISIONS.md.

**Many customers at once is a background review** (2026-11-13, `app/owen_ai/review.py`): Owen AI's
`start_customer_review` gathers every open job on a board (dossier + Frontdoor in one browser
session) outside the 15-minute answer limit, writes `review.xlsx`, and queues a message in the
chat so Owen AI writes the list from `customer_review_read`. See DECISIONS.md.

**Owen AI answers up to 3 chats at once** (2026-11-13, `OWEN_AI_PARALLEL`), never two in one chat
and a chat's messages in order. The chat an answer belongs to is `proposals.current_thread()`, a
context variable: never add a module global that a tool reads to know "which chat". See
DECISIONS.md.

## The after-inspection report: Good / Better / Best, editable, no prices (2026-11-12)

Owen AI's `make_inspection_report` now saves the report with versions
(`backend/app/owen_ai/saved_reports.py`) and adds photo pages and the Good / Better / Best pages.
Each option has an AI picture (`infographics.py`), the area it covers drawn on real photos, and
its written scope. **Prices:** shown only when switched on (`gbb.show_prices`), and READ from the
proposal (`proposal`). A typed "$" is refused. The Inspector can be overridden by name.

- **Editing:** anything can be changed afterwards, on Owen AI → **Reports** or by asking Owen AI
  (`get_inspection_report` / `update_inspection_report`). Every save is a new version; a save from
  an older version is 409; restore is a save.
- **Files:** on the owen_ai_pictures volume (`OWEN_AI_REPORT_STORE_DIR`, default
  `<pictures>/inspection-reports`). Each report keeps its own photo copies.
- **Pictures:** about $0.18 each, OFF unless `OWEN_AI_REPORT_PICTURES_ENABLED`. Made only on the
  first save or when a save names them; no customer data in the prompt.
- **CompanyCam:** `companycam_photos` gives Owen AI a job's CompanyCam photos (marked copies too),
  GET only.
- **Tests:** `tests/test_owen_ai_saved_reports.py`, `tests/test_owen_ai_report_ui.py`. Owen's
  steps: `owen-ai/knowledge/gbb-procedure.md`. See DECISIONS.md.

## Job Photos: the CompanyCam copy, by Workiz job (2026-12-21)

`backend/app/job_photos/` (read `__init__.py` first) and Job Photos in the left menu. Our own copy of
every CompanyCam picture (owen-main, `companycam-backup/backup`, taken 2026-10-29) under the Workiz
job it belongs to. **Read-only, and it never calls CompanyCam, Zuper or Workiz.** Dispatch's audience.

- `match.py` decides (job number in the name → CRM link → address + ZIP → exact full name); anything
  else is on the "No Workiz job" tab, never guessed.
- The index is `companycam-backup/gallery/index.sqlite`, not Postgres. Rebuild on owen-main with
  `ops/job-photos-build.sh` (`--index` = seconds, no thumbnails) after a new Workiz export or a
  topped-up copy. A picture without a thumbnail still shows: the API makes it on the spot.
- `uv run python -m tests.browser_job_photos` (from `backend/`) drives the page in headless Chromium.

## Job accounting (2026-12-23)

`backend/app/accounting/` (read `__init__.py` first) and **Job accounting** in the left menu, ADMIN
only. Owen AI reads one finished job (kind `accounting`, a fresh session with only
`accounting_evidence` and `save_job_accounting`) and saves FACTS with exact quotes; `rules.py` (pure)
turns them into the line items and technician pay; the page shows what differs in Zuper, asks what is
not proven, and an admin approves. **Nothing is written to Zuper.**

- Off unless `ACCOUNTING_ENABLED=true` (API and owen_ai containers); registry action `report` on
  `owen_ai`. `ACCOUNTING_SINCE`, `ACCOUNTING_DAILY_READS`.
- A pay rule changes only in `rules.py`, with a real paid job as its test. Never add a default where
  the owner has not decided: `ask` instead.
- "Load the jobs file" reads the office's .md: REAL customer data, never in the repo.
- Tests: `test_accounting.py`, `test_accounting_evidence.py`; `python -m tests.browser_accounting`.

## WhatsApp groups (2026-12-23)

`backend/app/whatsapp/` (read `__init__.py` first), `whatsapp-extension/` and **WhatsApp** in the left
menu. A Chrome extension copies the groups an ADMIN chose, only while WhatsApp Web is open.

- **Read only, and it asks WhatsApp for nothing**: never add a click, open, older-history or download
  call to `reader.js` without the user's yes. WhatsApp's names it relies on are all in that file.
- Its token has the scope `whatsapp:write`: `/api/whatsapp/sync*` and nothing else.
- Every read goes through `service.visible` (ADMIN-only groups, hidden boards). A guess about the job is
  `suggested_job_uid`, never `job_uid`.
- Files: `MEDIA_ROOT/whatsapp`, 25 MB, type decided by the bytes; the owen_ai container mounts it read-only.
- `uv run python -m tests.browser_whatsapp` (from `backend/`) runs the real extension against a stand-in
  WhatsApp page. Install steps: `whatsapp-extension/README.md`. See DECISIONS.md.
