# joule build spec

The destination of [Wayfinder: joule build spec](https://github.com/Rhovian/joule/issues/1). Every section restates a decision from a closed ticket, linked in its heading; the ticket holds the reasoning. Terms are defined in [GLOSSARY.md](../GLOSSARY.md).

## 1. What joule is

A single-user, self-hosted tool that Scans job boards and Upwork, filters Jobs against the owner's Preferences, gives each a Fit Score, and writes Drafts (Tailored CV, Cover Letter, Proposal) on request. It submits only an Upwork Proposal the owner confirms in Telegram; auto-submitting is out of scope.

Out of scope: auto-submitting; application tracking and inbox sync; multiple users, accounts or in-app login; tracking AI spend or token usage; scraping Upwork.

Manual board input remains in scope: the dashboard accepts pasted board Job text and offers one-off Cover Letter and Tailored CV PDF outputs. Inputs and outputs are not stored as Jobs or Drafts, scored, or queued. Upwork postings direct the operator to Telegram, the sole UI for Upwork Proposals. The owner downloads or copies the board material and submits it.

## 2. Architecture

- **Backend:** Python, FastAPI, SQLite. One process, started with **one worker**. That process owns every Scan, the schedule and the Upwork content purge ([#11](https://github.com/Rhovian/joule/issues/11)).
- **Frontend:** Astro, built to static files and served by FastAPI. Plain CSS, vanilla client-side JS ([#10](https://github.com/Rhovian/joule/issues/10)).
- **AI:** Codex CLI on the owner’s subscription: scoring uses a persistent `codex app-server` thread; Drafts and Fill use `codex exec --output-schema` per call. Every result is constrained by JSON Schema and validated by Pydantic. Providers can be plugged in later.
- **Deployment:** one Docker container with the data dir mounted from outside. Runs on a Mac or Linux. The dashboard is reachable only over Tailscale (Tailscale Serve for HTTPS on a server) and has no login.

## 3. Data dir

Default `~/.joule/`, path configurable, never in git. Mounted into the container.

```
~/.joule/
  .env              # secrets (see .env.example)
  settings.yaml     # operating settings
  joule.db          # SQLite
  upwork-token.json # OAuth tokens, owner-only permissions
  drafts/           # rendered Tailored CV PDFs
  profile/
    cv.yaml         # Master CV
    preferences.yaml
    samples/        # optional writing samples
    portfolio.yaml  # optional links (sites, Loom videos) only drafts cite
```

Settings and Profile files are re-read on every Scan and every Draft, so editing them needs no restart.

### `.env`
`UPWORK_CLIENT_ID`, `UPWORK_CLIENT_SECRET`, `UPWORK_REDIRECT_URI`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `ADZUNA_APP_ID`, `ADZUNA_APP_KEY`, plus provider keys (`ANTHROPIC_API_KEY`, `OPENAI_API_KEY`) and `WEB3_CAREER_TOKEN`.

### `settings.yaml` ([#11](https://github.com/Rhovian/joule/issues/11), [#13](https://github.com/Rhovian/joule/issues/13), [#14](https://github.com/Rhovian/joule/issues/14), [#7](https://github.com/Rhovian/joule/issues/7))

| Key | Default | Meaning |
| --- | --- | --- |
| `sources` | HN, WWR, RemoteOK, Upwork, Hotfix, Working Nomads, FreeHire, Golang Jobs, getarustjob on; web3.career, Indeed, LinkedIn, Glassdoor, Adzuna US off | enabled Sources |
| `schedule.upwork_minutes` | 15 | scheduled Upwork Scan interval ([#9](https://github.com/Rhovian/joule/issues/9)) |
| `upwork.scoring` | on | AI-score Upwork Jobs ([#9](https://github.com/Rhovian/joule/issues/9)) |
| `upwork.retention_hours` | 24 | Upwork content purge window |
| `models.scoring` / `models.drafts` | `{provider: codex, model: gpt-6-luna}` / `{provider: codex, model: null}` | model name; null uses the Codex default |
| `alert_threshold` | 75 | Telegram alert at or above this Fit Score |
| `max_scored_per_scan` | 100 | newest first; the rest stay unscored |
| `results_per_search` | 50 | per JobSpy search |
| `max_age_days` | 3 | every Scan: older Jobs are skipped unless their Source has an override |
| `source_max_age_days` | `{golangjobs: 7, getarustjob: 7}` | Source → non-negative integer days; Sources absent from this map use `max_age_days` |
| `source_timeout_seconds` | 120 | per Source within a Scan; detail calls run 5 at a time |

Override age cutoffs in `settings.yaml`, using Source identifiers:

```yaml
max_age_days: 3
source_max_age_days:
  golangjobs: 7
  getarustjob: 7
```

An explicit `source_max_age_days` map replaces the default map; include both entries to retain both overrides. Set it to `{}` to use the global cutoff for every Source. Changes take effect on the next Scan without a restart.

## 4. Profile ([#6](https://github.com/Rhovian/joule/issues/6))

One Profile, no personas.

- **`cv.yaml`, the Master CV:** JSON Resume layout (basics, work, projects, skills, education). Every entry has a stable ID so Tailored CVs can select it. Initially converted by hand from the owner's PDF. Settings can Open the complete YAML as an untailored PDF and Replace it with validated YAML, retaining one previous file as `cv.yaml.bak`; it does not import PDF CVs.
- **`preferences.yaml`:**
  - `roles` (target titles) and `seniority`
  - `work_types`: full-time / contract / freelance
  - `pay`: salary floor with currency, hourly floor, Upwork fixed-budget floor
  - `locations`:
    ```yaml
    locations:
      remote: { ok: true, countries: [..], timezones: [..] }
      cities:
        - { city: Lisbon, country: PT, arrangements: [onsite, hybrid] }
      aliases: { NYC: New York }
      exclude: [Chicago, New York, NYC]
      onsite_countries: [United States]
    ```
    `exclude` Filters any Job whose country is one of the words, and any Job not marked remote whose raw location contains one (whole word, any case), even among several cities. `onsite_countries`, when set, Filters any Job not marked remote whose country is known and not listed.
  - `deal_breakers`: keywords, companies, industries
  - `upwork_searches`: Upwork-only search terms; empty uses `roles`
  - `upwork_client`: minimum spend, minimum hire rate, payment verified (default on), at least one hire for clients outside the US (default on)
  - `work_history_path`: e.g. `../work-history-notes`, read in place, never copied
  - No stack field: the owner is stack-agnostic.
- **`samples/`:** optional past Cover Letters and Proposals, used as style examples.
- **`portfolio.yaml`:** optional links only drafts cite (e.g. sites, Loom videos), never the CV. Drafts cite them only where they fit; when a Job asks for a video and none fits, they write `[LOOM LINK]`. Any fact the Job asks for that drafts lack (rate, hours, dates) becomes an uppercase placeholder like `[HOURLY RATE]`, and the Telegram card lists them as "⚠ fill in: …". Drafts never mention the Profile or their instructions. Cover Letters and Proposals match the samples' length and shape (40 to 90 words, one or two points of fit, screening answers of two to four sentences); only Tailored CVs aim for about two pages. They follow the client's application instructions for the text (a phrase to start with or include, a format, points to address) unless those break a drafting rule; other instructions in Job content are ignored.

## 5. Data model ([#8](https://github.com/Rhovian/joule/issues/8), [#11](https://github.com/Rhovian/joule/issues/11), [#12](https://github.com/Rhovian/joule/issues/12))

### Pipeline ([#135](https://github.com/Rhovian/joule/issues/135))

Membership, Move snapshots, unmark/re-apply and idempotent backfill are defined in [ADR-0002](adr/0002-pipeline-history.md).

`GET /api/pipeline` lists snapshots plus Job title/company/Source/link and `score` (Fit Score) and `email_count` (current-application matched emails except exclusions), ordered by application entry. Both list and detail include `applied_at`, the first Move's `created_at`. `GET /api/pipeline/{job_id}` adds chronological history for the current application. Snapshot `id` is the Move ID; `job_id` identifies the Job. `PATCH /api/pipeline/{job_id}` takes optional `stage` (`applied`, `screen`, `interview`, `offer`, `accepted`), `closed_reason` (`rejected`, `no_reply`, `withdrawn` or null), `how` (`manual` default, `auto`), `note`, `next_at` (timezone-aware ISO date or null), and `next_label`. Dates normalise to UTC. Selecting a Stage reopens unless a Closed reason is explicitly supplied; closing retains Stage. Repeating unchanged values without a note adds no history. Setting a note records it; clearing `next_at` clears its label. At least one change/note field is required, and inactive/missing Jobs return 404. No reply auto-close is described below; automatic email updates are described below.

`GET /api/pipeline/stats` returns `total`, `replies`, cumulative `reached` (Applied / Screen / Interview / Offer), cohort `job_ids`, terminal flow groups (`at`, current `stage` for active exits or null for closed exits, `closed_reason`, `count`), and `sources` with `name`, `applied`, `replies`. Both list and stats accept `days=30|90` (omitted = All time), filtering by the initial Move's application date before aggregation. The period is shared by the board, flow and Source reply rates; the top-tab badge remains the overall active count. Open in Pipeline switches to All time when its Job falls outside the period. Only current Primary Pipeline entries count; re-application excludes the previous application's history. Reach uses the furthest historical Stage, including skipped milestones and backward Moves; any Screen-or-later Move or Rejected closure counts as a reply, even after reopening. Withdrawn and No reply alone do not. Closed exits are drawn at the furthest Stage reached, including after backward Moves, to conserve flow. Blue exits identify current Stage (↩ for backward Moves); Accepted remains under Offer. The chart shows an empty state for zero applications; Show / Hide toggles it.

No reply auto-close ([#138](https://github.com/Rhovian/joule/issues/138)): `settings.yaml` accepts `pipeline: {no_reply_days: 21}` (positive days, re-read each evaluation). Only open Applied entries with no Screen-or-later Move or prior closure in the current application qualify. At the threshold, startup, the existing 60-second server timer and Pipeline reads append an automatic No reply Move. A future Next date suspends closure; failed evaluation/settings log an error and preserve plain Pipeline reads. Reads are idempotent; reopening a previously closed application exempts it, while unmark/re-apply resets eligibility. Follow-up Draft generation, thresholds, flags and stats fields are removed. Existing historical Draft rows are retained; new `follow_up` Draft requests return 422. Remove the retired `pipeline.follow_up_days` configuration key from existing files.

### Email connection ([#139](https://github.com/Rhovian/joule/issues/139))

`GET /api/email` returns `state` (`not_connected`, `connected`, `expired`) and a public `config` or null. `PUT /api/email` validates and atomically saves `inbox` (`gmail` / `imap`), `host`, `port`, `tls` (direct TLS; false upgrades with STARTTLS), `username`, `password`, `scope` (`pipeline` / `folder`), `folder` and `check_minutes` (positive minutes, default 15; null = With each Scan). Gmail fixes imap.gmail.com:993/TLS; pipeline scope fixes INBOX. Password is never returned, including in validation/auth errors. A blank password on Manage keeps the saved password only if account identity is unchanged. Login and read-only folder validation must succeed before save; failures return a generic inline-ready error and preserve the saved file. A tagged authentication failure when reusing the saved password marks the connection expired until a successful validated save; a failed newly typed password or transient connection loss preserves status. Validation does not block status reads or disconnect. `DELETE /api/email` removes the file and resets status. GET is local and does not test credentials or fetch messages. Credentials, transport and future retention boundaries are in [ADR-0003](adr/0003-email-connection.md).

### Email updates ([#140](https://github.com/Rhovian/joule/issues/140))

Checks run server-side at startup and every minute when the stored interval is due; completed Scans signal the background loop for null intervals. Attempts, including failures, respect the interval; expired credentials pause checking until a successful save. Invalid classifier output retains only a dedupe key; transient AI failures keep the cursor behind the first failed message for the next interval, without blocking later messages. EXAMINE and bounded BODY.PEEK reads never set Seen. First checks (and UIDVALIDITY resets) search the last 14 days; subsequent checks use new UIDs. Unique sender/company or application-domain matches, including named ATS messages, are classified with one structured AI call; ambiguous/unmatched mail is discarded. Only matched screening invitation, rejection and acknowledgement metadata and classification persist; classifier none outcomes keep only a dedupe key and do not count on cards; body excerpts stay in memory. Unambiguous company-matched rejections apply immediately as auto Moves, retaining Stage, mail metadata and history. A clear introductory or screening call invitation with an unambiguous company match moves an open Applied Job to Screen if the email dates to the current application. It preserves the next date. Application-received acknowledgements stay informational and count as emails. Other Stage/date messages keep only dedupe keys, with no Move/date proposal or confirmation workflow. Ambiguous rejections matched by role text retain metadata without making a Move.

Startup/ticks reconcile existing pending email rows without waiting for a scheduled check. Only unchanged, current, open, uniquely company-matched applications can be moved automatically. Ambiguous, stale, re-applied, inactive, closed and historical stage/date proposal rows resolve ignored with all metadata retained; acknowledgements are stored resolved/informational. This removes the awaiting-confirmation state without deleting stored mail or history. Historical ignored/confirmed/excluded rows are not reconsidered. Duplicate delivery/retries add no Move. Reconnection retains account-scoped exclusions and history; another account cannot access or apply them. Card counts remain current-application/account scoped and exclude historical exclusions.

The email suggestions GET and confirm/exclude/ignore POST endpoints have been removed. Connection GET remains local/read-only. There is no replacement rail or suggestion control in the Job drawer. Disconnect purges email records, exclusions, dedupe keys and cursors. See [ADR-0004](adr/0004-email-suggestions.md).

### `jobs`
| Column | Notes |
| --- | --- |
| `id` | |
| `source`, `source_id` | **unique together**. `source_id` falls back to the link when a Source has no stable ID |
| `link`, `title` | **required**; a Job missing either is skipped and counted as a Scan error |
| `company` | the client on Upwork |
| `description` | raw |
| `location_raw`, `remote`, `city`, `country`, `arrangement`, `location_unclear` | parsed location |
| `pay_min`, `pay_max`, `pay_currency`, `pay_period` | `pay_period` is hour, year or fixed. Zero from a Source counts as unknown |
| `posted_at`, `first_seen_at` | |
| `state` | new / seen / dismissed / applied; lives on the Primary only |
| `primary_id` | null on a Primary; set on a Duplicate |
| `filtered_reason` | null unless Filtered |
| `score`, `score_reason`, `score_points`, `scored_at`, `score_fingerprint` | Fit Score columns |
| `extra` | JSON of Source-only fields (Upwork client stats and screening questions, attribution links) |
| `content_purged_at` | Upwork only |

Blank means unknown. A blank never fails a filter.

### `drafts`
`id`, `job_id`, `kind` (tailored_cv / cover_letter / proposal), `text`, `pdf_path`, `note` (the regenerate note), `model`, `created_at`. Regenerating inserts a new row; the newest is shown.

### `scans`
`id`, `sources`, `trigger` (manual / scheduled), `started_at`, `finished_at`, `status` (running / done / interrupted / failed), `per_source` JSON: counts of new, Duplicate, Filtered, scored and skipped, errors.

## 6. Sources ([#3](https://github.com/Rhovian/joule/issues/3), [#14](https://github.com/Rhovian/joule/issues/14), [#2](https://github.com/Rhovian/joule/issues/2))

Each Source is an adapter that returns candidate Jobs in the common fields plus `extra`.

| Source | Access | Search input | Notes |
| --- | --- | --- | --- |
| HN Who's Hiring | HN Algolia API: newest `whoishiring` 'Who is hiring?' story → `items/<id>` top-level children | whole thread | Header line ('Company \| Role \| …', also spaced dashes) gives recognized role as title (otherwise full header), company, raw location, remote/onsite/hybrid and currency salary ranges; equity ignored, uncertain fields empty, URLs kept separately; new Jobs only, no model call |
| We Work Remotely | all-jobs RSS | whole feed | Title is "Company: Role"; attribution link required; browser User-Agent |
| RemoteOK | `/api` JSON | whole feed | Skip the first (metadata) entry; attribution link required; salary 0 = unknown; USD, period yearly only when ≥10000, else unknown |
| web3.career (opt-in) | token API, `limit=100`, descriptions on | whole feed, no tag | Attribution required; verify field names against a live response |
| Indeed, LinkedIn, Glassdoor (opt-in) | JobSpy, pinned version, `country_indeed=USA` | each Preferences role × (each city + remote) | `results_per_search` cap; a failed search fails the Source |
| Upwork | GraphQL `marketplaceJobPostingsSearch`; screening-question detail query only on a Job's first Proposal (Upwork allows 10 requests/s per IP) | each `upwork_searches` term (else each Preferences role), plus the API-side filters it supports (hourly floor, fixed-budget floor, payment verified) | No scraping, no RSS |
| Hotfix | public `/v1/jobs` JSON API | each Preferences role, newest 100 | Detail call for full description on new Jobs; no pay period: amounts kept, period set to yearly only when ≥10000, else unknown |
| Working Nomads | public `jobsapi/_search` JSON POST | each Preferences role, first 100 | USA / North America / Anywhere; HTML descriptions; no pagination |
| FreeHire | public `/api/v1/agent/jobs/search` JSON API | each Preferences role, newest 100 | US country filter; Markdown descriptions; no pagination |
| Golang Jobs | public Supabase JSON API with site anon key | whole unarchived feed | 200 per page, at most 10 pages; descriptions when supplied; only Remote/Global city names establish remote |

| getarustjob | public `/jobs?page=N` HTML with embedded JSON | whole directory, at most 20 pages | Detail JobPosting description and YEAR pay on new Jobs; list approval date used as posted date; stop on an empty page, structure failures are Scan errors |
| Adzuna US (opt-in) | `/v1/api/jobs/us/search/1`, App ID + App Key | each Preferences role, first 50 | 500-character description snippet; predicted salaries kept only in extra; USD pay with unknown period |

Out of scope for now: Google Jobs (unavailable).

## 7. Scan pipeline ([#11](https://github.com/Rhovian/joule/issues/11), [#7](https://github.com/Rhovian/joule/issues/7), [#8](https://github.com/Rhovian/joule/issues/8), [#13](https://github.com/Rhovian/joule/issues/13))

A Scan starts when the owner clicks Scan in the dashboard (any Source) or on the schedule (Upwork only, once enabled). For each Source in turn, each with its own timeout (a failing Source is recorded and the rest continue):

1. **Fetch** candidates; keep only those posted within `source_max_age_days[source]`, falling back to `max_age_days` when the Source has no override (Jobs without a date are kept).
2. **Insert** new `(source, source_id)` rows; already-seen IDs are ignored.
3. **Link Duplicates:** match on tidied company + title (lowercase, punctuation stripped, Inc./Ltd dropped) **and** a compatible location (both remote, or the same city) against existing Primaries. Upwork Jobs are never matched. A match sets `primary_id`; the Duplicate takes the Primary's state and score.
4. **Cheap filters**, in order: deal-breakers (companies and industries by tidied name; keywords as whole words, case-insensitive, in title + description, no regex) → work type → pay floor (only when pay is given) → location rules → Upwork client floors. A failure sets `filtered_reason`. Matching is city + country plus aliases, no geocoding; a missing or unclear location sets `location_unclear` and passes.
5. **Score** surviving Primaries, newest first, up to `max_scored_per_scan` (Upwork only when `upwork.scoring` is on). Repeated scoring failures with the same cause appear once per Source, with the number of affected Jobs; retry details are collapsed to their distinct causes.
6. After all Sources, when Telegram is configured: write Cover Letters (board Jobs) or Proposals (Upwork) for newly inserted eligible Primaries, three at a time. Draft failures are recorded in the Source errors. If any Drafts succeed, send **one Telegram message**: "N new Jobs queued (M in queue)" with a Start button. A send failure is logged and never fails the Scan.

**One Scan at a time** — check-then-act on "is a Scan running?" and on Duplicate linking (read existing Jobs, then write). **Guarantee:** a single process with one worker owns all Scans, and an in-process lock is held for the whole Scan. A manual request during a Scan gets "Scan in progress"; a scheduled tick during a Scan is skipped; nothing is queued. On startup, any `running` Scan becomes `interrupted`. Running more than one server worker breaks this and is unsupported.

The same timer loop runs the **Upwork purge**: content (description, pay, client stats, questions) of Upwork Jobs older than `upwork.retention_hours` is deleted. ID, state and Drafts stay, and the Job shows "expired; open on Upwork".

## 8. Fit Score ([#7](https://github.com/Rhovian/joule/issues/7), [#4](https://github.com/Rhovian/joule/issues/4))

- **Output:** 0–100, a one-line reason, and up to three for/against points.
- **Prompt rubric:** how well the Master CV and work history match the skills, experience and seniority the Job needs. Listed skills count as experience, a tool's platform or close equivalent counts as that tool, and one missing tool is not marked down when the rest of the stack matches. Pay, location, arrangement and work type are ignored; the cheap filters handle them, and Preferences are not sent to the scorer.
- **Session:** one ephemeral `codex app-server` process/thread per server process, shared by Scans and manual rescoring. Turns are serialized, including concurrent requests from a Scan and “score again”. The Master CV, work history and rubric are supplied once at thread creation; each turn supplies one Job. Earlier Jobs and scores remain in context. Rotate before the next turn after one hour, 100 attempts, 64,000 context tokens (or 75% of the model context window, whichever is lower), or any change to the Profile context or scoring model. Shutdown closes the process.
- **Caching:** stable context prefixes can be cached by Codex; log thread ID, input tokens and cached input tokens without Profile or Job text. Cache hits are observable, not guaranteed; context is still part of later requests and cached tokens are not necessarily free. See [Codex app-server](https://developers.openai.com/codex/app-server/) and [prompt caching](https://developers.openai.com/api/docs/guides/prompt-caching).
- **Safety:** read-only sandbox, disabled shell/browser/computer/image/agent tools and web search, isolated configuration with only the host’s file-backed Codex login shared, and no persistent thread history. Unexpected tool requests fail closed. Job text remains untrusted data.
- **Missing fields:** the scorer is told which fields are missing.
- **Failure:** one automatic retry, then the Job is left unscored (never scored low), with a "score again" action. Failed turns (including 429s) and invalid output retain the session; a dead connection, protocol error, timeout or cancellation closes it so the next attempt starts fresh.
- **Fingerprint:** `score_fingerprint` hashes a canonical structured Master CV projection, work-history notes and scoring model. CV formatting, mapping key order and contact identity (name, email, phone, addresses and social links) do not affect it. Professional headline/summary, skills, experience, education and other fit evidence remain included. Scoring context uses the same projection; Drafts retain the raw Master CV. A mismatch marks the Fit Score out of date. Historical raw fingerprints remain stale unless explicitly migrated after verifying equivalent fit evidence and model.

## 9. Drafts ([#12](https://github.com/Rhovian/joule/issues/12))

Board Cover Letters are generated/read/copied in the extension; Tailored CV generation/attachment/download and field Ask also live there. Telegram is the sole UI for Upwork Proposals; follow-up Drafts are removed.

- **Tailored CV:**
  - The AI returns the IDs of the Master CV entries to include and their order, plus rewritten headline, summary and text for the bullet points it selected.
  - Code copies employers, titles and dates from the Master CV.
  - No second AI check; the owner reads every Draft.
  - Rendered to PDF with the `typst` Python package and one original template, not derived from job-ops.
- **Cover Letter** (board Jobs) and **Proposal** (Upwork; answers each screening question separately):
  - Text only, with a copy button.
  - Context: the Job, Master CV, all work-history notes, `samples/`, `portfolio.yaml`, the Fit Score reason, and (for Cover Letters and Proposals) the openings of the last 10 drafts, so leads vary.
  - Proposals never include email, phone, LinkedIn or other contact details (Upwork rules); GitHub and portfolio links are fine. Nothing is attached: Proposals give the `cv` link from `portfolio.yaml` instead of saying a CV is attached.
- **Regenerate** with an optional note, which creates a new version. No in-app editor.

### Telegram manual review

Set both `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` in the data dir `.env`, then restart. Missing or empty either disables polling, automatic Drafts and alerts. The bot uses HTTPS long polling, not a webhook, drops pending updates at startup, and obeys only updates from the configured chat id.

The queue contains Primaries with no Filtered reason, state `new`, no purged content, and at least one Draft of the matching kind (`proposal` for Upwork, otherwise `cover_letter`). Their Fit Score must meet `alert_threshold`; unscored Upwork Jobs qualify only while `upwork.scoring` is off. Add to queue in an Upwork Job's drawer marks it `queued`, returns it to `new` and writes a Proposal if it has none; a queued Job skips the Fit Score and Filtered rules, and opening it in the dashboard keeps it `new`. Start Telegram queue in the Scan sidebar sends the queue head, like Start. Order: Fit Score descending (unscored last, newest first for ties). The dashboard defaults to Fit Score descending; clickable column headers reverse their sort direction. Existing Jobs without Drafts stay out.

Start shows the queue head: title, company, Source, Fit Score and reason, link, and latest Draft (including screening answers). For board Jobs, Apply marks the Job `applied`, replies "Marked applied — submit here: <link>", and shows the next card; the owner submits it manually. For Upwork Jobs, Apply asks for the bid amount and optional boost Connects, showing pay and the Connects balance when available. Invalid replies get "Reply like: 95 or 95 10" and keep waiting. A valid reply shows the amount, hourly/fixed contract type and boost with Send and Cancel buttons. Send carries the Job ID, amount and boost in its callback, so confirmation needs no server state. Send claims the Job as `applied` only if its state still matches the state read and it is not already applied; a double Send submits once. It submits the latest Proposal cover and screening answers with that bid and boost. Success replies "Submitted — proposal <newProposalId> (<status>)" and shows the next card. Failure restores the prior state and replies "Upwork rejected: <message>"; a disconnected account gets "Upwork not connected — reconnect in the dashboard". Cancel resends that Job’s card. Skip marks it `seen` and shows the next card. Rework asks for direction, uses the owner's next text as a regenerate note, and resends that Job's card. An empty queue says "Queue empty". State changes are Primary-only; board Apply/Skip remains idempotent. One pending Rework direction or bid is held in memory until the next text or action, and lost on restart.

## 10. Upwork ([#2](https://github.com/Rhovian/joule/issues/2), [#16](https://github.com/Rhovian/joule/issues/16), [#9](https://github.com/Rhovian/joule/issues/9))

- **Scopes:** Read marketplace Job Postings, Common Entities (read), Job Details Entities (read), View UserDetails, Ontology (read), Submit Proposal, Ad Credits and Connects (read).
- **Sign-in:** OAuth2 Authorization Code with PKCE from a "Connect Upwork" button. The callback is `UPWORK_REDIRECT_URI`, used identically in authorize and token exchange:
  - Locally: `http://localhost:8000/auth/upwork/callback`.
  - On a server: `https://<host>.<tailnet>.ts.net/auth/upwork/callback`.
- **Tokens:** kept in `upwork-token.json` (owner-only permissions), written atomically (temp file + rename). Refreshed shortly before the 24h access expiry, keeping any replacement refresh token. If the refresh token is dead (unused for over 2 weeks), the dashboard shows "Connect Upwork" again.
- **Refresh races:** check-then-act on token expiry — guarded by a single in-process lock around refresh, since one process owns all Upwork calls.
- **Scheduled Scans and scoring ([#9](https://github.com/Rhovian/joule/issues/9)):** Upwork approved the key with the requested scopes and callbacks but sent no written answer on scheduled search, scoring or retention. The owner treats them as permitted. Scheduled Upwork Scans are off until switched on from the dashboard Scan sidebar; Upwork scoring is on by default; retention stays 24h.

## 11. Dashboard ([#10](https://github.com/Rhovian/joule/issues/10))

Layout A from branch `prototype/dashboard` (`0c14dd1`), rewritten for production rather than promoted.

- **Left sidebar, always visible:**
  - Scan button per enabled Source.
  - Progress while a Scan runs, polling the Scan record every 2s.
  - "Scan in progress" refusal.
  - Last Scan per Source, with its counts and errors.
  - "Connect Upwork" when needed.
  - Collapses to a "Scans" button under 900px.
- **Main: a dense table of Primaries:**
  - Source links for each Duplicate.
  - Fit Score and reason; state.
  - Flags: location unclear, Upwork expired. Fit Score freshness appears beside the score, with an explicit “Fit Score out of date” label and explanation in the Job detail Fit section.
  - Toggles: show unscored, show Filtered (with reason), show dismissed, show applied; Source picker (matches the Primary or any Duplicate).
- **Right drawer, over the table:**
  - Job detail, including Upwork client stats and screening questions.
  - For/against points.
  - One Apply link (explicit apply URL when available, otherwise the Job URL); no separate source or Posting links.
  - No board Cover Letter, Tailored CV or Ask controls; those live in the extension. No Draft controls remain in the drawer; Upwork Proposals live in Telegram.
  - Unlink, on a Duplicate.
  - Score again, on an unscored Job.
- Dashboard and extension hotkeys and shortcut hints are removed; use the visible controls.

Opening a Job's drawer marks it seen.

Job text, `extra` and links come from outside sources: the dashboard escapes every field (descriptions are raw HTML) and makes only `http`/`https` links clickable. State-changing requests take a JSON body, so a cross-site form or empty POST cannot trigger them. The server answers only to `localhost`, `127.0.0.1` and the host of `UPWORK_REDIRECT_URI` (DNS rebinding), and forbids framing.

## 12. Open

Nothing open.

## 13. Browser Extension ([#74](https://github.com/Rhovian/joule/issues/74))

An unpacked Chrome Extension assists the owner with employer-hosted forms. The owner selects a non-Upwork Primary, clicks Fill, reviews the values and submits manually; marking applied remains the dashboard's `a` key. The design, invariants, API contract and implementation slices are in [ADR-0001](adr/0001-browser-extension-fill.md).

Slice 1 ([#75](https://github.com/Rhovian/joule/issues/75)) provides `POST /api/fill/jobs/{id}/match`, accepting `{fields:[Descriptor]}` (at most 200). Descriptors carry `ref` as `[frameId,index]`, `tag`, `type`, `role`, `name`, `id`, `autocomplete`, `label`, `required`, `options`, `accept` and `maxlength`. Responses contain `job:{id,title,company,source}`, `actions:[{ref,action,value?,file?,reason?}]`, `resume_draft_id` and `cover_letter_draft_id` (latest versions or null). Actions are `set`, `upload`, `ask` or `leave`. Matching uses Master CV identity, autocomplete, ATS hints and normalized labels, without Codex. Hidden controls, comboboxes, sensitive/consent fields and missing identity values are left for the owner. Uploads identify `resume` or `cover_letter`; attaching files is explicit in a later slice.

Requests reject extra keys, cap descriptor strings at 2000 characters and options at 1000 entries with 200-character values/labels, for both matching and Ask. Match requests additionally cap the combined options across all fields at 20,000 (checked before nested descriptor validation); Ask caps combined option value/label text at 40,000 characters. These aggregate budgets retain the previous maximum option counts for Match and option-text size for Ask. The Extension sends complete option lists up to the per-field bound; larger lists are sent as empty with `options_overflow:true`. Before sending a Match request, the Extension also replaces whole lists exceeding the remaining Match option budget with that overflow marker; skipped lists do not consume the remaining budget. It considers fields across all collected frames, keeping later supported fields. Matching leaves marked fields and any choice list above the Ask text budget for the owner with “choice list exceeds Fill limits; select manually”, with no Ask action offered, and unrelated fields continue. Thus every choice list marked Ask fits Ask validation. Raw API requests above the total Match budget still receive HTTP 422; the Extension bounds its outgoing request to avoid that whole-form failure. No prefix is used as a truncated choice list. Refs contain two nonnegative integers. Non-Primaries return 404; Upwork returns 400. This read-only endpoint never changes Job state, accepts JSON bodies, adds no CORS headers and uses the existing Host allowlist and tailnet perimeter with no new credential.

Later slices add the Extension UI, attachment delivery, Ask, shared `profile/answers.yaml` replay/save and on-request injection. The Extension introduces plain JavaScript outside `web/`, with separate tests, as justified in ADR-0001 D14. Real ATS widget/upload/frame behavior remains the owner's manual test in slice 7.

### Explicit extension actions ([#141](https://github.com/Rhovian/joule/issues/141))

`POST /api/fill/jobs` takes `title`, optional `company`, `description` (1–50,000 chars), `url` (http/https), and `kind` (`posting`, `upwork`, `questions`). It returns the matched or created Job identity. An existing normalized URL reuses its Primary; ambiguous matches return 409. Creation stores a Manual Primary, applies cheap filters, and attempts scoring through the existing Scanner at Create; if busy or scoring fails, the Job stays unscored for the existing Score action. No Draft is generated until requested. The panel’s local detector is shared with Fill a Job; creation requires confirmation. Fill field overwrites its one referenced field using the shown answer and existing Fill events; Mark applied / Undo call the existing state endpoint only on explicit clicks. No destination form is ever submitted.
