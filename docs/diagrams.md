# Diagrams

All diagrams are Mermaid, so GitHub renders them inline. They describe the design in
[architecture.md](architecture.md); keep them in sync when the code changes.

- [1. Component diagram](#1-component-diagram)
- [2. Deployment diagram (docker compose)](#2-deployment-diagram-docker-compose)
- [3. Data model (ER)](#3-data-model-er)
- [4. Class diagram — core modules](#4-class-diagram--core-modules)
- [5. Sequence — OAuth connect](#5-sequence--oauth-connect)
- [5b. Sequence — Hevy connect](#5b-sequence--hevy-connect-p912-adr-0040)
- [6. Sequence — token refresh with per-athlete lock](#6-sequence--token-refresh-with-per-athlete-lock)
- [7. Sequence — Strava call: retries, rate limit, breaker](#7-sequence--strava-call-retries-rate-limit-breaker)
- [8. Sequence — resumable backfill](#8-sequence--resumable-backfill)
- [9. Sequence — webhook ack-then-process](#9-sequence--webhook-ack-then-process)
- [10. Sequence — deauthorization](#10-sequence--deauthorization)
- [11. Sequence — dashboard request through the BFF](#11-sequence--dashboard-request-through-the-bff)
- [12. Sequence — new activity → notification](#12-sequence--new-activity--notification)
- [13. State — circuit breaker](#13-state--circuit-breaker)
- [14. State — webhook event](#14-state--webhook-event)
- [15. State — sync run](#15-state--sync-run)
- [16. Activity — rate-limit budget decision](#16-activity--rate-limit-budget-decision)
- [17. State — daily check-in conversation](#17-state--daily-check-in-conversation)
- [18. Sequence — evening check-in prompt](#18-sequence--evening-check-in-prompt)
- [19. Sequence — log a set with retry](#19-sequence--log-a-set-with-retry)
- [20. Sequence — rest timer and a backgrounded tab](#20-sequence--rest-timer-and-a-backgrounded-tab)
- [21. Deployment — production on the MacBook (Phase 7)](#21-deployment--production-on-the-macbook-phase-7)
- [22. Sequence — nightly backup and weekly restore check](#22-sequence--nightly-backup-and-weekly-restore-check-p74-adr-0024)
- [23. Activity — make deploy and make rollback](#23-activity--make-deploy-and-make-rollback-p75-adr-0026)
- [24. State — uptime and stack alerts](#24-state--uptime-and-stack-alerts-p78-adr-0027)
- [25. Deployment — public read-only demo](#25-deployment--public-read-only-demo-p79-adr-0028)
- [26. Sequence — the coach during a workout](#26-sequence--the-coach-during-a-workout-p611-adr-0030)
- [27. Sequence — /lang and the chat's language](#27-sequence--lang-and-the-chats-language-p612-adr-0031)
- [28. Activity — a chat message in savage mode](#28-activity--a-chat-message-in-savage-mode-profanity-and-the-guardrails-p613-adr-0032)
- [29. Layers — code layout and allowed imports](#29-layers--code-layout-and-allowed-imports-adr-0033)
- [30. Sequence — sign-up with an invite, then login through the BFF](#30-sequence--sign-up-with-an-invite-then-login-through-the-bff-p81-p87-adr-0034)
- [31. Sequence — linking a Telegram chat with /link](#31-sequence--linking-a-telegram-chat-with-link-p84-adr-0036)
- [32. Sequence — progress summary with the versioned cache](#32-sequence--progress-summary-with-the-versioned-cache-p810-adr-0038)
- [33. Sequence — Monday progress digest](#33-sequence--monday-progress-digest-p811-adr-0038)
- [34. Layers — web app and allowed imports](#34-layers--web-app-and-allowed-imports-p812-adr-0039)
- [35. Sequence — first render in the user's language](#35-sequence--first-render-in-the-users-language-p812-adr-0039)
- [36. Sequence — Hevy first import and incremental sync](#36-sequence--hevy-first-import-and-incremental-sync-p914)
- [37. Sequence — Hevy webhook, summary and the Strava twin](#37-sequence--hevy-webhook-summary-and-the-strava-twin-p915)
- [38. Sequence — Hevy body measurements](#38-sequence--hevy-body-measurements-p916)
- [39. Sequence — Hevy routine push](#39-sequence--hevy-routine-push-p917)
- [40. State — Hevy connection](#40-state--hevy-connection-p912-adr-0040)
- [41. Sequence — weekly reviews, a draft, and approval of a proposal](#41-sequence--weekly-reviews-a-draft-and-approval-of-a-proposal-p95-to-p97-adr-0045-to-adr-0047)
- [42. State — proposal](#42-state--proposal-p95-to-p97-adr-0045-to-adr-0047)
- [43. Sequence — a proposal in the chat](#43-sequence--a-proposal-in-the-chat-p99-adr-0048)
- [44. Sequence — from the scale to the table, Apple Health](#44-sequence--from-the-scale-to-the-table-apple-health-p92-adr-0049)
- [45. Sequence — an Apple Health export from the computer to the tables](#45-sequence--an-apple-health-export-from-the-computer-to-the-tables-p93-adr-0050)

---

## 1. Component diagram

```mermaid
flowchart LR
    strava[("Strava API")]
    hevyapi[("Hevy API")]
    client_user(["API client<br/>(curl, notebooks)"])
    browser(["Browser"])
    tg_user(["Telegram chat"])
    telegram[("Telegram Bot API")]
    anthropic[("Anthropic API<br/>(optional)")]

    subgraph trainsync
        direction LR
        subgraph web["Web process (Next.js, web/)"]
            gate["proxy.ts<br/>session-cookie gate → /login"]
            authh["route handlers<br/>/api/auth/* · /api/account · /api/strava/connect<br/>login, register, reset, delete, export"]
            pages["app/ routes (server components)<br/>Today · Workout · Food · Progress · Me<br/>activities · sync · onboarding · admin"]
            features["features/&lt;domain&gt;<br/>components · loaders · client calls<br/>components/ui primitives · tokens"]
            intl["i18n/request.ts (next-intl)<br/>lang · tz cookies → locale, zone,<br/>messages/{en,tr}/&lt;namespace&gt;.json"]
            prefs["lib/preferences.ts<br/>sets lang · tz cookies from<br/>/v1/me/settings · /v1/me"]
            bff["BFF route /api/ts/v1/*<br/>method + path allowlist, CSRF on writes"]
            upstream["lib/upstream.ts<br/>unseals the cookie, adds Bearer token"]
            sw["sw.js service worker<br/>shell + /offline only"]
        end

        subgraph bot["Bot process (python -m trainsync.entrypoints.bot)"]
            poller["Poller<br/>getUpdates long polling"]
            dispatch["Dispatcher<br/>linked chats · /link /unlink<br/>unknown chat → hint"]
            links["ChatLinks<br/>chat → user cache (BOT_CHAT_CACHE_S)"]
            cmds["Commands and features<br/>/week /last /stats /progress /status<br/>a proposal's buttons (P9.9)"]
            assistant["Assistant<br/>Claude tool use (optional)"]
            readapi["ReadApi<br/>httpx → /v1/*<br/>service key + X-Acting-User"]
        end

        subgraph api["API process (FastAPI)"]
            auth["strava router<br/>/auth/strava/* · /v1/me/strava"]
            accounts["accounts<br/>/v1/auth/* · /v1/me · /v1/admin/*<br/>/v1/me/telegram · /v1/telegram/chats"]
            principal["CurrentUser<br/>Bearer · API key · service key + X-Acting-User"]
            hooks["webhooks routers<br/>/webhooks/strava · /webhooks/hevy (P9.15)"]
            read["read API<br/>/v1/* · /v1/stats progress (ADR 0038)<br/>/v1/nutrition/tdee: expenditure estimate (P9.6)"]
            hevyr["hevy router<br/>/v1/me/hevy (PATCH: routine push switch, P9.17) · /v1/me/hevy/exercises<br/>/v1/me/hevy/webhook-secret (P9.15)"]
            props["proposals routers (P9.5 to P9.7)<br/>/v1/proposals: list, get, decide, draft, explain"]
            ops["health + /metrics"]
        end

        subgraph worker["Worker process (arq)"]
            backfill["backfill job"]
            incr["incremental_sync"]
            proc["process_webhook_event"]
            sched["schedule_incremental<br/>(cron :00, :30)"]
            retry["retry_webhooks<br/>(cron 5 min)"]
            notify["notify_new_activity · notify_hevy_workout (P9.15)"]
            purge["purge_user"]
            digest["digest_tick · proposal_tick (P9.9)<br/>(cron 5 min)"]
            notifier["Notifier<br/>TelegramNotifier · NullNotifier"]
            hjobs["hevy_backfill · hevy_sync · hevy_reproject<br/>hevy_sync_templates · hevy_disconnect · hevy_match_activities (P9.15)<br/>hevy_sync_body (P9.16) · hevy_push_routines (P9.17)<br/>schedule_hevy_sync (cron every minute) · schedule_hevy_templates (cron :41)<br/>schedule_hevy_body (cron :23) · schedule_hevy_routines (cron :53)"]
            haccess["HevyAccess<br/>the user's key, active only"]
            review["schedule_program_reviews (cron :37)<br/>one user's Sunday: review_program (P9.5)<br/>review_nutrition (P9.6)"]
        end

        subgraph sc["strava package"]
            sclient["StravaClient"]
            tokens["TokenManager"]
            budget["RateBudget"]
            breaker["CircuitBreaker"]
        end

        subgraph hc["hevy package (P9.11)"]
            hclient["HevyClient<br/>API key per call"]
            hbudget["HevyBudget<br/>5-minute window"]
            hbreaker["CircuitBreaker (hevy)"]
        end

        pg[("PostgreSQL")]
        redis[("Redis<br/>queue · locks · budget · breaker state · stats cache")]
    end

    strava -- "webhook POST" --> hooks
    hevyapi -- "webhook POST, Bearer secret (P9.15)" --> hooks
    client_user -- "Bearer or X-API-Key" --> principal
    principal --> read
    principal --> accounts
    accounts -- "users, sessions, invites, settings, chats" --> pg
    accounts -- "login limits, link codes" --> redis
    hooks -- "insert (dedup)" --> pg
    hooks -- "enqueue" --> redis
    redis -- "jobs" --> worker
    worker --> sclient
    auth --> sclient
    sclient --> tokens
    sclient --> budget
    sclient --> breaker
    tokens -- "lock" --> redis
    budget -- "usage" --> redis
    breaker -- "state" --> redis
    sclient -- "HTTPS (httpx)" --> strava
    hclient --> hbudget
    hclient --> hbreaker
    hbudget -- "usage, closed window" --> redis
    hbreaker -- "state (hevy:breaker:)" --> redis
    hclient -- "HTTPS (httpx), api-key" --> hevyapi
    principal --> hevyr
    hevyr -- "check the key at connect" --> hclient
    hevyr -- "connections, keys, links" --> pg
    hevyr -- "enqueue first import, template sync, body read, re-projection, routine push" --> redis
    hjobs --> haccess
    haccess -- "exercise templates, workout events, body measurements (P9.16) · routines, folders, templates written (P9.17)" --> hclient
    hjobs -- "links, exercises, Hevy workouts, Hevy body measurements, routine mapping" --> pg
    worker -- "upsert" --> pg
    read -- "SELECT" --> pg
    read -- "status: budget, breakers<br/>stats cache (data version key)<br/>training routes: enqueue hevy_push_routines by name (P9.17)" ---> redis

    browser -- "session cookie" --> gate
    gate --> pages
    gate --> bff
    browser -- "email + password" --> authh
    authh -- "POST /v1/auth/login · register · reset" --> accounts
    pages --> features
    pages --> intl
    features --> upstream
    features -- "client calls" --> bff
    bff --> upstream
    authh --> prefs
    bff --> prefs
    prefs --> upstream
    browser -. "offline navigation" .-> sw
    upstream -- "Authorization: Bearer" --> principal

    tg_user -. "messages" .-> telegram
    poller -- "getUpdates" --> telegram
    poller --> dispatch
    dispatch --> links
    links --> readapi
    dispatch --> cmds
    dispatch -- "plain text" --> assistant
    assistant -- "plan tool calls" --> anthropic
    assistant -- "rate limit per chat, daily limit per user" --> redis
    props -. "drafts, explanations (P9.7)" .-> anthropic
    cmds --> readapi
    assistant --> readapi
    readapi -- "X-API-Key (service) + X-Acting-User" --> principal
    dispatch -- "sendMessage" --> telegram

    proc -- "enqueue notify_new_activity (activity create only), notify_hevy_workout, hevy_match_activities (P9.15)" --> redis
    proc -- "Hevy event: fetch the workout (P9.15)" --> haccess
    notify -- "claim (user_id, kind, object_id)" --> pg
    purge -- "delete the user's rows" --> pg
    notify --> notifier
    notifier -- "sendMessage" --> telegram
    digest -- "claim, summary SQL, trend, goals, proposals" --> pg
    principal --> props
    props -- "proposals, an approval's program version (P9.5) or targets (P9.6)" --> pg
    review -- "reads training, check-ins, goals, food log, weights · writes proposals, a program's minor changes" --> pg
    props -- "enqueue hevy_push_routines by name (P9.5)" ---> redis
    review -- "enqueue hevy_push_routines by name (P9.5)" --> redis
    digest -- "sendMessage" --> telegram
```

The web app and the bot are clients of the read API: neither touches PostgreSQL (ADRs 0011, 0012).
In the web, routes compose features; the language and time zone of every render come from the
`lang` / `tz` cookies the BFF sets from the user's settings (ADR 0039, diagrams 34 and 35).
The web holds no API key: each browser's API session token travels sealed in its httpOnly cookie
(ADR 0034). The bot acts as the user its chat is linked to, with a service key the public gateway
cannot impersonate because it strips `X-Acting-User` (ADR 0036). New-activity notifications run in the worker with its own
Telegram client, so they do not depend on the bot process. Anthropic's API is asked by the bot for
a question and, while `PROPOSALS_LLM_ENABLED` is on, by the API process for a draft or an explanation
of a proposal that the user asks for (P9.7, ADR 0047, diagram 41).

Apple Health (P9.2, ADR 0049) has a picture of its own, since it comes in by a way of its own: a health
token that opens one route, beside the three ways of `CurrentUser`. No job and no other service takes part in
what the Shortcut sends.

```mermaid
flowchart TB
    iphone(["iPhone<br/>the user's iOS Shortcut"])
    caller(["The user, signed in<br/>(the web's /me/health, or curl)"])

    subgraph api["API process (FastAPI)"]
        ingest["modules/apple_health<br/>POST /v1/health/ingest<br/>reads the lines"]
        principal["CurrentUser"]
        token["modules/apple_health<br/>/v1/me/apple-health<br/>and its /token"]
        totals["modules/body<br/>/v1/body/daily-totals<br/>/v1/body/measurements<br/>/v1/body/trend"]
    end

    redis[("Redis")]
    pg[("PostgreSQL")]

    iphone -- "lines of text,<br/>Bearer health token" --> ingest
    caller -- "Bearer session token<br/>or X-API-Key" --> principal
    principal --> token
    principal --> totals
    ingest -- "60 requests an hour" --> redis
    ingest -- "token by its SHA-256,<br/>samples, totals of a day,<br/>the two times" --> pg
    token -- "SHA-256 of the token" --> pg
    totals -- "SELECT" --> pg
```

The import of the Health app's export file (P9.3, ADR 0050) comes by a third way: a signed-in user opens an
import, and its file arrives in pieces under a token of that import alone, which opens the two routes of its
upload and no other. The file lies in a volume that the API and the worker share until the import ends
(diagram 45). Those two routes are the only ones of the API that answer CORS, for the web's origin alone
(ADR 0011's update).

```mermaid
flowchart TB
    user(["The user<br/>(the web's page or curl)"])

    subgraph api["API process (FastAPI)"]
        principal["CurrentUser"]
        imports["modules/apple_health<br/>/v1/me/apple-health/imports<br/>open · list · cancel · new token"]
        upload["modules/apple_health<br/>/v1/health/imports/{id}<br/>and its /pieces/{offset}"]
    end

    files[("volume health-imports<br/>a directory per import,<br/>in no backup")]

    subgraph worker["Worker process (arq)"]
        read["health_import_read<br/>reads the file in a thread"]
        sweep["health_import_sweep<br/>(cron every 10 min)"]
    end

    pg[("PostgreSQL")]

    user -- "Bearer session token<br/>or X-API-Key" --> principal
    principal --> imports
    user -- "pieces of up to 8 MiB,<br/>Bearer import token" --> upload
    upload -- "a piece at its offset" --> files
    upload -. "the last piece queues<br/>the read (Redis)" .-> read
    files -- "the file" --> read
    sweep -- "removes what is left" --> files
    imports -- "health_imports" --> pg
    upload -- "the count" --> pg
    read -- "samples, totals of a day,<br/>behind the user's row" --> pg
    sweep -- "ends, queues again,<br/>deletes old rows" --> pg
```

## 2. Deployment diagram (docker compose)

The stack in three pictures: the processes with their stores, the two imitations of a provider, and what is
called outside the machine.

```mermaid
flowchart TB
    browser(["Browser / curl<br/>on host"])

    subgraph host["Docker host"]
        subgraph net["compose network"]
            web["web<br/>Next.js standalone :3000"]
            bot["bot<br/>python -m trainsync.entrypoints.bot<br/>metrics :9101"]
            api["api<br/>uvicorn :8000"]
            worker["worker<br/>arq · metrics :9100"]
            migrate["migrate<br/>alembic upgrade head<br/>(one-shot)"]
            pg[("postgres:16<br/>volume pgdata")]
            files[("volume health-imports<br/>in no backup (P9.3)")]
            rd[("redis:7<br/>volume redisdata")]
        end
    end

    browser -- ":3000 (dashboard)" --> web
    browser -- ":8000" --> api
    browser -- ":9100 (metrics)" --> worker
    browser -- ":9101 (metrics)" --> bot
    web -- "http://api:8000 + Bearer session token" --> api
    bot -- "http://api:8000 + service key + X-Acting-User" --> api
    migrate --> pg
    api --> pg
    api --> files
    worker --> files
    api --> rd
    worker --> pg
    worker --> rd
    bot -- "assistant rate limit,<br/>explanations asked for (P9.9)" --> rd
```

The imitations of Strava and Hevy, for development and tests:

```mermaid
flowchart TB
    browser(["Browser / curl<br/>on host"])

    subgraph net["compose network"]
        api["api"]
        worker["worker"]
        fake["fake-strava<br/>uvicorn :8001"]
        fakehevy["fake-hevy<br/>uvicorn :8002"]
    end

    browser -- ":8001 (OAuth authorize)" --> fake
    browser -. ":8002 (fake Hevy API, /_control)" .-> fakehevy
    api -- "token exchange" --> fake
    worker -- "API calls" --> fake
    fake -. "webhook events" .-> api
    api -. "key check at connect (only with HEVY_ENABLED)" .-> fakehevy
    worker -. "Hevy calls (only with HEVY_ENABLED)" .-> fakehevy
    fakehevy -. "webhook (sent through /_control)" .-> api
```

Outside the machine:

```mermaid
flowchart TB
    subgraph net["compose network"]
        worker["worker"]
        bot["bot"]
        api["api"]
    end

    telegram[("api.telegram.org<br/>(only with TELEGRAM_BOT_TOKEN)")]
    anthropic[("Anthropic API<br/>(only with ANTHROPIC_API_KEY)")]

    bot -- "getUpdates / sendMessage" --> telegram
    worker -- "notifications" --> telegram
    bot -. "questions" .-> anthropic
    api -. "drafts, explanations (P9.7)" .-> anthropic
```

Without `TELEGRAM_BOT_TOKEN` the bot does not poll (it only serves its metrics and stays healthy)
and the worker uses the `NullNotifier`, so the stack and `make compose-smoke` behave the same with
or without a token. Hevy is off unless `HEVY_ENABLED` is set (in `.env` or the shell); then the
api and the worker call `fake-hevy` (`HEVY_API_BASE_URL`), with the seeded keys
`fake-hevy-key-1` and `fake-hevy-key-2`. There is no fake of Anthropic's API in the stack: the key
alone turns the bot's questions on, and the key with `PROPOSALS_LLM_ENABLED` the drafts and the
explanations (P9.7). The worker gets that switch without the key: it only shows the button that asks
the bot for an explanation (P9.9), and the bot asks the api.

## 3. Data model (ER)

Since Phase 8 (ADR 0035) every user-owned table has `user_id` → `users` (`ON DELETE CASCADE`);
the diagrams draw that edge once per table. Shared rows (built-in exercises, the food catalogue)
have `user_id` NULL.

### Accounts (Phase 8, ADR 0034, ADR 0036)

```mermaid
erDiagram
    users ||--o{ sessions : "signs in with"
    users |o--o{ invites : "creates (created_by)"
    users |o--o| invites : "redeems (used_by)"
    users ||--o{ password_resets : "gets"
    users ||--o| user_settings : "has"
    users ||--o| telegram_chats : "links"
    users ||--o| athletes : "connects"
    users ||--|| user_data_versions : "versions (trigger)"
    users ||--o| health_ingest_tokens : "sends samples with (P9.2)"
    users ||--o{ health_imports : "imports an export (P9.3)"

    users {
        bigint id PK
        varchar email UK "lower-cased"
        text password_hash "argon2id"
        varchar display_name
        varchar role "owner | user, exactly one owner"
        varchar timezone "IANA"
        timestamptz created_at
        timestamptz deleted_at "nullable, purge pending"
    }
    sessions {
        bigint id PK
        bigint user_id FK
        bytea token_hash UK "SHA-256 of the token"
        varchar user_agent "nullable"
        timestamptz created_at
        timestamptz last_seen_at
        timestamptz expires_at "slides, capped"
        timestamptz revoked_at "nullable"
    }
    invites {
        bigint id PK
        bytea code_hash UK
        varchar note "nullable"
        bigint created_by FK "nullable"
        timestamptz created_at
        timestamptz expires_at
        timestamptz used_at "nullable"
        bigint used_by FK "nullable"
        timestamptz revoked_at "nullable"
    }
    password_resets {
        bigint id PK
        bigint user_id FK
        bytea token_hash UK
        timestamptz created_at
        timestamptz expires_at
        timestamptz used_at "nullable"
    }
    user_settings {
        bigint user_id PK, FK
        varchar tone "neutral | hardcore, null = BOT_TONE"
        varchar intensity "normal | savage, nullable"
        varchar profanity "roast | max, nullable"
        varchar lang "en | tr, nullable"
        boolean checkin_enabled "nullable"
        time checkin_time "nullable"
        int checkin_reminder_minutes "nullable"
        varchar quiet_hours "HH:MM-HH:MM, nullable"
        time workout_reminder_time "nullable"
        numeric sugar_limit_g "nullable"
        varchar country "ISO 3166, emergency number"
        boolean stats_digest_enabled "nullable, null = STATS_DIGEST_ENABLED"
        boolean auto_apply_minor "nullable, null = AUTO_APPLY_MINOR (P9.5)"
        timestamptz updated_at
    }
    user_data_versions {
        bigint user_id PK, FK
        bigint version "bumped by row triggers"
    }
    telegram_chats {
        bigint chat_id PK "Telegram chat"
        bigint user_id FK, UK "one chat per user"
        timestamptz linked_at
    }
    health_ingest_tokens {
        bigint user_id PK, FK "one token per user"
        bytea token_hash UK "SHA-256 of the token, 32 bytes"
        timestamptz created_at
        timestamptz last_request_at "nullable, null again with a new token"
        timestamptz last_data_at "nullable, null again with a new token"
    }
    health_imports {
        bigint id PK
        bigint user_id FK "one import that has not ended per user"
        varchar state "uploading | queued | reading | done | failed | cancelled | expired"
        bytea token_hash UK "SHA-256, only while it has not ended"
        bigint size_bytes
        bigint received_bytes
        bigint read_bytes
        smallint attempts "claims of the read, 0 to 4"
        jsonb counts "per kind and code, no name, value or date"
        varchar error "nullable, the code of a failed import"
        timestamptz created_at
        timestamptz expires_at "end of the upload, 24 h after the open"
        timestamptz uploaded_at "nullable"
        timestamptz started_at "nullable"
        timestamptz heartbeat_at "nullable"
        timestamptz finished_at "nullable"
    }
    athletes {
        bigint id PK
        bigint user_id FK, UK
    }
```

`user_settings` replaced `chat_settings` (migration 0017); a NULL column means the environment
default. The `/link` code lives in Redis, not in a table. `health_ingest_tokens` (P9.2, ADR 0049,
migration 0031) holds the one token that opens `POST /v1/health/ingest` and no other route (diagram 44).
`health_imports` (P9.3, ADR 0050, migration 0032) holds one row per import of an Apple Health export, its state
and its counts; the file itself is in the volume `health-imports`, never in a table, and the row goes 30 days
after the import ended (diagram 45).
`user_data_versions` (migration 0018,
ADR 0038) gets its row from a trigger on `users`; `bump_user_data_version` increments it on every
insert, update and delete in the tables of `stats/models.py` `VERSIONED_TABLES` (activities,
workouts, sets, exercises, programs and their days and exercises, food logs, nutrition profile,
body measurements, goals, check-ins). The statistics cache key carries it.

### Strava, sync and nutrition

```mermaid
erDiagram
    users ||--o| athletes : "connects"
    athletes ||--o| oauth_tokens : "has"
    athletes ||--o{ activities : "owns"
    athletes ||--o{ sync_runs : "has"
    users ||--o{ notifications : "receives"
    users |o--o{ foods : "own foods (null = shared)"
    users ||--o{ food_favorites : "marks"
    foods ||--o{ food_favorites : "favourited as"
    users ||--o{ food_logs : "logs"
    users ||--o| nutrition_profile : "has"

    users {
        bigint id PK
    }
    athletes {
        bigint id PK
        bigint user_id FK, UK "one athlete per user (ADR 0037)"
        bigint strava_athlete_id UK "one user per athlete"
        boolean active
        timestamptz created_at
    }
    oauth_tokens {
        bigint athlete_id PK, FK
        bigint user_id FK
        bytea access_token_enc
        bytea refresh_token_enc
        timestamptz expires_at
        text scope
    }
    activities {
        bigint id PK
        bigint user_id FK
        bigint strava_activity_id UK
        bigint athlete_id FK
        text name
        text sport_type
        timestamptz start_date
        float distance_m
        int moving_time_s
        int elapsed_time_s
        float elevation_gain_m
        float average_heartrate "nullable"
        jsonb raw
        timestamptz deleted_at "nullable, soft delete"
        timestamptz synced_at
    }
    sync_runs {
        bigint id PK
        bigint user_id FK
        bigint athlete_id FK
        text kind "backfill | incremental"
        text status "running | paused | succeeded | failed"
        jsonb cursor
        int pages
        int upserted
        text error
        timestamptz started_at
        timestamptz updated_at "heartbeat"
        timestamptz finished_at
    }
    webhook_events {
        bigint id PK "no user column: Strava via the athlete, Hevy via payload user_id"
        text dedup_key UK
        jsonb payload
        varchar source "strava | hevy, default strava (P9.15)"
        text status "pending | processing | processed | failed"
        int attempts
        timestamptz received_at
        timestamptz last_attempt_at
        timestamptz processed_at
    }
    notifications {
        bigint id PK
        bigint user_id FK
        text kind "new_activity | checkin_* | coach_* | stats_digest_* | hevy_workout | proposal (P9.9)"
        bigint object_id "UK with user_id, kind"
        timestamptz sent_at
    }

    foods ||--o{ food_logs : "logged as"
    foods {
        bigint id PK
        bigint user_id FK "nullable = shared catalogue"
        text name
        text brand "nullable"
        varchar barcode UK "nullable, unique among shared and per user"
        numeric kcal_100g
        numeric protein_100g "nullable = unknown"
        numeric carbs_100g "nullable = unknown"
        numeric fat_100g "nullable = unknown"
        numeric sugars_100g "nullable = unknown (ADR 0032)"
        smallint nova_group "1-4, nullable"
        varchar food_group "free-sugar group, nullable (ADR 0032)"
        text source "manual | openfoodfacts"
        timestamptz created_at
    }
    food_favorites {
        bigint user_id PK, FK
        bigint food_id PK, FK
        timestamptz created_at
    }
    food_logs {
        bigint id PK
        bigint user_id FK
        uuid client_id UK "idempotent PUT, unique per user"
        date date
        text meal "breakfast | lunch | dinner | snack"
        bigint food_id FK
        numeric grams
        numeric kcal_100g "snapshot at log time"
        numeric protein_100g "snapshot, nullable"
        numeric carbs_100g "snapshot, nullable"
        numeric fat_100g "snapshot, nullable"
        numeric sugars_100g "snapshot, nullable"
        smallint nova_group "snapshot, nullable"
        varchar food_group "snapshot, nullable"
        timestamptz created_at
    }
    nutrition_profile {
        bigint user_id PK, FK "one per user"
        text sex
        int birth_year
        numeric height_cm
        text activity_baseline "sedentary | light | moderate"
        int kcal_target "nullable, typed or approved (P9.6)"
        int protein_target_g "nullable, typed or approved (P9.6)"
        timestamptz updated_at
    }
```

Nutrition (P6.4, ADR 0019) has no `athlete_id`; it belongs to the user. Body weight for the BMR
estimate is the latest daily weight of `body_measurements` (P9.1), exercise energy comes from
`activities.raw`. The expenditure estimate of `GET /v1/nutrition/tdee` (P9.6, ADR 0046) is computed
from `food_logs` and the daily weights at every call: no table holds it.

`notifications.object_id` has no foreign key: a row is the idempotency claim for one message
(ADR 0012), kept even if the activity is deleted later; only `user_id` is a foreign key. Of a
`proposal` (P9.9, ADR 0048, migration 0030) it is the proposal's id, and the row stays too when the
program is deleted with its proposals.

### Training (Phase 6, per user since Phase 8)

No `athlete_id`; every table has `user_id` (built-in exercises: NULL). `workouts.strava_activity_id`
is a link, not a foreign key. `program_versions` (P9.4, ADR 0043, migration 0026) holds one row
per change of a program's content; `programs.current_version` is the latest one's number, and a
workout keeps the version that was current when it started. `proposals` (P9.5, ADR 0045, migration
0028) holds what the weekly review proposes to change in a program, at most one pending per
program. Since P9.6 (ADR 0046, migration 0029) it also holds proposed calorie and protein targets
(`kind` `nutrition`): no program and no version, at most one pending per user and never `applied`;
an approval writes them into `nutrition_profile` (section "Strava, sync and nutrition"). Since P9.7
(ADR 0047, no migration) a draft that the user asked a language model for is a row of it too, with
`source` `llm`: of a program alone, and under the same limit of one pending per program.

```mermaid
erDiagram
    users |o--o{ exercises : "custom (null = built-in)"
    users ||--o{ programs : "owns"
    users ||--o{ workouts : "logs"
    users ||--o{ daily_checkins : "reports"
    users ||--o{ proposals : "decides"
    programs ||--o{ program_days : "has"
    programs ||--o{ program_versions : "versioned as"
    programs |o--o{ proposals : "reviewed in"
    program_days ||--o{ program_exercises : "plans"
    exercises ||--o{ program_exercises : "used in"
    program_days |o--o{ workouts : "followed by"
    program_versions |o--o{ workouts : "performed under"
    workouts ||--o{ workout_sets : "logs"
    exercises ||--o{ workout_sets : "of"
    workouts |o--o{ daily_checkins : "reported by"

    users {
        bigint id PK
    }
    exercises {
        int id PK
        bigint user_id FK "nullable = built-in"
        text slug UK "unique among built-ins, and per user"
        text name
        text primary_muscle
        text_array secondary_muscles
        text equipment
        text movement_pattern "nullable"
        boolean is_custom
        timestamptz created_at
    }
    programs {
        bigint id PK
        bigint user_id FK
        text name
        text goal "strength | hypertrophy | general"
        int days_per_week
        int weeks
        boolean active "at most one true per user"
        timestamptz created_at
        int current_version "the latest version's number"
    }
    program_versions {
        bigint id PK
        bigint user_id FK
        bigint program_id FK "cascade"
        int version "UK with program_id, from 1"
        jsonb snapshot "the whole content, format 1, no ids"
        varchar change_source "user | engine | llm"
        text reason "nullable, an engine or llm version: its reasons' ids"
        int restored_version "nullable, the version a revert restored"
        timestamptz created_at
    }
    proposals {
        bigint id PK
        bigint user_id FK
        varchar kind "program | nutrition"
        bigint program_id FK "cascade, null for another kind"
        int base_version "nullable, the version the changes were computed against"
        varchar source "rules | llm, a draft the user asked for"
        varchar status "pending | approved | rejected | expired | applied"
        jsonb payload "typed changes, each with its reason's index"
        jsonb reasons "rule ids with their numbers"
        date review_date "the user's local Sunday, of a draft the day asked for"
        int applied_version "nullable, the program version it wrote"
        int_array applied_changes "nullable, the indexes of the changes that went in"
        text note "nullable, the user's, on a rejection"
        timestamptz created_at
        timestamptz decided_at "null while pending"
    }
    program_days {
        bigint id PK
        bigint user_id FK
        bigint program_id FK
        int day_index "UK with program_id"
        text name
        int weekday "0-6, nullable (coach schedule)"
        time start_time "nullable"
    }
    program_exercises {
        bigint id PK
        bigint user_id FK
        bigint program_day_id FK
        int exercise_id FK
        int position
        int sets
        int rep_min
        int rep_max
        int rest_seconds
        numeric start_weight_kg "nullable"
        text progression "double | none"
    }
    workouts {
        bigint id PK
        bigint user_id FK
        uuid client_id UK "client-generated start, unique per user"
        bigint program_day_id FK "nullable"
        bigint program_version_id FK "nullable, set null, the version at the start"
        timestamptz started_at
        timestamptz ended_at "nullable"
        text notes
        bigint strava_activity_id "nullable, no FK, the Strava twin of a Hevy workout (P9.15)"
        varchar source "app | hevy, default app"
    }
    workout_sets {
        bigint id PK
        bigint user_id FK
        uuid client_id UK "client-generated, unique per user"
        bigint workout_id FK
        int exercise_id FK
        int set_index
        int reps
        numeric weight_kg
        numeric rpe "nullable"
        boolean is_warmup
        timestamptz completed_at
        int rest_seconds "nullable, actual rest"
    }
    daily_checkins {
        bigint id PK
        bigint user_id FK
        date date UK "local day of the user, unique per user"
        text status "done | partial | skipped | rest | sick_or_injured"
        bigint workout_id FK "nullable, set null"
        text reason_note "nullable"
        numeric sleep_hours "nullable"
        int energy_1_5 "nullable"
        numeric body_weight_kg "nullable, also the day's weight in body_measurements"
        timestamptz created_at
        timestamptz updated_at
    }
```

### Body and goals (Phase 9, P9.1, ADR 0042)

`body_measurements` replaced `body_metrics` (migration 0024). A sample is keyed by its kind, time,
value and source name, a day entry (the web's and the bot's weight of a date, the check-in's) by
its kind and local date, and Hevy's value of a date (P9.16, source `hevy`, migration 0025) by its
kind and date with a key of its own; every key is unique per user. `hevy` ranks last in a day's
value. A goal's start value and progress are computed, never stored. A sample of Apple Health (P9.2,
source `apple_health`) has the sample key too, and so has one of its export file (P9.3, source
`apple_health_export`). Steps and active energy are no samples but one total per day and source
(`daily_totals`, migration 0031, ADR 0049), worked out by the phone, or by the import from the export file
as the source with the largest sum of the local day (ADR 0050): of two totals of a day the higher one stays,
so one that was too high does too.

```mermaid
erDiagram
    users ||--o{ daily_totals : "walks and burns (P9.2)"
    users ||--o{ body_measurements : "measures"
    users ||--o{ goals : "sets"
    exercises |o--o{ goals : "e1rm of"

    users {
        bigint id PK
    }
    exercises {
        int id PK
    }
    body_measurements {
        bigint id PK
        bigint user_id FK "UK with dedup_key"
        timestamptz measured_at "to the second"
        varchar kind "weight | body_fat_pct | lean_mass_kg | height_cm | bmi | resting_hr"
        numeric value
        varchar unit "one per kind"
        varchar source "manual | apple_health | apple_health_export | checkin | hevy"
        varchar source_name "nullable"
        varchar dedup_key "sample key, day key or Hevy key"
        timestamptz created_at
    }
    goals {
        bigint id PK
        bigint user_id FK
        varchar kind "weight | body_fat_pct | e1rm | weekly_volume | running_km"
        numeric target
        date target_date "nullable"
        int exercise_id FK "e1rm only"
        boolean active "one active per kind, per exercise for e1rm"
        timestamptz created_at
        timestamptz updated_at
    }
    daily_totals {
        bigint user_id PK, FK
        varchar kind PK "steps | active_kcal"
        date date PK "the phone's day, or the local day of the export's records"
        varchar source PK "apple_health | apple_health_export"
        numeric value "the highest that came"
        timestamptz updated_at "when the value last changed"
    }
```

### Hevy (Phase 9, ADR 0040)

```mermaid
erDiagram
    users ||--o| hevy_connections : "connects (P9.12)"
    hevy_connections ||--o| hevy_api_keys : "holds the key"
    hevy_connections ||--o{ hevy_exercise_links : "links templates (P9.13)"
    exercises |o--o{ hevy_exercise_links : "stands for"
    hevy_connections ||--o{ hevy_workouts : "imports (P9.14)"
    workouts ||--o| hevy_workouts : "projected from"
    hevy_connections ||--o{ hevy_routines : "keeps routines (P9.17)"
    program_days ||--o| hevy_routines : "pushed as"

    users {
        bigint id PK
    }
    exercises {
        int id PK
    }
    workouts {
        bigint id PK
    }
    program_days {
        bigint id PK
    }
    hevy_connections {
        bigint user_id PK, FK
        text hevy_user_id UK "one user per Hevy account"
        text username "nullable"
        varchar status "active | invalid | disconnecting"
        boolean push_routines "default false, the routine push's switch (P9.17)"
        int routines_created "default 0, routines this connection made (P9.17)"
        jsonb routine_writes "default empty, the push's writes of the last 5 minutes by kind (P9.17)"
        timestamptz connected_at
        timestamptz backfill_started_at "nullable"
        jsonb backfill_cursor "nullable"
        timestamptz backfill_finished_at "nullable"
        timestamptz events_since "nullable"
        timestamptz last_synced_at "nullable"
        timestamptz last_webhook_at "nullable, received_at of the latest Hevy delivery (P9.15)"
        timestamptz body_synced_at "nullable, the last body read that wrote (P9.16)"
        text last_error "nullable, a fixed code"
    }
    hevy_api_keys {
        bigint user_id PK, FK "to hevy_connections, cascade"
        bytea api_key_enc "Fernet"
        bytea webhook_secret_hash UK "nullable, P9.15"
    }
    hevy_exercise_links {
        bigint user_id PK, FK "to hevy_connections, cascade"
        text hevy_template_id PK "8 characters or a UUID"
        int exercise_id FK "nullable, checked at commit"
        text hevy_title
        text hevy_type "as Hevy sends it"
        text hevy_primary_muscle "nullable"
        text_array hevy_secondary_muscles
        text hevy_equipment "nullable"
        varchar origin "builtin | created | untracked | pending | manual | pushed (P9.17)"
        timestamptz updated_at
    }
    hevy_workouts {
        bigint user_id PK, FK "to hevy_connections, cascade"
        text hevy_workout_id PK "Hevy's id"
        bigint workout_id FK, UK "to workouts, cascade"
        jsonb raw "the workout as Hevy sent it"
        timestamptz hevy_updated_at
        int projected_sets
        jsonb skipped "reason to count, default empty"
        timestamptz synced_at
    }
    hevy_routines {
        bigint user_id PK, FK "to hevy_connections, cascade"
        bigint program_day_id PK, FK "to program_days, cascade"
        text hevy_routine_id UK "nullable, unique with user_id"
        bigint hevy_folder_id "nullable"
        int program_version "at least 1"
        bytea payload_hash "nullable, SHA-256 of the day last sent, refused or with nothing to send"
        timestamptz pushed_at "nullable"
        timestamptz create_sent_at "nullable, a create whose result is not stored"
        text last_error "nullable, a fixed word with ids"
    }
```

`hevy_api_keys` is a secret table: never exported or logged. `DELETE /v1/me/hevy` and account
deletion delete its row at once; `hevy_disconnect` or the purge's cascade removes the connection.
Its `webhook_secret_hash` (P9.15) is the SHA-256 of the secret Hevy sends with each webhook
delivery; it goes with the row, so a disconnect ends the webhook too. A Hevy delivery is a
`webhook_events` row with `source = 'hevy'` (section "Strava, sync and nutrition").
`hevy_exercise_links` go with the connection; the exercises they made stay the user's. The key to
`exercises` is checked at commit, so the purge's one `DELETE FROM users` passes although it
removes the user's exercises a cascade level before the links (ADR 0040).
`hevy_workouts` (P9.14) also goes with the connection, and with its workout: both keys are
cascades, so the purge needs no deferred key for it. Every Hevy workout has its `workouts` row
(`source = 'hevy'`), also when none of its sets could be stored.
Hevy's body measurements (P9.16) are `body_measurements` rows with `source = 'hevy'` (section
"Body and goals"), with no key to the connection: `hevy_disconnect` deletes them after the
connection. While `body_synced_at` is null, as on a new connection, the next body read takes
every page (diagram 38).
`hevy_routines` (P9.17, migration 0027) maps each day of the user's active program to the Hevy
routine trainsync keeps for it (diagram 39). It goes with the connection and with the day, both
cascades, and the push removes the rows of days outside the active program; their routines stay in
Hevy and `GET /v1/me/hevy` counts them as unmanaged (`routines_created` less the rows that hold a
routine). A Hevy workout started from a routine a row maps gets that row's `program_day_id` and
the version it was pushed with, once (the back-link). The export leaves `payload_hash` out as
internal state.

## 4. Class diagram — core modules

Generated from the code (public methods; Protocols shown as interfaces).

```mermaid
classDiagram
    direction LR

    class Settings {
        +str database_url
        +str redis_url
        +str strava_api_base_url
        +str strava_oauth_base_url
        +int|None strava_webhook_subscription_id
        +int strava_breaker_failure_threshold
        +float strava_breaker_cooldown_s
        +int worker_metrics_port
        +SecretStr token_encryption_key
        +list~SecretStr~ api_keys
        +list~str~ oauth_return_to_allowlist
        +SecretStr telegram_bot_token
        +list~int~ telegram_allowed_chat_ids
        +int|None telegram_notify_chat_id
        +str dashboard_public_url
        +SecretStr anthropic_api_key
        +str assistant_model
        +bool proposals_llm_enabled
        +int proposals_llm_daily_limit
        +bool proposals_llm_active
        +notify_chat_id() int|None
    }

    class StravaClient {
        -AsyncClient http
        -TokenProvider tokens
        -RetryPolicy policy
        -RateLimitHook budget
        -CircuitBreaker breaker
        -Clock clock
        -Sleep sleep
        +breaker_state BreakerState
        +get_athlete(athlete_id, priority) StravaAthlete
        +list_activities(athlete_id, before, after, page, per_page, priority) list~StravaActivity~
        +get_activity(athlete_id, activity_id, priority) StravaActivity
        +exchange_code(code) TokenResponse
        +refresh(refresh_token) TokenResponse
        +with_token_provider(provider) StravaClient
    }

    class TokenProvider {
        <<interface>>
        +access_token(athlete_id) str
        +force_refresh(athlete_id) str
    }

    class RateLimitHook {
        <<interface>>
        +allow(priority) Allowance
        +record(snapshot)
        +block_until(reset_at)
    }

    class TokenManager {
        -TokenStore store
        -RefreshLock lock
        -TokenRefresher refresher
        -Clock clock
        +access_token(athlete_id) str
        +force_refresh(athlete_id) str
    }

    class RedisRefreshLock {
        +acquire(athlete_id) str
        +release(athlete_id, owner)
        +is_held(athlete_id) bool
    }

    class SqlTokenStore {
        +get(athlete_id) Tokens
        +save(athlete_id, tokens)
    }

    class RetryPolicy {
        +int max_attempts
        +float base
        +float cap
        +ceiling(attempt) float
        +backoff(attempt, rng) float
    }

    class RateBudget {
        +float low_priority_threshold
        +record(snapshot)
        +allow(priority) Allowance
        +block_until(reset_at)
        +latest() BudgetState
    }

    class CircuitBreaker {
        +int failure_threshold
        +timedelta cooldown
        +state BreakerState
        +guard() async context
        +before_call() bool
        +on_success(probe)
        +on_failure(probe)
    }

    class RedisBreakerPublisher {
        <<BreakerListener>>
        +__call__(state, retry_at)
    }

    class TokenCipher {
        +from_settings(settings) TokenCipher
        +encrypt(plain) bytes
        +decrypt(cipher) str
    }

    class TokenRepository {
        +get(athlete_id) Tokens
        +upsert(athlete_id, access, refresh, expires_at, scope)
        +delete(athlete_id)
    }

    class AthleteRepository {
        +upsert_connected(strava_athlete_id) int
        +by_strava_id(strava_athlete_id) Athlete
        +is_active_locked(athlete_id) bool
        +deauthorize(athlete_id) int
    }

    class ActivityRepository {
        +upsert_many(athlete_id, activities) int
        +soft_delete(strava_activity_id) bool
        +delete_for_athlete(athlete_id) int
        +max_start_date(athlete_id) datetime
    }

    class SyncRunRepository {
        +open_run(athlete_id, kind, lock) SyncRun
        +create(athlete_id, kind, cursor, now) SyncRun
        +checkpoint(run_id, cursor, upserted, now)
        +set_status(run_id, status, now, error)
        +has_succeeded(athlete_id, kind) bool
    }

    class WebhookEventRepository {
        +insert_new(dedup_key, payload) int
        +claim(event_id, now) WebhookEvent
        +set_status(event_id, status, processed_at)
        +retry_candidates(now, stale_after, limit) list~WebhookEvent~
        +release_stuck(event_id, claimed_at) bool
        +count_dead() int
    }

    class ReadRepository {
        +active_athlete_ids(athlete_id) list~int~
        +activity_page(filter, after, limit) page
        +activity(strava_activity_id, athlete_ids) Activity
        +weekly_stats(filter, first_week, last_week) list~WeekStats~
        +summary(filter) Summary
        +latest_runs(athlete_ids) dict
        +webhook_summary() WebhookSummary
        +last_synced_at(athlete_ids) datetime
    }

    class StravaError {
        <<exception>>
    }
    class RateLimited {
        <<exception>>
        +datetime reset_at
    }
    class CircuitOpen {
        <<exception>>
        +datetime retry_at
    }
    class StravaAuthError {
        <<exception>>
    }
    class StravaUnauthorized {
        <<exception>>
    }
    class StravaNotFound {
        <<exception>>
    }
    class StravaRequestError {
        <<exception>>
        +int status_code
    }
    class StravaUnavailable {
        <<exception>>
    }

    class SyncDeps {
        +sessionmaker
        +ActivitySource strava
        +Budget budget
        +Clock clock
    }

    class WebhookDeps {
        +sessionmaker
        +ActivityFetcher strava
        +Clock clock
        +on_new_activity(strava_activity_id) callback|None
    }

    class Notifier {
        <<interface>>
        +str channel
        +send(chat_ref, text)
    }

    class TelegramNotifier {
        +str channel = telegram
        -TelegramApi api
        +send(chat_ref, text)
    }

    class NullNotifier {
        +str channel = null
        +send(chat_ref, text)
    }

    class TelegramApi {
        -AsyncClient http
        -SecretStr token
        -Sleep sleep
        +get_updates(offset, poll_timeout) list~Update~
        +send_message(chat_id, text)
    }

    class NotifyDeps {
        +sessionmaker
        +Notifier notifier
        +str|None chat_ref
        +str dashboard_url
        +Clock clock
    }

    class NotificationRepository {
        +claim(kind, object_id, now) bool
        +release(kind, object_id)
    }

    class NotifyFailedError {
        <<exception>>
        +float|None retry_after
    }
    class DeliveryUnknownError {
        <<exception>>
    }

    class WorkerJobs {
        <<arq jobs>>
        +backfill(ctx, athlete_id)
        +incremental_sync(ctx, athlete_id)
        +process_webhook_event(ctx, event_id)
        +schedule_incremental(ctx) cron 0,30
        +retry_webhooks(ctx) cron every 5 min
        +notify_new_activity(ctx, strava_activity_id) max 5 tries
    }

    WorkerJobs --> SyncDeps
    WorkerJobs --> WebhookDeps
    SyncDeps --> StravaClient
    SyncDeps --> RateBudget
    WebhookDeps --> StravaClient
    WorkerJobs ..> SyncRunRepository
    WorkerJobs ..> ActivityRepository
    WorkerJobs ..> AthleteRepository
    WorkerJobs ..> WebhookEventRepository
    WorkerJobs --> NotifyDeps
    NotifyDeps --> Notifier
    WorkerJobs ..> NotificationRepository
    Notifier <|.. TelegramNotifier
    Notifier <|.. NullNotifier
    TelegramNotifier --> TelegramApi
    TelegramNotifier ..> NotifyFailedError : raises
    TelegramNotifier ..> DeliveryUnknownError : raises
    TokenProvider <|.. TokenManager
    RateLimitHook <|.. RateBudget
    StravaClient --> TokenProvider
    StravaClient --> RetryPolicy
    StravaClient --> RateLimitHook
    StravaClient --> CircuitBreaker
    CircuitBreaker --> RedisBreakerPublisher : listener
    StravaClient ..> Settings
    TokenManager --> SqlTokenStore
    TokenManager --> RedisRefreshLock
    TokenManager ..> StravaClient : refresh()
    SqlTokenStore --> TokenRepository
    TokenRepository --> TokenCipher
    StravaError <|-- RateLimited
    StravaError <|-- CircuitOpen
    StravaError <|-- StravaAuthError
    StravaAuthError <|-- StravaUnauthorized
    StravaError <|-- StravaNotFound
    StravaError <|-- StravaRequestError
    StravaError <|-- StravaUnavailable
    StravaClient ..> StravaError : raises
```

## 5. Sequence — OAuth connect

```mermaid
sequenceDiagram
    autonumber
    actor U as User (browser)
    participant API as trainsync API
    participant S as Strava OAuth
    participant DB as PostgreSQL
    participant Q as Redis (arq)

    U->>API: GET /auth/strava/login (Bearer session, or the BFF's POST /v1/me/strava/authorize-url)
    API->>API: CurrentUser, sign_state(now, user_id, return_to)
    API-->>U: 302 → /oauth/authorize?client_id&scope=read,activity:read_all&state
    U->>S: authorize
    S-->>U: 302 → /auth/strava/callback?code&state&scope
    U->>API: GET /auth/strava/callback
    API->>API: verify_state(), check scope contains activity:read_all
    alt invalid state / missing scope / access_denied
        API-->>U: 400
    else ok
        API->>S: POST /oauth/token (authorization_code)
        S-->>API: access_token, refresh_token, expires_at, athlete
        alt athlete bound to another user (ADR 0037)
            API-->>U: 409, nothing written
        end
        API->>DB: BEGIN, upsert athlete (user_id from state, active=true), upsert encrypted tokens, COMMIT
        API->>Q: enqueue backfill (job id backfill:{athlete_id})
        API-->>U: 200 {athlete_id, backfill: "queued"}
    end
```

## 5b. Sequence — Hevy connect (P9.12, ADR 0040)

```mermaid
sequenceDiagram
    autonumber
    actor U as User (web BFF)
    participant API as trainsync API
    participant H as Hevy API
    participant DB as PostgreSQL
    participant Q as Redis (arq)

    U->>API: PUT /v1/me/hevy {api_key} (Bearer session)
    API->>API: HEVY_ENABLED? else 404
    API->>API: trim, 1-256 visible ASCII? else 422 invalid_key
    API->>DB: read my connection
    alt disconnecting
        API-->>U: 409 hevy_disconnecting
    end
    API->>H: GET /v1/user/info (api-key, high priority, no session open)
    alt 401
        API-->>U: 422 invalid_key, nothing stored
    else down, budget closed, breaker open
        API-->>U: 503 hevy_unavailable (Retry-After), nothing stored
    end
    H-->>API: id, username
    API->>DB: BEGIN, upsert connection (same account, not disconnecting), upsert encrypted key, COMMIT
    alt account of another user / another account of mine
        API-->>U: 409 hevy_account_taken / hevy_account_differs, rolled back
    end
    API->>Q: enqueue hevy_backfill while the first import has not finished (job id hevy-backfill:{user_id})
    API->>Q: enqueue hevy_sync_templates every time (job id hevy-templates:{user_id}, P9.13)
    API->>Q: enqueue hevy_sync_body every time (job id hevy-body:{user_id}, P9.16, diagram 38)
    opt push_routines on
        API->>Q: enqueue hevy_push_routines (job id hevy-push:{user_id}, P9.17, diagram 39)
    end
    API-->>U: 201 new / 200 new key, the connection without the key
```

## 6. Sequence — token refresh with per-athlete lock

Two jobs need a token for the same athlete at the same moment, and the token is about to expire.

```mermaid
sequenceDiagram
    autonumber
    participant J1 as Job A
    participant J2 as Job B
    participant TM as TokenManager
    participant R as Redis
    participant DB as PostgreSQL
    participant S as Strava OAuth

    par
        J1->>TM: access_token(42)
    and
        J2->>TM: access_token(42)
    end
    TM->>DB: read tokens (expires in < 5 min)
    TM->>R: SET token-refresh:42 uuidA NX PX 15000
    R-->>TM: OK (A holds lock)
    TM->>R: SET token-refresh:42 uuidB NX PX 15000
    R-->>TM: nil (B waits)
    TM->>DB: re-read tokens (still expiring)
    TM->>S: POST /oauth/token (refresh_token)
    S-->>TM: new access + NEW refresh token
    TM->>DB: upsert encrypted tokens
    TM->>R: compare-and-delete token-refresh:42 uuidA
    TM-->>J1: new access token
    loop until lock free (bounded)
        TM->>R: lock still held?
    end
    TM->>DB: re-read tokens (now fresh)
    TM-->>J2: new access token (no second refresh)
```

## 7. Sequence — Strava call: retries, rate limit, breaker

```mermaid
sequenceDiagram
    autonumber
    participant Job
    participant C as StravaClient
    participant B as CircuitBreaker
    participant RB as RateBudget
    participant S as Strava API

    Job->>C: list_activities(before, priority=low)
    C->>RB: allow(low)
    alt usage ≥ 80%
        RB-->>C: denied, resume_at = next quarter hour
        C-->>Job: RateLimited → run paused, deferred
    else allowed
        C->>B: before_call()
        alt open, or half-open with a probe in flight
            B-->>C: CircuitOpen(retry_at)
            C-->>Job: CircuitOpen → run paused, job deferred to retry_at (+ jitter)
        else closed / half-open probe
            loop attempt 1..4
                C->>S: GET /athlete/activities (timeouts 3s/10s)
                S-->>C: response + X-RateLimit-* headers
                C->>RB: record(snapshot)
                alt 2xx
                    C->>B: on_success()
                    C-->>Job: activities
                else 429
                    C->>B: on_success() (Strava answered)
                    C-->>Job: RateLimited(reset_at) — no retry
                else 5xx / timeout
                    C->>C: sleep(full jitter backoff)
                else other 4xx
                    C->>B: on_success() (Strava answered)
                    C-->>Job: error — no retry
                end
            end
            C->>B: on_failure() (retries exhausted)
            C-->>Job: StravaUnavailable → run paused, deferred 30 s
        end
    end
```

## 8. Sequence — resumable backfill

```mermaid
sequenceDiagram
    autonumber
    participant W as Worker: backfill(42)
    participant DB as PostgreSQL
    participant C as StravaClient

    W->>DB: SELECT … FOR UPDATE open sync_run (backfill, running|paused)
    alt running and heartbeat (updated_at) < 5 min old
        W-->>W: already_running → return (another worker owns it)
    else none
        W->>DB: create {cursor.before = null}, status = running
    else paused, or running with a stale heartbeat (its worker died)
        W->>DB: status = running (keep cursor)
    end
    loop until history done
        W->>C: list_activities(before=cursor, page=1, per_page=200)
        C-->>W: page (≤ 200, newest first)
        alt page empty
            W->>DB: sync_run.status = succeeded
        else
            W->>DB: BEGIN
            W->>DB: INSERT … ON CONFLICT (strava_activity_id) DO UPDATE
            W->>DB: sync_run.cursor = min(start_date)+1, pages++, upserted += n, updated_at = now
            W->>DB: COMMIT
            opt short page that made no progress
                W->>DB: sync_run.status = succeeded
            end
        end
    end
    Note over W,DB: RateLimited / CircuitOpen / StravaUnavailable / budget denial → status = paused, job deferred.<br/>Crash anywhere → the next run starts from the last committed cursor.<br/>Re-fetching one page is harmless because upserts are idempotent.
```

## 9. Sequence — webhook ack-then-process

```mermaid
sequenceDiagram
    autonumber
    participant S as Strava
    participant API as POST /webhooks/strava
    participant DB as PostgreSQL
    participant Q as Redis (arq)
    participant W as Worker
    participant C as StravaClient

    S->>API: event {object_type, object_id, aspect_type, event_time, …}
    API->>API: validate, dedup_key = sha256(sub:type:id:aspect:time)
    API->>DB: INSERT webhook_events ON CONFLICT (dedup_key) DO NOTHING RETURNING id
    alt new row
        API->>Q: enqueue process_webhook_event(id), job id webhook:{id}
        Note over API,Q: enqueue fails → still 200; retry cron recovers stale pending
    else duplicate
        Note over API: nothing to enqueue
    end
    API-->>S: 200 (measured p99 ≈ 7 ms locally, hard limit 2 s)

    Q->>W: process_webhook_event(id)
    W->>DB: claim: status pending|failed → processing, attempts++, last_attempt_at = now
    alt unknown owner / inactive athlete
        Note over W: nothing to do
    else activity create / update
        W->>C: get_activity(object_id, priority=high)
        C-->>W: current state (or 404 → treat as deleted)
        W->>DB: athlete active FOR SHARE? → upsert (or soft delete)
    else activity delete
        W->>DB: soft delete
    end
    alt done
        W->>DB: status = processed
    else RateLimited / CircuitOpen
        W->>DB: status = pending, job deferred (arq Retry)
    else other error
        W->>DB: status = failed (retry cron: backoff 2^n min, 8 attempts)
    end
```

## 10. Sequence — deauthorization

```mermaid
sequenceDiagram
    autonumber
    participant S as Strava
    participant API as Webhook handler
    participant W as Worker
    participant DB as PostgreSQL

    S->>API: athlete update {authorized: "false"}
    API->>DB: insert event (dedup)
    API-->>S: 200
    API->>W: enqueue process_webhook_event
    W->>DB: BEGIN
    W->>DB: athletes.active = false (row lock: in-flight sync pages wait, then write nothing)
    W->>DB: DELETE oauth_tokens WHERE athlete_id
    W->>DB: DELETE activities WHERE athlete_id
    W->>DB: COMMIT, event processed
    Note over W,DB: Later events for this athlete are marked processed without fetching.
```

## 11. Sequence — dashboard request through the BFF

The browser talks to the web server alone, with two exceptions (ADR 0011's updates). The pieces of an
Apple Health export, and the reads of how far its upload stands, go from the browser straight to the
API's `/v1/health/imports/…`, under a token of that one import (section 45). And Strava's sign-in sends
the browser through the API's callback, `/auth/strava/callback` (section 5). The web holds no API key:
the user's API session token is sealed in the `ts_session` cookie (AES-256-GCM,
`DASHBOARD_SESSION_SECRET`) and added as `Authorization: Bearer` in one place, `lib/upstream.ts`
(ADR 0011, ADR 0034). A 401 from the API clears the cookie and sends the browser to `/login`.

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant P as proxy.ts (access gate)
    participant RSC as Dashboard page (server components)
    participant BFF as BFF route /api/ts/[...path]
    participant UP as lib/upstream.ts
    participant API as trainsync API /v1

    U->>P: GET /?from=2025-03-01&to=2025-12-31 (session cookie)
    P->>P: openSession(cookie, DASHBOARD_SESSION_SECRET)
    alt no or invalid session
        P-->>U: 307 → /login?next=… (a page) or 401 JSON (an /api/ call)
    else valid
        P->>RSC: render
        par one Suspense block each
            RSC->>UP: api.summary(from, to, sport)
            UP->>API: GET /v1/stats/summary + Bearer token (timeout 10 s, no-store)
            API-->>UP: totals, by sport, last_synced_at
        and
            RSC->>UP: api.weekly(from, to, sport)
            UP->>API: GET /v1/stats/weekly + Bearer token
            API-->>UP: weeks (zero-filled)
        end
        RSC-->>U: streamed HTML: KPI tiles, weekly chart, by sport (no token in it)
    end

    Note over U,BFF: Client components ("Load more" on /activities, the 15 s refresh on /sync)
    U->>P: GET /api/ts/v1/activities?cursor=… (session cookie)
    P->>BFF: valid session
    BFF->>BFF: allowedMethods(path)? (unknown path 404, wrong method 405)
    BFF->>UP: upstreamRequest(GET, path, query)
    UP->>API: GET /v1/activities?cursor=… + Bearer token
    alt 2xx
        API-->>UP: page
        UP-->>BFF: data
        BFF-->>U: 200 JSON (Cache-Control: no-store)
    else API error / unreachable
        UP-->>BFF: status + short message (no upstream details, unreachable = 502)
        BFF-->>U: {error} with that status
    end

    Note over U,BFF: Writes (lib/mutate.ts): training, nutrition, check-ins
    U->>P: PUT /api/ts/v1/training/workouts/42/sets/<uuid> (session + ts_csrf cookies, X-CSRF-Token, JSON)
    P->>BFF: valid session (proxy.ts sets ts_csrf if it is missing)
    BFF->>BFF: allowlist (404/405) → Origin/Referer = WEB_PUBLIC_URL (403) → X-CSRF-Token = ts_csrf cookie (403)
    BFF->>BFF: application/json (415), ≤ 64 KB read with a cap (413), parses as JSON (400)
    BFF->>UP: upstreamRequest(PUT, path, query, body)
    UP->>API: PUT /v1/training/... + Bearer token (no browser cookies or headers)
    API-->>UP: status + JSON
    UP-->>BFF: data, or {error, detail}
    BFF-->>U: same status, JSON only (no upstream headers)
```

## 12. Sequence — new activity → notification

Only a live `activity create` webhook leads to a notification; backfill and incremental sync
import history and never enqueue one. Exactly one message per activity (ADR 0012).

```mermaid
sequenceDiagram
    autonumber
    participant S as Strava
    participant API as POST /webhooks/strava
    participant DB as PostgreSQL
    participant Q as Redis (arq)
    participant W as Worker: process_webhook_event
    participant N as Worker: notify_new_activity
    participant T as Notifier (TelegramNotifier)

    S->>API: activity create (delivered twice)
    API->>DB: INSERT webhook_events ON CONFLICT (dedup_key) DO NOTHING
    Note over API,DB: the second delivery is a duplicate: nothing enqueued
    API->>Q: enqueue process_webhook_event(id)
    Q->>W: run
    W->>DB: claim event, fetch current state from Strava, upsert activity
    W->>Q: enqueue notify_new_activity(strava_id), job id notify:{strava_id}
    Note over W,Q: same job id already queued or recently done → not enqueued again
    Q->>N: run (try n)
    alt no bot token (NullNotifier), or the athlete's user has no linked chat
        N-->>N: disabled
    else activity deleted or athlete gone
        N-->>N: skipped
    else a Hevy workout of the user stands for the activity (P9.15, diagram 37)
        N-->>N: linked: no claim, no message
    else
        N->>DB: INSERT notifications (user_id, new_activity, strava_id) ON CONFLICT DO NOTHING, COMMIT
        alt already claimed
            N-->>N: duplicate: send nothing
        else claimed
            N->>T: send(the user's linked chat, text with link to /activities/{id})
            alt delivered
                T-->>N: ok → sent
            else no answer after the request went out (DeliveryUnknownError)
                T-->>N: keep the claim → unknown (better one missed message than two)
            else definite failure (NotifyFailedError, e.g. Telegram 5xx or 429)
                T-->>N: error
                N->>DB: DELETE the claim (release)
                N->>Q: arq Retry, defer max(10 s · 3^(n-1), retry_after), gave_up after 5 tries
            end
        end
    end
```

## 13. State — circuit breaker

```mermaid
stateDiagram-v2
    [*] --> Closed
    Closed --> Closed : success, 4xx or 429 / reset failure count
    Closed --> Open : N consecutive StravaUnavailable (5xx / timeouts after retries)
    Open --> HalfOpen : cooldown elapsed
    Open --> Open : call → CircuitOpen(retry_at)
    HalfOpen --> Closed : probe answered (2xx, 4xx or 429)
    HalfOpen --> Open : probe fails
    HalfOpen --> HalfOpen : other calls → CircuitOpen (only one probe)
    HalfOpen --> HalfOpen : probe cancelled / non-Strava error → next call probes
```

Per process (ADR 0005). Defaults: N = 5, cooldown = 30 s.

## 14. State — webhook event

```mermaid
stateDiagram-v2
    [*] --> pending : POST stored (new dedup_key)
    pending --> processing : worker claims (attempts + 1)
    processing --> processed : applied / ignored (unknown owner, inactive athlete)
    processing --> pending : RateLimited / CircuitOpen (deferred) / worker shutdown
    processing --> failed : error
    failed --> processing : retry cron (backoff, attempts < 8)
    failed --> [*] : attempts ≥ 8 (dead letter)
    processed --> [*]
```

## 15. State — sync run

```mermaid
stateDiagram-v2
    [*] --> running : job starts
    running --> paused : budget denial / 429 / CircuitOpen / StravaUnavailable / worker shutdown
    paused --> running : deferred job resumes from cursor
    running --> running : heartbeat stale > 5 min (worker died) → next job takes over, same cursor
    running --> succeeded : history done (empty page, or short page with no progress)
    running --> failed : auth error / unexpected error
    succeeded --> [*]
    failed --> [*]
```

## 16. Activity — rate-limit budget decision

```mermaid
flowchart TD
    start([Strava call requested]) --> blocked{"blocked_until<br/>in the future?<br/>(after a 429)"}
    blocked -- yes --> wait["deny: resume at blocked_until"]
    blocked -- no --> snap{"snapshot from<br/>current 15-min window?"}
    snap -- no --> allow["allow"]
    snap -- yes --> prio{priority}
    prio -- high --> exhausted{"15-min usage<br/>= 100%?"}
    exhausted -- yes --> wait2["deny: resume at next quarter hour"]
    exhausted -- no --> allow
    prio -- low --> thr{"short or daily<br/>usage ≥ 80%?"}
    thr -- yes --> pause["deny: pause backfill/incremental<br/>until next window"]
    thr -- no --> allow
    allow --> doCall["call Strava, record X-RateLimit-* headers"]
    doCall --> is429{"429?"}
    is429 -- yes --> setblk["set blocked_until = next quarter hour"]
    is429 -- no --> done([done])
    setblk --> done
```

## 17. State — daily check-in conversation

State in Redis (`checkin:{chat}:{yyyymmdd}`, 6 h TTL). Every transition raises `seq`; buttons carry
`ci:{yyyymmdd}:{seq}:{action}`, so a button from an older message, a double tap or a redelivered
press no longer matches and gets a polite "earlier question" toast. A redelivered text answer has
an `update_id` the state already saw and is ignored (ADR 0020).

```mermaid
stateDiagram-v2
    [*] --> status : /report, "rapor", or the worker's prompt (seq 0)
    status --> exercise : Done / Partly, active program<br/>(PUT check-in, start or reuse today's workout)
    status --> freeform : Done / Partly, no program
    status --> reason : Skipped
    status --> scale : Rest / Sick (stored, no pushing)
    exercise --> exercise : As planned / ±2.5 kg / typed sets / Skip exercise<br/>(PUT sets, next exercise)
    exercise --> exercise : invalid input → re-prompt
    exercise --> scale : last exercise
    freeform --> freeform : "bench 80x5x3" (PUT sets) / numbered choice
    freeform --> scale : Finish / "done"
    reason --> scale : text, or Skip (hardcore may push here only)
    scale --> sleep : number or Skip
    sleep --> energy : number or Skip
    energy --> done : 1-5 or Skip<br/>(PUT check-in, summary with volume, PRs, streak)
    done --> status : Edit (same client ids: overwrite, never duplicate)
    done --> [*] : TTL 6 h
```

## 18. Sequence — evening check-in prompt

```mermaid
sequenceDiagram
    autonumber
    participant Cron as worker cron (every 5 min)
    participant DB as Postgres
    participant TG as Telegram
    participant Bot as bot process
    participant API as API
    Note over Cron,DB: for each user with a linked chat (Phase 8), in the user's time zone
    Cron->>DB: check-in for the user's local today? prompt / reminder claimed?
    alt before the user's check-in time (default CHECKIN_TIME), or answered
        Cron-->>Cron: nothing
    else due and not sent yet
        Cron->>DB: claim (user_id, checkin_prompt, yyyymmdd) — ON CONFLICT DO NOTHING
        Cron->>TG: sendMessage to the linked chat + 5 status buttons (seq 0)
        Note over Cron,DB: failure → release, next tick retries;<br/>unknown outcome → keep the claim
    else prompt sent ≥ CHECKIN_REMINDER_MINUTES ago, unanswered
        Cron->>DB: claim (user_id, checkin_reminder, yyyymmdd)
        Cron->>TG: one reminder
    end
    TG-->>Bot: callback_query (getUpdates)
    Bot->>API: PUT /v1/checkins/{date} (status) + service key + X-Acting-User
    Bot->>TG: answerCallbackQuery, remove buttons, next question
```

## 19. Sequence — log a set with retry

The client id is created once per set row, so a double tap, a retry and a replay from the queue
are the same `PUT` (ADR 0017). Gym Wi-Fi drops the answer, not the request, in the second case.

```mermaid
sequenceDiagram
    autonumber
    participant UI as Workout screen
    participant Q as Retry queue (localStorage)
    participant BFF as BFF /api/ts
    participant API as API
    participant DB as Postgres

    Note over UI,API: the workout itself was started the same way: PUT /v1/training/workouts/{uuid W}
    UI->>UI: tap ✓ (row already has client_id = uuid A)
    UI->>BFF: PUT /v1/training/workouts/42/sets/A (CSRF token, JSON)
    BFF->>API: PUT … + Bearer token
    API->>DB: INSERT … ON CONFLICT (user_id, client_id) DO UPDATE … RETURNING xmax = 0
    DB-->>API: row, created
    API-->>UI: 201 set
    UI->>UI: second tap on the same row: same uuid A
    UI->>BFF: PUT …/sets/A
    BFF->>API: PUT …/sets/A
    API->>DB: upsert, conflict → update
    API-->>UI: 200, same body (still one row)
    UI->>BFF: PUT …/sets/B (next set)
    BFF->>API: PUT …/sets/B
    API->>DB: upsert (stored)
    API--xUI: answer lost (Wi-Fi drop, status 0)
    UI->>Q: keep {path …/sets/B, body}
    Note over UI,Q: browser fires `online`, or the next write succeeds
    Q->>BFF: PUT …/sets/B (same path, same body)
    BFF->>API: PUT …/sets/B
    API->>DB: upsert, conflict → update
    API-->>Q: 200, entry leaves the queue (still one row)
    Note over Q,API: a 4xx answer is final: the entry is dropped and shown as an error
```

## 20. Sequence — rest timer and a backgrounded tab

Timers store absolute times and render `endsAt − now()`, so frozen intervals in a backgrounded
tab or behind a locked screen do not matter (ADR 0021).

```mermaid
sequenceDiagram
    autonumber
    participant U as Lifter
    participant UI as Workout screen
    participant LS as localStorage
    participant OS as Browser / phone

    U->>UI: log set 2 of Bench Press (rest 90 s)
    UI->>LS: save {endsAt: now + 90 000, alerted: false}
    loop every 250 ms while visible
        UI->>UI: render ceil((endsAt − now) / 1000)
    end
    U->>OS: lock the screen
    OS-->>UI: intervals throttled or frozen
    Note over UI: 3 minutes pass, nothing renders
    U->>OS: unlock
    OS-->>UI: visibilitychange / next tick
    UI->>UI: remaining = max(0, endsAt − now) = 0 → 0:00
    alt zero passed less than 60 s ago and not alerted
        UI->>OS: vibrate, beep, optional Notification
        UI->>LS: alerted = true
    else asleep long past zero
        UI->>LS: alerted = true (no late alarm)
    end
    U->>UI: reload the page
    UI->>LS: read state for workout 42
    LS-->>UI: endsAt, alerted (timer restored, no repeated alert)
```

## 21. Deployment — production on the MacBook (Phase 7)

What the internet reaches, and what answers it: the gateway of `compose.prod.yml` on
`127.0.0.1:8080`, and the demo's on `127.0.0.1:8081`, both on a MacBook that is always on and does not
sleep on power. Every path is below `https://<mac>.<tailnet>.ts.net`.

```mermaid
flowchart TB
    strava[("Strava<br/>OAuth + webhooks")]
    hevy[("Hevy<br/>webhooks, only<br/>with HEVY_ENABLED")]
    vercel["Vercel<br/>web/ BFF (server-side)"]
    iphone["iPhone, a user's<br/>iOS Shortcut (P9.2)"]
    computer["A user's computer<br/>export.zip in pieces (P9.3)"]
    gha["GitHub Actions<br/>public-check (every 6 h)"]

    funnel["Tailscale Funnel · TLS for<br/>&lt;mac&gt;.&lt;tailnet&gt;.ts.net<br/>:443 real · :8443 demo"]

    demo["MacBook<br/>compose.demo.yml<br/>read-only demo<br/>(diagram 25)"]

    subgraph mac["MacBook"]
        gw["gateway (Caddy)<br/>route allowlist<br/>strips X-Acting-User<br/>/v1/auth/* 30/min"]
        bot["bot"]
        api["api"]
        worker["worker"]
        files[("volume health-imports<br/>in no backup (P9.3)")]
        pg[("postgres<br/>internal network")]
        rd[("redis<br/>internal network")]
    end

    strava -- "/auth/strava/callback<br/>/webhooks/strava" --> funnel
    hevy -- "/webhooks/hevy<br/>+ Bearer secret" --> funnel
    vercel -- "/v1/*<br/>+ Bearer session token" --> funnel
    iphone -- "/v1/health/ingest<br/>+ Bearer health token" --> funnel
    computer -- "/v1/health/imports/*<br/>+ Bearer import token" --> funnel
    gha -- "allowlisted → forwarded<br/>everything else → 404" --> funnel
    funnel -- "http 127.0.0.1:8080" --> gw
    funnel -- "http 127.0.0.1:8081" --> demo
    bot --> api
    gw --> api
    api --> pg
    api --> rd
    worker --> pg
    worker --> rd
    api -- "writes the pieces" --> files
    worker -- "reads, removes" --> files
```

What starts the stack, ships it, saves its data and watches it, and which of its services call out to
Hevy:

```mermaid
flowchart TB
    agent["LaunchAgent<br/>com.trainsync.stack<br/>at login: wait for<br/>Docker, then start"]
    deploy["make deploy<br/>make rollback<br/>green CI, pre-deploy<br/>backup, migrate, smoke"]
    stack["compose.prod.yml<br/>the stack of the<br/>picture above"]
    api["api"]
    worker["worker"]
    backup["backup<br/>nightly pg_dump + age<br/>retention<br/>weekly restore check"]
    gha["GitHub Actions<br/>uptime (every 15 min)"]
    hevy[("Hevy<br/>api.hevyapp.com<br/>(only with HEVY_ENABLED)")]
    icloud[("iCloud Drive<br/>trainsync-backups<br/>(*.dump.age)")]
    tg["Telegram"]

    agent -. "mac-prod.sh up" .-> stack
    deploy -. "images tagged by git SHA" .-> stack
    stack --- api
    stack --- worker
    stack --- backup
    api -. "HTTPS: the key check<br/>at connect" .-> hevy
    worker -. "HTTPS: imports, body<br/>read, routine push" .-> hevy
    worker -. "reads<br/>backup age" .-> icloud
    worker -. "stack alerts:<br/>start / clear" .-> tg
    backup -- "encrypted dumps" --> icloud
    backup -. "backup and restore-<br/>check result" .-> tg
    gha -. "uptime: down /<br/>recovered" .-> tg
```

## 22. Sequence — nightly backup and weekly restore check (P7.4, ADR 0024)

```mermaid
sequenceDiagram
    participant L as backup loop
    participant PG as postgres
    participant D as BACKUP_DIR (iCloud Drive)
    participant S as scratch Postgres (in the backup container)
    participant T as Telegram
    loop every minute
        L->>D: due? (slot passed, no backup since)
    end
    L->>PG: BEGIN REPEATABLE READ; pg_export_snapshot()
    L->>PG: row counts of every table (same snapshot)
    L->>PG: pg_dump -Fc --snapshot
    L->>D: age -r recipient → .name.partial, then rename .counts.json and .dump.age
    L->>D: retention (7 daily / 4 weekly / 6 monthly)
    alt restore-check weekday and identity mounted
        L->>S: age -d (authenticated) → pg_restore
        L->>S: row counts
        L->>L: compare with .counts.json
        L->>T: passed / FAILED
    else backup failed
        L->>T: backup FAILED, retry in 1 h
    end
```

## 23. Activity — make deploy and make rollback (P7.5, ADR 0026)

```mermaid
flowchart TD
    start(["make deploy"]) --> clean{"clean worktree, branch main,<br/>HEAD == origin/main after fetch?"}
    clean -- no --> refuse(["refuse · deploys.log"])
    clean -- yes --> ci{"gh run list --commit SHA --workflow ci<br/>completed success?"}
    ci -- no --> refuse
    ci -- yes --> build["build images, TRAINSYNC_TAG = SHA[:12]"]
    build --> backup["backup now predeploy&lt;sha7&gt;"]
    backup --> before["alembic current → rev_before"]
    before --> migrate["one-shot migrate: alembic upgrade head → rev_after"]
    migrate --> state["deploy-state: current = new, previous = old, rev_before"]
    state --> up["up -d"]
    up --> smoke{"smoke: /health/ready via gateway,<br/>/v1/sync/status with an API key, bot getMe"}
    smoke -- ok --> done(["success · deploys.log · Telegram"])
    smoke -- fail --> rb
    build & backup & migrate -- fail --> abort(["abort: the old version keeps running · Telegram"])

    rbstart(["make rollback"]) --> rb{"previous deploy recorded<br/>and its image present?"}
    rb -- no --> rbrefuse(["refuse"])
    rb -- yes --> crossed{"migrations between<br/>rev_before and rev_after?"}
    crossed -- none --> old["up -d with the previous tag"]
    crossed -- "all reversible = True" --> down["alembic downgrade rev_before<br/>(new image: it has the downgrade code)"]
    down --> old
    crossed -- "any reversible = False" --> restore(["refuse · print the restore steps<br/>(pre-deploy backup, then rollback --restored)"])
    old --> rbdone(["smoke test · deploy-state: current = previous · Telegram"])
```

## 24. State — uptime and stack alerts (P7.8, ADR 0027)

External uptime, per target (`src/trainsync/ops/uptime.py`, run by `.github/workflows/uptime.yml`
every 15 minutes; state in the Actions cache). Threshold 2: flapping (fail, ok, fail, ok) never
reaches `down`.

```mermaid
stateDiagram-v2
    [*] --> up
    up --> up: ok
    up --> failing: fail (n = 1)
    failing --> up: ok
    failing --> failing: fail, n + 1 below 2
    failing --> down: fail, n + 1 reaches 2 / send DOWN
    down --> down: fail / nothing
    down --> up: ok / send RECOVERED
    note right of down
        a failed send keeps the old state:
        the next run sends again
    end note
```

Stack alerts, per condition (`src/trainsync/modules/notifications/alerts.py`, worker cron every 5 minutes; state
in Redis `alert:<condition>`). Grace: 30 min for the circuit breaker, 0 for the others (their
threshold is in the observation: dead letters > 0, backup > 36 h, sync > 2 h).

```mermaid
stateDiagram-v2
    [*] --> ok
    ok --> pending: bad (bad_since = now)
    pending --> ok: ok / nothing
    pending --> pending: bad, inside the grace
    pending --> alerted: bad, grace over / send alert
    alerted --> alerted: bad / nothing
    alerted --> ok: ok / send resolved
    note left of pending
        unknown (no breaker report,
        never synced) changes nothing
    end note
```

## 25. Deployment — public read-only demo (P7.9, ADR 0028)

```mermaid
flowchart TB
    visitor["Visitor (README link)"]
    preview["Vercel preview<br/>web/ BFF · demo account<br/>demo@trainsync.invalid"]

    subgraph ts["Tailscale"]
        funnel["Funnel :8443"]
    end

    subgraph dd["Docker Desktop · compose.demo.yml (project trainsync-demo)"]
        gw["gateway (same Caddy image + routes.toml)<br/>127.0.0.1:8081"]
        api["api · DEMO_MODE=true<br/>DemoReadOnlyMiddleware: writes → 403<br/>except login / logout"]
        subgraph backend["backend network (internal)"]
            pg[("postgres · demo-pgdata")]
            rd[("redis")]
            fs["fake_strava (no real Strava)"]
            worker["demo worker<br/>reset cron 03:00 UTC"]
            seed["seed (one-shot on up)<br/>python -m trainsync.entrypoints.demo reset"]
        end
    end

    visitor --> preview
    preview -- "POST /v1/auth/login, then GET /v1/* + Bearer" --> funnel
    funnel -- "http 127.0.0.1:8081" --> gw
    gw --> api
    api -- "reads" --> pg
    api --> rd
    seed -- "wipe + synthetic dataset<br/>(seed.py, fixed RNG)<br/>the B days' workouts source hevy,<br/>Hevy off: no connection, no key" --> pg
    worker -- "same reset nightly" --> pg
    api -. "Strava URLs point here" .-> fs
```

## 26. Sequence — the coach during a workout (P6.11, ADR 0030)

Every message claims a `notifications` row first; quiet hours drop it; check-in workouts get none.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (web / bot)
    participant API as API
    participant Q as arq (Redis)
    participant W as Worker (coach jobs)
    participant T as Telegram

    C->>API: PUT /v1/training/workouts/{client_id} (201)
    API->>Q: coach_workout_started:{id}
    Q->>W: coach_workout_started
    W->>T: start line (savage or tone pack)
    C->>API: PUT …/sets/{client_id} (201)
    API->>Q: coach_set_logged:{set id}
    Q->>W: coach_set_logged
    alt below plan (reps < rep_min or lighter than the suggestion)
        W->>T: under target (once per exercise per workout)
    end
    W->>Q: coach_rest_over, deferred to completed_at + rest_seconds
    Q->>W: coach_rest_over
    alt still the latest set, planned sets left, not late
        W->>T: "kalk, sıradaki set"
    end
    C->>API: POST …/finish
    API->>Q: coach_workout_finished:{id}
    Q->>W: coach_workout_finished
    W->>T: summary + PRs + verdict (good / missing sets)
```

## 27. Sequence — /lang and the chat's language (P6.12, ADR 0031)

`BOT_LANG` is the default; a stored choice wins. The bot sets the language once per update, the
worker once per job, read at send time. Since Phase 8 the choice is the linked user's
`user_settings.lang` (ADR 0036).

```mermaid
sequenceDiagram
    autonumber
    participant U as User (linked Telegram chat)
    participant B as Bot
    participant API as API
    participant DB as Postgres (user_settings)
    participant W as Worker

    U->>B: /lang
    B->>API: GET /v1/telegram/chats/{chat} (user id + settings, cached BOT_CHAT_CACHE_S)
    API->>DB: SELECT telegram_chats, user_settings
    B-->>U: "Türkçe" / "English" buttons
    U->>B: press "English"
    B->>API: PATCH /v1/me/settings {"lang": "en"} + service key + X-Acting-User
    API->>DB: upsert user_settings
    B->>B: drop the chat's cache entry
    B-->>U: confirmation in English (savage line in savage mode)
    Note over W: a reminder, check-in or notification for this user is due
    W->>DB: SELECT the user's settings and linked chat
    W-->>U: message in English
```

## 28. Activity — a chat message in savage mode, profanity and the guardrails (P6.13, ADR 0032)

Distress first, then pain, then the triggers. The calm replies never get a max opener; every other
savage message does in max, unless it already carries a max line.

```mermaid
flowchart TD
    M[chat message] --> D{distress?<br/>guilt, threw up, not eating,<br/>self-hate, binge}
    D -- yes --> C1[calm SAFETY_DISTRESS reply<br/>no swearing, no assistant]
    D -- no --> P{pain, injury, illness?}
    P -- yes --> C2[calm SAFETY_PAIN reply<br/>no swearing, no assistant]
    P -- no --> S{savage in effect?<br/>configured, not /yumusak}
    S -- no --> N[tone pack / assistant]
    S -- yes --> F{unhealthy choice?<br/>junk, sugar, alcohol,<br/>cigarettes, up late}
    F -- yes --> R1[food_roast line + one move<br/>+ day's target unchanged]
    F -- no --> E{excuse?}
    E -- yes --> R2[excuse roast + one action today]
    E -- no --> N
    R1 & R2 & N --> L{profanity max?<br/>/swear, else BOT_PROFANITY}
    L -- roast --> OUT[send]
    L -- max --> O[lines from the max pools;<br/>max_opener in front of a message<br/>with no savage line]
    O --> OUT
    C1 & C2 --> OUT
```

## 29. Layers — code layout and allowed imports (ADR 0033)

Imports only point down. import-linter checks the layer order, the independence of the
entrypoints, the module order and that `ops` stays standard-library only (`make lint`). Every
module may import any module's `models.py`. `stats` has its own layer between `chat` and
`admin | users` because it reads check-ins, nutrition rules and user settings (ADR 0038).
`body` (P9.1, ADR 0042) has its own layer between `training` and `activities`, so every module
that reads or writes a weight (`training`, `checkin`, `nutrition`, `hevy`, `apple_health`, `stats`)
sits above it. `apple_health` (P9.2, ADR 0049) shares the layer of `hevy`: both bring a provider's data in
and write it through `body`, which does not know how it came.
`proposals` (P9.5, ADR 0045; P9.6, ADR 0046) has its own layer between `chat` and `stats`, because
it reads check-ins, goals, the trend weight and the expenditure estimate, and writes programs and the
targets of the nutrition profile.
`training` and `sync` read `hevy_workouts`, a table of a module they may not import otherwise (P9.14): the
dotted arrow, and the second head of the one between `hevy`, which imports `training`, and `training`.
`users` and `admin` are one layer and stand in one box.

```mermaid
flowchart TB
  subgraph E["entrypoints"]
    direction LR
    eapi["api"] ~~~ eworker["worker"] ~~~ ebot["bot"] ~~~ edemo["demo"] ~~~ ecli["cli"]
  end
  subgraph M["modules"]
    notifications --> chat
    chat --> proposals
    proposals --> stats
    ua["users · admin"]
    stats --> ua
    ua --> apple_health & coach & checkin & nutrition & sync & hevy
    apple_health --> body
    coach & checkin & nutrition --> training
    training --> body
    training & nutrition & sync --> activities
    hevy <--> training
    sync -. "tables" .-> hevy
    body --> auth
    activities --> strava
    sync --> strava
    strava --> auth
    hevy --> auth
    apple_health --> auth
  end
  subgraph I["integrations"]
    direction LR
    istrava["strava"] ~~~ ihevy["hevy"] ~~~ itelegram["telegram"] ~~~ ianthropic["anthropic"] ~~~ ioff["openfoodfacts"]
    iresilience["resilience (retry, breaker)"]
    istrava & ihevy --> iresilience
  end
  C["core"]
  E --> M --> I --> C
  O["ops (stdlib only)"]
```

## 30. Sequence — sign-up with an invite, then login through the BFF (P8.1, P8.7, ADR 0034)

The owner hands out the invite; nothing is mailed. The browser never sees the API token: the BFF
seals it into the httpOnly `ts_session` cookie.

```mermaid
sequenceDiagram
    autonumber
    actor O as Owner (Mac shell)
    actor U as New user (browser)
    participant CLI as cli invite create
    participant BFF as Web BFF (/api/auth/*)
    participant API as trainsync API
    participant R as Redis (limits)
    participant DB as PostgreSQL

    O->>CLI: invite create --note "Ayşe"
    CLI->>DB: INSERT invites (code_hash, expires_at = now + INVITE_TTL_DAYS)
    CLI-->>O: code + DASHBOARD_PUBLIC_URL/register?invite=CODE
    O-->>U: sends the link
    U->>BFF: POST /api/auth/register {email, password, invite_code} (same Origin)
    BFF->>API: POST /v1/auth/register
    API->>R: registrations per address < REGISTER_MAX_PER_HOUR?
    alt REGISTRATION_MODE=closed
        API-->>BFF: 403
    else invite missing, used or expired
        API-->>BFF: 400
    else email taken
        API-->>BFF: 409
    else ok
        API->>DB: BEGIN, INSERT users (argon2id hash, role user), mark invite used, COMMIT
        API-->>BFF: 201 me
        BFF->>API: POST /v1/auth/login {email, password}
        API->>R: failures for this email / address under LOGIN_MAX_FAILURES*?
        API->>DB: verify argon2id, INSERT sessions (SHA-256 of a random 32-byte token)
        API-->>BFF: {token, expires_at, user}
        BFF->>BFF: seal token (AES-256-GCM, DASHBOARD_SESSION_SECRET)
        BFF-->>U: 303 → next, Set-Cookie ts_session (httpOnly, Secure, SameSite=Lax) + ts_csrf
    end

    Note over U,API: Later requests
    U->>BFF: GET a page (ts_session)
    BFF->>API: GET /v1/... + Authorization: Bearer token
    API->>DB: session by token hash: not revoked, not expired, slide expires_at (at most every SESSION_TOUCH_INTERVAL_S, capped at SESSION_MAX_AGE_DAYS)
    alt valid
        API-->>BFF: the user's data only
    else revoked or expired
        API-->>BFF: 401
        BFF-->>U: clear ts_session, 307 → /login
    end
```

## 31. Sequence — linking a Telegram chat with /link (P8.4, ADR 0036)

One bot serves every account. The bot never touches the database; it acts as the linked user
with its service key and `X-Acting-User`, a header the public gateway strips.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant BFF as Web BFF
    participant API as trainsync API
    participant R as Redis
    participant DB as PostgreSQL
    participant B as Bot
    participant TG as Telegram

    U->>BFF: "Link Telegram"
    BFF->>API: POST /v1/me/telegram/code + Bearer token
    API->>R: SET link code → user_id (TTL TELEGRAM_LINK_CODE_TTL_MINUTES)
    API-->>BFF: {code, command: "/link CODE", bot_url (with TELEGRAM_BOT_USERNAME)}
    BFF-->>U: shows the code
    U->>TG: /link CODE (to the bot)
    TG-->>B: getUpdates
    B->>API: GET /v1/telegram/chats/{chat_id} + service key
    API-->>B: 404 chat not linked
    B->>API: POST /v1/telegram/chats/{chat_id}/link {code} + service key
    API->>R: GET + DELETE code (single use)
    alt unknown, used or expired code
        API-->>B: 400
        B-->>TG: "invalid or expired code"
    else ok
        API->>DB: upsert telegram_chats (chat_id → user_id, the user's previous chat unlinked)
        API-->>B: {chat_id, user_id, display_name, settings}
        B->>B: cache chat → user (BOT_CHAT_CACHE_S)
        B-->>TG: "linked" in the user's language
    end

    Note over U,TG: Afterwards
    U->>TG: /week
    TG-->>B: getUpdates
    B->>API: GET /v1/stats/weekly + service key + X-Acting-User: user_id
    API-->>B: that user's weeks only
    B-->>TG: reply in the user's tone and language

    Note over B,TG: Any other chat that is not linked
    B-->>TG: one hint: link your account at DASHBOARD_PUBLIC_URL (nothing else runs)
```

## 32. Sequence — progress summary with the versioned cache (P8.10, ADR 0038)

Short windows are computed every time; windows of `STATS_CACHE_MIN_DAYS` or more go through
Redis. Any write to a table the statistics read bumps the version, so the next request builds a
new key; the old entry is never read again and expires after `STATS_CACHE_TTL_S`.

```mermaid
sequenceDiagram
    autonumber
    participant C as Client (BFF, bot, curl)
    participant API as trainsync API
    participant DB as PostgreSQL
    participant R as Redis

    C->>API: GET /v1/stats/summary?period=12m
    API->>API: resolve period → local days in the user's zone, previous period
    alt window < STATS_CACHE_MIN_DAYS
        API->>DB: one aggregate query per block (bounds = UTC instants of local midnights)
        DB-->>API: sums, counts, e1RM maxima grouped by local day
    else long window
        API->>DB: SELECT version FROM user_data_versions WHERE user_id = :me
        DB-->>API: version
        API->>R: GET stats:{user}:{version}:summary:{hash of params}
        alt hit
            R-->>API: cached JSON
        else miss (or Redis down: computed, not stored)
            API->>DB: one aggregate query per block, current and previous period
            DB-->>API: rows
            API->>API: shape blocks, change and change_pct
            API->>R: SET key JSON EX STATS_CACHE_TTL_S
        end
    end
    API-->>C: 200 totals + endurance, strength, consistency, nutrition, body

    Note over DB: later: any INSERT / UPDATE / DELETE on a versioned table<br/>(API, bot, sync worker, demo seed, psql)
    DB->>DB: trigger bump_user_data_version → version + 1
```

## 33. Sequence — Monday progress digest (P8.11, ADR 0038)

The 1st of the month works the same way with `stats_digest_month` and last month, without the trend
and the goals. `/progress` makes the same message in the bot for this week up to today, from the routes
of the API (P9.9, ADR 0048).

```mermaid
sequenceDiagram
    autonumber
    participant Cron as worker cron digest_tick (every 5 min)
    participant DB as PostgreSQL
    participant S as what the API answers with<br/>(stats, body, goals)
    participant TG as Telegram

    Cron->>DB: recipients: users with a linked chat and their settings
    loop each recipient, in the user's time zone
        alt digests off (no bot token, STATS_DIGEST_ENABLED=false, stats_digest_enabled=false)
            Cron-->>Cron: skip
        else not Monday, or before STATS_DIGEST_TIME local
            Cron-->>Cron: nothing due
        else quiet hours
            Cron-->>Cron: hold until they end (same local day)
        else due
            Cron->>DB: claim (user_id, stats_digest_week, first day of last week) — ON CONFLICT DO NOTHING
            alt already claimed
                Cron-->>Cron: sent before, nothing
            else claimed
                Cron->>S: summary of last_week as the user
                S->>DB: aggregate queries (local days)
                S-->>Cron: StatsSummary
                alt nothing trained, logged or checked in
                    Cron-->>Cron: keep the claim, send nothing
                else
                    Cron->>S: the trend weight, and the progress of each active goal,<br/>as of today (P9.9)
                    S->>DB: weights, goals, each goal's series
                    S-->>Cron: TrendOut, GoalProgressOut
                    Cron->>Cron: training and the verdict in the user's tone,<br/>then scale, food and goals, the same in every tone
                    Cron->>DB: the user's chat as it is now (P9.9)
                    Cron->>TG: sendMessage to that chat
                    Note over Cron,DB: no chat any more → release the claim, send nothing<br/>definite failure → release the claim, next tick retries,<br/>unknown outcome → keep it
                end
            end
        end
    end
```

## 34. Layers — web app and allowed imports (P8.12, ADR 0039)

ESLint (`web/eslint.config.mjs`) enforces it in `make web-verify`, like import-linter does for the
backend (ADR 0033). `app/` routes stay thin; `i18n/` and `styles/` are leaves.

```mermaid
flowchart TB
  app["app/ — routes, layouts, route handlers (BFF)"]
  features["features/&lt;domain&gt; — components, loaders, client calls, hooks<br/>activities · admin · auth · checkins · legal · nutrition · onboarding<br/>progress · settings · shell · sync · today · training"]
  subgraph leaves["shared layers"]
    direction LR
    lib["lib/ — upstream, api, session, csrf,<br/>preferences, theme, format"]
    ui["components/ui/ — Radix / vaul primitives"]
    i18n["i18n/ — config, request,<br/>messages/{en,tr}/&lt;namespace&gt;.json"]
  end
  styles["styles/ — tokens.css, globals.css"]
  app --> features
  app --> lib & ui & i18n
  features --> lib & ui & i18n
  lib --> i18n
  ui --> lib
  ui -. "token utilities" .-> styles
```

`lib/` may not import `app`, `features` or `components`; `components/ui/` may not import `app` or
`features`; `features/` may not import `app`; `i18n/` imports nothing from the app.

## 35. Sequence — first render in the user's language (P8.12, ADR 0039)

The language and time zone are user settings, not part of the URL. The BFF caches them in two
cookies so no render has to ask the API first; a change in Me or onboarding goes through the BFF,
which refreshes the cookie from the API's answer.

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant L as /api/auth/login (BFF)
    participant API as trainsync API
    participant P as proxy.ts
    participant R as i18n/request.ts (next-intl)
    participant RSC as Page (server components)

    U->>L: POST {email, password, next}
    L->>API: POST /v1/auth/login
    API-->>L: {token, expires_at, user}
    par lib/preferences.ts with the new token
        L->>API: GET /v1/me/settings
        API-->>L: {lang: "tr", ...}
    and
        L->>API: GET /v1/me
        API-->>L: {timezone: "Europe/Istanbul", ...}
    end
    L-->>U: 303 → next, Set-Cookie ts_session (sealed), lang=tr, tz=Europe/Istanbul
    U->>P: GET next (cookies)
    P->>RSC: session opens → render
    RSC->>R: getRequestConfig()
    alt lang cookie is en or tr
        R-->>RSC: locale from the cookie
    else no or unknown cookie
        R-->>RSC: first supported Accept-Language, else en
    end
    R-->>RSC: timeZone from tz (else UTC), messages/<locale>/*.json
    RSC-->>U: HTML in Turkish, dates and numbers in Europe/Istanbul, theme from the theme cookie

    Note over U,API: Later: the user switches the language in Me
    U->>P: PATCH /api/ts/v1/me/settings {lang: "en"} (CSRF)
    P->>API: via BFF + Bearer token
    API-->>U: settings JSON, the BFF sets lang=en from it
    U->>RSC: router refresh → next render in English
```

## 36. Sequence — Hevy first import and incremental sync (P9.14)

One user's jobs, as flow 1d of [architecture.md](architecture.md) has them (ADR 0040). Every call
goes through `HevyAccess` and the Hevy client, behind the budget all users share; no session is
open while Hevy answers. Each event is applied in its own transaction, the user's connection held
first, so one user's Hevy writers take turns.

```mermaid
sequenceDiagram
    autonumber
    participant Q as Redis (arq)
    participant W as Worker
    participant DB as PostgreSQL
    participant H as Hevy API (shared budget, breaker)

    Note over Q,W: queued at connect (5b): hevy_backfill, job id hevy-backfill:{user_id}
    Q->>W: hevy_backfill(user_id)
    W->>DB: backfill_started_at = now (the first time only), read backfill_cursor
    loop from the page after the cursor, at most HEVY_BACKFILL_PAGES_PER_JOB pages a run
        W->>H: GET /v1/workouts/events?since=epoch&page=n (low priority)
        H-->>W: events newest first, page_count
        loop each event, oldest first, one transaction each
            W->>DB: lock my connection (FOR NO KEY UPDATE), my programs (FOR KEY SHARE, P9.17), then the workout row
            W->>DB: upsert workout, sets and raw copy where a value differs, or delete
            W->>DB: a workout from a pushed routine gets its program day once (P9.17, diagram 39)
            W->>DB: an update also relinks the workout to its Strava strength twin (P9.15, diagram 37)
        end
        opt a set without a link
            W->>Q: enqueue hevy_sync_templates 15 minutes late (it queues the re-projection that repairs it)
        end
        W->>DB: backfill_cursor = {page, page_count}, never back
    end
    alt page = page_count
        W->>DB: backfill_finished_at, events_since = backfill_started_at
        W->>Q: enqueue hevy_push_routines while my push is on (P9.17, diagram 39)
    else page cap reached
        W->>Q: Retry (1 s) under the same job id, behind the jobs queued meanwhile
    end

    loop every minute: cron schedule_hevy_sync
        W->>DB: active connections whose user_id mod HEVY_SYNC_INTERVAL_MINUTES is this slot
        W->>Q: enqueue hevy_sync(user_id), job id hevy-sync:{user_id}
    end
    Q->>W: hevy_sync(user_id)
    alt first import not finished
        W->>Q: enqueue hevy_backfill → import_pending, nothing read
    else
        loop every page up to page_count
            W->>H: GET /v1/workouts/events?since=events_since - HEVY_EVENTS_OVERLAP_MINUTES (high priority)
            H-->>W: events newest first
        end
        W->>DB: apply every event read, oldest first, one transaction each (as above)
        opt a workout it inserted that ended less than HEVY_SUMMARY_MAX_AGE_MINUTES before the run
            W->>Q: enqueue notify_hevy_workout(workout_id), job id notify-hevy:{workout_id} (P9.15)
        end
        W->>DB: events_since = the start of the run (never back), last_synced_at = now
        opt the applies wrote, and my push is on
            W->>Q: enqueue hevy_push_routines (P9.17, diagram 39)
        end
    end
    Note over W,H: 429, budget closed, breaker open → Retry until the window or the breaker opens, outage → Retry after 60 s.<br/>Key refused (401) → connection invalid, the job paused. Worker killed → the job runs again after the stored page.<br/>Any other error ends the job and arq does not try it again: the next sync queues the import again, a sync runs at its next slot.
```

## 37. Sequence — Hevy webhook, summary and the Strava twin (P9.15)

One user's webhook, as flow 1e of [architecture.md](architecture.md) has it (ADR 0040). The
user sets the webhook up on Hevy's site with the two values trainsync answers once. The intake
only validates, stores and queues; the worker fetches the workout with the user's key and
applies it as the sync does (diagram 36). When the incremental sync brings a new workout
instead, it queues the same summary (diagram 36), and the claim sends it once.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant H as Hevy (site and API)
    participant API as API
    participant DB as PostgreSQL
    participant Q as Redis (arq)
    participant W as Worker: process_webhook_event
    participant N as Worker: notify_hevy_workout
    participant T as Notifier (TelegramNotifier)

    U->>API: POST /v1/me/hevy/webhook-secret (signed in)
    API->>DB: hevy_api_keys.webhook_secret_hash = sha256(new secret), the one before stops
    API-->>U: 201 {url: PUBLIC_API_BASE_URL/webhooks/hevy, authorization: Bearer secret}, shown once
    U->>H: paste both into the webhook form
    Note over U,H: later a workout is saved in Hevy
    H->>API: POST /webhooks/hevy, Authorization: Bearer secret, {"workoutId": "…"}
    API->>DB: user by sha256(secret), connection not disconnecting
    alt no, unknown, replaced or removed secret
        API-->>H: 401 unauthorized, nothing stored
    else body over 1 KiB or no workoutId string
        API-->>H: 400 invalid_webhook
    else
        API->>DB: INSERT webhook_events (source hevy, dedup sha256(hevy:user:workout)) ON CONFLICT DO NOTHING
        opt new row
            API->>Q: enqueue process_webhook_event(id), job id webhook:{id}
        end
        API-->>H: 200 queued or duplicate
    end

    Q->>W: process_webhook_event(id)
    W->>DB: claim the event, source hevy → handle_webhook_event (injected by the worker)
    W->>DB: last_webhook_at = received_at (never back)
    W->>H: GET /v1/workouts/{id} with the user's key (HevyAccess, high priority)
    alt Hevy off, key refused, connection not active
        W->>DB: processed, ignored (the sync imports it once a key works)
    else Hevy 404 (not this user's workout, or gone)
        W->>DB: processed, not_found, nothing written
    else 429, budget closed, breaker open
        W->>DB: pending, arq Retry when the window or the breaker opens
    else outage or any other error
        W->>DB: failed (retry cron with backoff, dead letter after 8 attempts)
    else the workout
        W->>DB: lock my connection, my programs, then the workout: apply, relink the nearest Strava strength twin
        opt the apply inserted the workout
            W->>Q: enqueue notify_hevy_workout(workout_id), job id notify-hevy:{workout_id}
        end
        opt applied, and my push is on
            W->>Q: enqueue hevy_push_routines (P9.17, diagram 39)
        end
        W->>DB: processed, applied or unchanged
    end

    Q->>N: notify_hevy_workout(workout_id)
    alt no linked chat, or the workout gone
        N-->>N: disabled or skipped
    else
        N->>DB: INSERT notifications (user_id, hevy_workout, workout_id) ON CONFLICT DO NOTHING, COMMIT
        alt already claimed
            N-->>N: duplicate: send nothing
        else claimed
            N->>T: header, the /done summary and records, in the user's language and tone
        end
    end

    Note over W,N: Strava second: sync upserts a WeightTraining, Workout or Crossfit activity and queues<br/>hevy_match_activities by name, which links it under the same locks.<br/>notify_new_activity skips an activity a Hevy workout stands for (linked, diagram 12).
```

## 38. Sequence — Hevy body measurements (P9.16)

One user's body read, as flow 1f of [architecture.md](architecture.md) has it (ADR 0040, "Body
measurements"). Every call goes through `HevyAccess` and the Hevy client at low priority, behind
the budget all users share; no session is open while Hevy answers. The write is one transaction
that holds the user's connection first, so one user's Hevy writers take turns and a disconnect
waits for it. Nothing is written to Hevy.

```mermaid
sequenceDiagram
    autonumber
    participant Q as Redis (arq)
    participant W as Worker: hevy_sync_body
    participant DB as PostgreSQL
    participant H as Hevy API (shared budget, breaker)

    Note over Q,W: queued at connect (5b) and by the cron schedule_hevy_body (hourly at :23, user_id mod 24 = hour)<br/>job id hevy-body:{user_id}, no kept result
    Q->>W: hevy_sync_body(user_id)
    W->>DB: read my connection, none or disconnecting → skipped, no call
    W->>H: GET /v1/body_measurements?page=1 (low priority)
    H-->>W: up to 10 entries, page_count
    alt body_synced_at is null, or the dates of page 1 do not fall strictly
        loop pages 2 to page_count, at most 1000
            W->>H: GET /v1/body_measurements?page=n (low priority)
        end
    else page 1 newest first
        loop pages 2 to HEVY_BODY_PAGES, at most page_count
            W->>H: GET /v1/body_measurements?page=n (low priority)
        end
    end
    W->>W: weight_kg, fat_percent, lean_mass_kg per date, a null or a value that cannot be stored is no value
    W->>DB: BEGIN, lock my connection (FOR NO KEY UPDATE), disconnecting → skipped, then read my zone
    W->>DB: upsert one row per date and kind at 12:00 local (source hevy) where value or time differs
    W->>DB: delete my Hevy rows that the read lacks, within what it read
    W->>DB: body_synced_at = now, COMMIT
    Note over W,H: 429, budget closed, breaker open → Retry until the window or the breaker opens, outage → Retry after 60 s, nothing written.<br/>Hevy off, key refused, connection not active → paused. Any other error ends the job, the next day's run reads again.
```

## 39. Sequence — Hevy routine push (P9.17)

One user's push, as flow 1g of [architecture.md](architecture.md) has it (ADR 0040, "Routine
push"). The one job that writes to Hevy. Every call goes through `HevyAccess` and the Hevy client
at low priority, behind the budget all users share; no session is open while Hevy answers. Each
write is a short transaction that holds the user's connection first, so one user's Hevy writers
take turns. A create's marker commits before the call and its id right after it, so a create is
made once. Nothing is deleted at Hevy.

```mermaid
sequenceDiagram
    autonumber
    participant T as Triggers
    participant Q as Redis (arq)
    participant W as Worker: hevy_push_routines
    participant DB as PostgreSQL
    participant H as Hevy API (shared budget, breaker)

    Note over T,Q: training, while HEVY_ENABLED: an activation, a new version of the active program, a finish<br/>proposals, while HEVY_ENABLED (P9.5): an approval or applied minor changes of the active program<br/>Hevy side, while my push is on: a sync or webhook apply that wrote, the finished first import,<br/>a re-projection that changed, PUT /v1/me/hevy, PATCH /v1/me/hevy true, the cron schedule_hevy_routines (:53)
    T->>Q: enqueue hevy_push_routines(user_id), job id hevy-push:{user_id}, no kept result
    Q->>W: hevy_push_routines(user_id)
    W->>DB: read, no lock: connection, data version, switch, the active program's days with suggestions and templates, my rows, language
    alt Hevy off or connection not active
        W-->>Q: paused, nothing written
    else no connection, or disconnecting
        W-->>Q: skipped, nothing written
    end
    W->>DB: lock my connection, delete my rows of days outside the active program (their routines stay in Hevy)
    alt switch off
        W-->>Q: off, nothing sent
    end
    W->>DB: lock my connection, my programs (FOR KEY SHARE), a row for each day without one, the current version on every row
    opt no folder yet
        opt a folder create's marker is set
            W->>H: GET /v1/routine_folders, every page once, take the folder that create made
        end
        W->>DB: lock my connection, switch still on, log folder_create under Hevy's limit, set the marker, COMMIT
        W->>H: POST /v1/routine_folders (the program's name)
        W->>DB: lock my connection, store the folder id, clear the marker
    end
    loop each day in place order whose hash changed (its payload and the templates of the exercises it leaves out)
        opt an exercise without a template
            W->>H: GET /v1/exercise_templates once, take my unlinked custom template of that name, else POST /v1/exercise_templates
            W->>DB: lock my connection, link it as pushed
        end
        opt a routine create's marker is set
            W->>H: GET /v1/routines, every page once, take the routine that create made
        end
        W->>DB: lock my connection, switch still on, log routine_create or routine_update under Hevy's limit, set a create's marker, COMMIT
        alt no routine yet
            W->>H: POST /v1/routines (title, folder, note, sets with rep ranges and suggested weights)
        else
            W->>H: PUT /v1/routines/{routine_id}, the whole routine
        end
        W->>DB: lock my connection, store the id, hash, version and pushed_at, clear the marker
    end
    opt this run stored a routine id that earlier Hevy workouts name
        W->>DB: re-project them, each with my connection, my programs, then the workout: it gets its day once
    end
    W->>DB: read my data version again
    alt it moved during the run
        W-->>Q: Retry in 5 s (rerun)
    else
        W-->>Q: pushed, or unchanged (nothing written at Hevy)
    end
    Note over W,H: Over Hevy's limit of a kind (40 routine creates, 20 updates, 20 folder creates per 5 minutes) → Retry until the oldest write leaves the window.<br/>429, budget closed, breaker open → Retry until the window or the breaker opens, outage or an unreadable create answer → Retry after 60 s, the marker kept.<br/>Hevy 404 to an update → the routine is made again. A refused routine keeps its hash and hevy_refused, a refused template leaves its exercise out and stays in the day's hash: neither is sent again until the day changes.
```

## 40. State — Hevy connection (P9.12, ADR 0040)

```mermaid
stateDiagram-v2
    [*] --> active : PUT /v1/me/hevy, Hevy accepts the key (201)
    active --> active : PUT with a new key of the same Hevy account (200)
    active --> invalid : Hevy answers 401 to a job's call, last_error invalid_key
    invalid --> active : PUT with a key Hevy accepts (200)
    active --> disconnecting : DELETE /v1/me/hevy or DELETE /v1/me, the key deleted at once
    invalid --> disconnecting : DELETE /v1/me/hevy or DELETE /v1/me, the key deleted at once
    disconnecting --> disconnecting : PUT answers 409 hevy_disconnecting, DELETE answers 202 again
    disconnecting --> [*] : hevy_disconnect deletes the connection and the Hevy rows, or the purge
```

A key Hevy refuses at `PUT` stores nothing and changes no state (`422 invalid_key`), and a key of
another Hevy account answers `409` (`hevy_account_taken`, `hevy_account_differs`). Only an `active`
connection is called (`HevyAccess`, flow 1b, step 5). While `HEVY_ENABLED` is false no route
reaches a connection (404) and no job calls Hevy; the disconnect job, the re-projection and the
Strava match still run, and a stored key stays until Hevy is on again or the account is deleted
(`docs/operations.md`, "Hevy").

## 41. Sequence — weekly reviews, a draft, and approval of a proposal (P9.5 to P9.7, ADR 0045 to ADR 0047)

One user's Sunday evening and what they do with it, as flows 7g and 7h of
[architecture.md](architecture.md) have it. One cron queues two reviews, each a job of its own: of the
active program (the first picture) and of the calorie and protein targets (the second). The third
picture is a draft, which the user asks for on any day (flow 7i). The rules are
pure functions over one read; every transaction that writes proposals and a program locks the program
row first. How a review's proposal reaches the user's chat and is decided there: diagram 43.

```mermaid
sequenceDiagram
    autonumber
    participant C as Worker: cron schedule_program_reviews (:37)
    participant Q as Redis (arq)
    participant W as Worker: review_program
    participant DB as PostgreSQL
    participant A as API: /v1/proposals
    actor U as User (any API client)

    C->>DB: users due for either review, with their time zones
    loop each whose local time is Sunday 20:00 or later
        opt an active program, or a pending proposal for one
            C->>Q: enqueue review_program(user_id, that Sunday),<br/>job id proposals-review:{user_id}, no kept result
        end
        opt a nutrition profile and a weight goal,<br/>or a pending proposal of targets
            C->>Q: enqueue review_nutrition(user_id, that Sunday),<br/>job id nutrition-review:{user_id}: the second picture
        end
    end
    Q->>W: review_program(user_id, review_date)
    W->>DB: my pending program proposals of earlier days become expired, COMMIT
    W->>DB: read, no lock: the active program and its versions, workouts and check-ins of 28 local days,<br/>goals, trend weight, the rules' proposals of this Sunday and of the three reviews before
    alt no active program
        W-->>Q: no_program
    else the rules have a proposal of this Sunday for it
        W-->>Q: already_reviewed
    else no rule fires
        W-->>Q: nothing, the next hour looks again
    else rules fire
        W->>DB: lock the program row (FOR UPDATE)
        alt another version, deleted, or not active any more
            W-->>Q: Retry in 5 s, nothing written
        else as it was read
            opt a draft waits for the program (P9.7)
                W->>DB: the draft becomes expired
            end
            opt my auto_apply_minor is on and every change of a firing is minor
                W->>DB: an applied proposal of these firings
            end
            opt something is left to ask
                W->>DB: one pending proposal, on the version after the applied changes
            end
            W->>DB: the applied changes, if any, as one engine version, COMMIT
            opt a version was written, while HEVY_ENABLED
                W->>Q: enqueue hevy_push_routines(user_id)
            end
            W-->>Q: proposed, or applied when nothing waits
        end
    end
    U->>A: GET /v1/proposals?status=pending
    A-->>U: changes with their reasons,<br/>stale once the program has another version
    alt approve all, or the changes named by index
        U->>A: POST /v1/proposals/{id}/approve
        A->>DB: lock the program row, then the proposal row
        alt decided before
            A-->>U: 409 proposal_decided
        else the program has another version
            A-->>U: 409 proposal_stale
        else
            A->>DB: one engine version (llm for a draft) with exactly<br/>these changes, the proposal approved, COMMIT
            opt the program is active, while HEVY_ENABLED
                A->>Q: enqueue hevy_push_routines(user_id)
            end
            A-->>U: 200, applied_version
        end
    else reject
        U->>A: POST /v1/proposals/{id}/reject, an optional note
        A->>DB: lock the proposal row alone, rejected, COMMIT
        A-->>U: 200, the program unchanged
    end
```

The same evening, the same user's calorie and protein targets, as flow 7h has them. The targets go
into the nutrition profile, which has no versions: the proposal keeps the old ones.

```mermaid
sequenceDiagram
    autonumber
    participant Q as Redis (arq)
    participant W as Worker: review_nutrition
    participant DB as PostgreSQL
    participant A as API: /v1/proposals
    actor U as User (any API client)

    Q->>W: review_nutrition(user_id, review_date)
    W->>DB: BEGIN, the user's row held (FOR KEY SHARE),<br/>then the profile locked (FOR UPDATE)
    W->>DB: the user's pending nutrition proposals<br/>of earlier Sundays become expired
    alt a nutrition proposal of this Sunday is there
        W-->>Q: already_reviewed
    else
        W->>DB: read: weight goal, weights, 42 days of food log up to<br/>Saturday, the answers to the two reviews before
        alt no profile, no weight goal or no estimate
            W-->>Q: no_profile, no_goal or insufficient_data
        else the rule finds nothing to ask
            W-->>Q: nothing, without saying why
        else a target within the limits
            W->>DB: one pending proposal: calories, protein or both
            W-->>Q: proposed
        end
    end
    Note over W,DB: one COMMIT in every case: what expired stays expired
    U->>A: GET /v1/proposals?status=pending
    A-->>U: each target before and after, the reasons with<br/>their numbers, stale or not
    alt approve both, or one by its index
        U->>A: POST /v1/proposals/{id}/approve
        A->>DB: hold the user's row, lock the profile, then the proposal
        alt decided before
            A-->>U: 409 proposal_decided
        else a target, the goal or the profile changed,<br/>or it is eight days old
            A-->>U: 409 proposal_stale
        else
            A->>DB: the chosen targets into the profile,<br/>the proposal approved, COMMIT
            A-->>U: 200, the old targets stay in the proposal
        end
    else reject
        U->>A: POST /v1/proposals/{id}/reject,<br/>an optional note
        A->>DB: lock the proposal row alone, rejected, COMMIT
        A-->>U: 200, no target changed
    end
```

The limits hold for the estimate, not for the person: what they do not catch is in flow 7h, "What the
limits do not hold".

A draft (P9.7), as flow 7i has it: the user asks for changes in their own words while the feature is on.
Nothing is held while the language model answers, so what the changes were judged against is looked at
again before they are stored.

```mermaid
sequenceDiagram
    autonumber
    actor U as User (any API client)
    participant A as API: /v1/proposals
    participant R as Redis
    participant DB as PostgreSQL
    participant M as Anthropic Messages API

    U->>A: POST /v1/proposals/draft, the wish
    alt the feature is off
        A-->>U: 404 llm_disabled
    else the word lists find pain or distress in the wish
        A-->>U: 422 mentions_pain or mentions_distress,<br/>nothing sent, nothing logged
    end
    A->>DB: read, no lock: what a weekly review reads,<br/>as of today, then the session is closed
    opt no active program, or a proposal waits for it
        A-->>U: 404 no active program or 409 proposal_pending
    end
    A->>R: count one more for my local day
    opt above the daily limit, and not the owner
        A-->>U: 429 llm_daily_limit
    end
    A->>M: the plan and the wish: no weight, no food,<br/>no name I gave, no date
    alt no usable answer within 25 s
        A-->>U: 503 llm_timeout, llm_unavailable or llm_no_answer
    else typed changes
        M-->>A: sets, reps, rests, other exercises, each at a place
        Note over A: the rules judge each change,<br/>together with those that stand
        alt nothing stands
            A-->>U: 200, no proposal, a code for each change left out
        else
            A->>DB: hold my row, lock the program
            alt the program moved, or a proposal waits by now
                A-->>U: 409 program_changed or proposal_pending
            else as it was read
                A->>DB: one pending proposal, source llm, COMMIT
                A-->>U: 200, the proposal and what was left out
            end
        end
    end
    Note over U,DB: approved or rejected as in the first picture,<br/>as a version with change_source llm
```

An explanation of a program's proposal takes the same way without the last transaction: read, count,
ask, then check the text's length, its numbers and the guard rails, and answer it or `503
llm_no_answer`. One of calorie and protein targets is a fixed text, without a call and without a count.

## 42. State — proposal (P9.5 to P9.7, ADR 0045 to ADR 0047)

```mermaid
stateDiagram-v2
    [*] --> pending : a weekly review, changes that wait for the user
    [*] --> pending : a draft the user asked a language model for (P9.7)
    [*] --> applied : the review of a program, minor changes of a user with auto_apply_minor on
    pending --> approved : POST approve, all changes or a selection, as one engine or llm version or as targets
    pending --> rejected : POST reject, an optional note
    pending --> expired : the review of its kind on a later Sunday, a draft also when a review of its program proposes or applies anything
    approved --> [*]
    rejected --> [*]
    expired --> [*]
    applied --> [*]
```

A decided proposal never changes again (`409 proposal_decided`). A proposal of calorie and protein
targets is never `applied`: the table refuses it. Nor is a draft, which code and tests hold and no check
of the table. `stale` is no state: it is computed on every read of
a pending proposal. An approval refuses a stale one (`409 proposal_stale`), a rejection still takes it,
and the next review expires it. A program's is stale once the program has another version. One of
targets is stale once a target it replaces, the weight goal or the profile behind its reasons changed,
once the user could get none any more, and from the eighth day after its Sunday on (flow 7h). A deleted
program or account takes its proposals with it.

## 43. Sequence — a proposal in the chat (P9.9, ADR 0048)

The reviews of diagram 41 tell nobody: a cron of the worker looks for what they wrote. First the message,
then a press of its buttons, then the one that asks for an explanation, as flow 7g of
[architecture.md](architecture.md) has them.

```mermaid
sequenceDiagram
    autonumber
    participant W as Worker: cron proposal_tick (every 5 min)
    participant DB as PostgreSQL
    participant TG as Telegram

    W->>DB: users with a linked chat and their settings
    loop each user with the digests on, in their time zone
        W->>DB: the rules' proposals of today's or yesterday's review,<br/>pending or applied, without a claim
        loop each that the API would not call stale
            alt quiet hours
                W-->>W: hold it until they end
            else
                W->>W: the message: why, what changes, the buttons
                W->>DB: claim (user_id, proposal, its id),<br/>the user's chat as it is now, COMMIT
                alt already claimed, or no chat any more (then without a claim)
                    W-->>W: send nothing
                else claimed
                    W->>TG: sendMessage to that chat
                    Note over W,DB: definite failure → release the claim,<br/>the next tick tries again<br/>unknown outcome → keep it
                end
            end
        end
    end
```

Minor changes that the review applied come without the two buttons. From the second day after its
review on, a proposal is not announced any more.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant TG as Telegram
    participant B as Bot
    participant A as API
    participant DB as PostgreSQL

    U->>TG: presses Approve or Reject
    TG-->>B: getUpdates: pr:{id}:a or pr:{id}:r
    B->>A: whose chat is it now?<br/>GET /v1/telegram/chats/{chat_id}
    alt nobody's
        B-->>TG: the link hint as a toast
    else not reached
        B-->>TG: "API is down", the buttons stay
    else a user's
        B->>A: POST /v1/proposals/{id}/approve or reject<br/>as that user
        A->>DB: decides once (diagram 41)
        alt 200
            A-->>B: approved or rejected
            B-->>TG: the buttons go, "Approved" or "Rejected"
        else 409 proposal_decided
            A-->>B: refused
            B->>A: GET /v1/proposals/{id}
            A-->>B: approved, rejected or expired
            B-->>TG: the buttons go, what it is by now
        else 409 proposal_stale, 422, 400 or 404
            A-->>B: refused
            B-->>TG: the buttons go, why nothing changed
        else not reached, or an error of the API
            B-->>TG: "API is down", the buttons stay
        end
    end
```

A second tap, an update that Telegram delivers again, and a press after a decision elsewhere end in
`409 proposal_decided`: nothing changes, and the user hears what is true.

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant TG as Telegram
    participant B as Bot: its loop
    participant T as Bot: a task beside it
    participant R as Redis
    participant A as API

    U->>TG: presses Explain
    TG-->>B: getUpdates: pr:{id}:e
    B->>A: whose chat is it now?
    B->>R: claim bot:explained:{user}:{id}<br/>for 60 s, if it is not there
    alt it is there
        B-->>TG: "Asked already" as a toast
    else claimed
        B-->>TG: "Asking for an explanation" as a toast
        B-)T: start, as this user
        Note over B: handles everybody's next update
        T->>A: POST /v1/proposals/{id}/explanation<br/>as that user, 30 s at most
        Note over A: asks the model (flow 7i)
        alt 200
            A-->>T: the text
            T->>A: whose chat is it now?
            T-->>TG: the text
            T->>R: keep the key for 8 days
        else refused
            A-->>T: 429, 503 or 404 with a code
            T->>R: delete the key
            T->>A: whose chat is it now?
            T-->>TG: why there is none
        end
    end
```

A chat that is not that user's any more gets nothing. Whenever no text was sent the key goes, also where
Telegram did not take it and where the bot stops: then the next press asks again.

The path from the scale to the program goes through four sections: a weighing reaches the table (44), the
weekly reviews read it with everything else and propose (41), a proposal waits, is decided or expires (42), and
the chat shows it with its buttons (43).

## 44. Sequence — from the scale to the table, Apple Health (P9.2, ADR 0049)

A weighing on its way into `body_measurements`, as flow 1h of [architecture.md](architecture.md) has it.
First what happens on the iPhone: nobody has tried it with the user's own phone yet (owner checks 55 to 67
in [operations.md](operations.md#owner-checks)), and the guide is
[apple-health-shortcut.md](apple-health-shortcut.md).

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant X as Xiaomi Home
    participant H as Apple Health
    participant S as Shortcut
    participant API as trainsync API

    Note over S,API: built once by the user, with the address and<br/>the Authorization value that<br/>POST /v1/me/apple-health/token showed once
    U->>X: steps on the scale (S400), the app reads it
    X->>H: weight and body fat, if the user allowed it
    U->>S: opens the chosen app
    S->>H: Find Health Samples: 14 days of samples, 3 of a day's totals
    Note over H,S: a locked phone, or a block that finds nothing:<br/>the run ends here, most likely without a request
    H-->>S: samples, steps and active energy as one value per day
    S->>API: POST /v1/health/ingest, one line of text per sample
    API-->>S: what came of each line (the picture below)
```

Then the request, in the API process alone.

```mermaid
sequenceDiagram
    autonumber
    participant S as Shortcut
    participant API as trainsync API
    participant DB as PostgreSQL

    S->>API: POST /v1/health/ingest,<br/>Authorization: Bearer health token
    API->>DB: whose token has this SHA-256?<br/>(no account marked deleted)
    alt nobody's
        API-->>S: 401, the body is not read
    else
        Note over API: counts the requests of<br/>this clock hour in Redis,<br/>by user
        alt more than 60
            API-->>S: 429 with Retry-After, nothing stored
        else
            S->>API: the body, no transaction open
            Note over API: reads each line:<br/>kind, value, unit,<br/>start date, source
            alt nothing usable
                API->>DB: last_request_at alone
                API-->>S: 400 (another form), 413 (too much)<br/>or 422 (no usable line)
            else
                API->>DB: BEGIN, the token's row again,<br/>FOR NO KEY UPDATE
                Note over API,DB: replaced or removed meanwhile → 401,<br/>nothing stored
                API->>DB: the user's row, FOR NO KEY UPDATE (P9.3)
                API->>DB: body_measurements: insert, or nothing<br/>(sample key, source apple_health)
                API->>DB: daily_totals: the higher total of a day stays
                API->>DB: last_request_at, last_data_at, COMMIT
                API-->>S: 200: inserted, updated, duplicate,<br/>ignored, refused, problems
            end
        end
    end
```

Two requests of one user take turns on the token's row; a new token, its removal and the deletion of the
account wait for the one that is being stored. Since P9.3 a request then takes the user's row, which every
batch of an import of the export file takes first, so the two take turns as well (diagram 45). An error of
the database is a `503` with nothing stored: the next run sends the same days again.

## 45. Sequence — an Apple Health export from the computer to the tables (P9.3, ADR 0050)

An export of the Health app on its way into `body_measurements` and `daily_totals`, as flow 1i of
[architecture.md](architecture.md) has it. The sender is the web's page on `/me/health` (P9.20), which opens,
cancels and asks for a new token through the web's BFF and sends the pieces from the browser, or `curl` by the
guide [apple-health-import.md](apple-health-import.md); nobody has sent a real export through the real
server yet (owner checks 68 to 75 in [operations.md](operations.md#owner-checks)). First the upload:

```mermaid
sequenceDiagram
    autonumber
    actor U as User (curl, or the web's page)
    participant API as trainsync API
    participant F as volume health-imports
    participant DB as PostgreSQL
    participant R as Redis (arq)

    U->>API: POST /v1/me/apple-health/imports {"size"},<br/>signed in
    API->>DB: one import that has not ended, three opens in 24 h,<br/>the files of every user's open imports
    API->>F: room for the file and 256 MiB beside it?
    API->>DB: health_imports: uploading,<br/>the SHA-256 of a new token
    API->>F: the import's directory, an empty upload.zip
    API-->>U: 201 once: upload_url, Bearer token,<br/>piece_bytes, expires_at
    loop each piece of up to 8 MiB
        U->>API: PUT /v1/health/imports/{id}/pieces/{received},<br/>Bearer import token
        API->>DB: whose import has this token and this id?<br/>(no transaction kept open)
        alt sent before, or at another byte
            API-->>U: 200 with the state, or 409 with received
        else
            API->>F: write at the offset<br/>as it comes, fsync
            API->>DB: BEGIN, the import's row by the same token,<br/>received + the piece's bytes, COMMIT
            API-->>U: 200 with the new received
        end
    end
    Note over U,API: after a break: GET /v1/health/imports/{id}<br/>answers received, and the sender goes on from there
    API->>DB: with the last piece: queued, uploaded_at
    API->>R: enqueue health_import_read,<br/>job id health_import:{id}
```

Then the read, in the worker:

```mermaid
sequenceDiagram
    autonumber
    participant R as Redis (arq)
    participant W as worker
    participant T as reading thread
    participant F as volume health-imports
    participant DB as PostgreSQL

    R->>W: health_import_read(id)
    W->>DB: claim, under the import's row:<br/>reading, one more attempt (the fourth fails it)
    W->>T: read the file (asyncio.to_thread)
    par the read
        T->>F: upload.zip: the main XML by its start,<br/>pyexpat, every bound counted on what was read
        T->>F: staging.sqlite: samples, records of totals<br/>without their repeats
    and every 2 s
        W->>DB: read_bytes, heartbeat_at<br/>(an import that ended meanwhile stops the read)
    end
    T-->>W: what was read, or the file's fault
    loop batches of 1,000 rows: the samples, then the totals of a file read to its end
        W->>DB: BEGIN, the user's row, the import's row,<br/>insert or nothing / the larger total stays,<br/>the counts, COMMIT
    end
    W->>DB: done, or failed with its code, the token gone
    W->>F: remove the import's directory
```

The Shortcut's ingest takes the user's row after its token's (diagram 44), so a request and a batch take turns.
A worker stopped or killed during the read claims the import again and reads the file from its start; every
write can be repeated. The sweep, every ten minutes, ends an upload 24 hours after its open, fails a read
whose heartbeat stopped 35 minutes before, queues again an import that has waited 5 minutes for its read,
deletes a row 30 days after its import ended, and removes the directory of an import that has ended, and
one of no import at all once it is 10 minutes old.
