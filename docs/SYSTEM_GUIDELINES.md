# Hello Guys — System Architecture & Engineering Guidelines

Canonical engineering guide for humans and AI assistants working in `Hello-Guys`.
Every feature, bugfix, background task, UI page, or new app must follow these boundaries, reuse `core` primitives instead of duplicating logic, and update this document when system architecture changes.

---

## 1. Repository & Runtime Layout

```text
Hello-Guys/
├── AGENTS.md                  # Always-on AI instructions (auto-loaded from repo root)
├── run-ubuntu.sh              # Pure POSIX sh runner (dash-compatible) using uv & .venv
├── run.sh                     # Standard local runner
├── docker-compose.yml         # Container orchestration
├── start_mlx_stt.sh           # Optional speech-to-text service script
├── pyproject.toml             # uv / Python dependencies & tooling config
├── docs/
│   └── SYSTEM_GUIDELINES.md   # THIS FILE — canonical architecture & reuse reference
└── backend/
    ├── manage.py
    ├── config/                # Root URLs, HubPortalView (/), settings (base/local/production/test)
    ├── core/                  # Cross-cutting platform primitives, RBAC, jobs, health, audit
    ├── crm/                   # Customers, deals/opportunities, CRM emails, meetings
    ├── cms/                   # Headless Website CMS Studio (blogs, projects, sections)
    ├── pms/                   # Internal Project Management (projects, tasks, milestones, hours)
    ├── meta_connector/        # Channels: Meta (WhatsApp, Instagram, Messenger) + providers (Telegram), messaging, accounts
    ├── hello_guy_ai/          # AI threads, voice calls, analytics, triggers, Dramatiq worker/scheduler
    ├── google_workspace/      # Google OAuth, Calendar, Drive & Gmail workspace (do NOT name `google`)
    └── templates/             # Shared shell (`base.html`, `portal.html`) & `components/*`
```

### Standard Verification Commands

Run from `/home/sanskar/Desktop/Learning/Hello-Guys/backend` using the project virtualenv (`../.venv/bin/...`):

```bash
cd backend

# Django system checks & unapplied-migration guard
../.venv/bin/python manage.py check
../.venv/bin/python manage.py makemigrations --check --dry-run

# Full test suite
../.venv/bin/pytest -q

# Local Ubuntu startup (POSIX sh + uv)
cd .. && sh run-ubuntu.sh          # flags: --web-only | --sync | --skip-redis
```

> **Note**: Keep `run-ubuntu.sh` pure POSIX `sh` (`dash`-compatible — avoid bashisms like `[[ ]]`, arrays, `source`, or `function` keyword).

---

## 2. App-Wise Boundaries & Segregation Rules

### App Inventory (`config/urls.py`)

| App | Route Prefix | Responsibility | App Shell Template |
| :--- | :--- | :--- | :--- |
| `config` | `/` | `HubPortalView` (app launcher), root URLconf, environment settings | `templates/portal.html` |
| `core` | `/today/`, `/core/`, `/search/`, `/notifications/`, `/follow-ups/` (To-Do), `/reminders/` | Platform infrastructure: RBAC, crypto, audit logs, workspace briefs & plans, notifications, follow-ups, CSV streaming, background job monitoring, scheduler registry, health checks, user role management | `core/base.html` |
| `crm` | `/crm/` | Customers, opportunities/deals, CRM-linked emails, meetings | `crm/base.html` |
| `cms` | `/cms/`, `/api/cms/` | Website blogs, projects, sections (studio UI + headless API) | `cms/base.html` |
| `pms` | `/pms/` | Projects, task trees, milestones (`Milestone`), time logs (`TimeLog`), task dependencies, Kanban board (`/pms/<id>/board/`), project health | `pms/base.html` |
| `meta_connector` ("Channels" in the UI) | `/channels/` (old `/meta/` links redirect), `/api/meta/` (webhooks, unchanged) | WhatsApp, Instagram, Messenger (Meta webhooks) and non-Meta channels via `meta_connector/providers/` (Telegram; webhooks at `/api/meta/hooks/<platform>/<account id>/`), contacts, messages, Auto-DM (inside each Instagram account page), Verify connection | `dashboard/base.html` |
| `creative_studio` | `/creative-studio/` | Creative Studio: brief → AI script (editable) → kinetic typography video (Remotion; voiceover by Chatterbox in a cloned voice, or Edge TTS), poster carousel (same Remotion look, stills), or a content pack (one script → long video + short + carousel, HyperFrames, `creative_studio/explainer/`). Jobs on Dramatiq queue `creative_studio`; files served by `creative_studio:file` (not public media) | `creative_studio/base.html` |
| `conversations` | `/inbox/`, `/ai/website-chat/<id>/`, `/chats/<id>/` | One Inbox for every channel (website chat + all DM channels), live website chat, universal "open this chat" link | `core/base.html` (Inbox) |
| `hello_guy_ai` | mounted from `hello_guy_ai.urls` | AI threads, prompts, triggers, analytics, voice calls, Dramatiq actors & scheduler command | `hello_guy_ai/templates/hello_guy_ai/base.html` |
| `google_workspace` | `/google/` | Google OAuth, `GoogleAccount`, `GoogleFile`, `/google/emails/`, `/google/calendar/`, Drive sync (`google_sync`) | `google_workspace/base.html` |

### Non-Negotiable Architecture Rules

1. **Never shadow PyPI packages**: Never name a Django app `google` (it shadows Google's `google.*` namespace packages such as `google-auth` / `google-api-python-client`). Google integration lives exclusively in `google_workspace`.
2. **Strict app navigation isolation**:
   - Every app extends its own `<app>/base.html` (which extends `templates/base.html`).
   - Links inside an app's sidebar must stay within that app's routes. For example, clicking Emails or Calendar inside `/google/` must route to `/google/emails/` or `/google/calendar/` — **never** redirect the user unexpectedly into `/crm/`.
3. **No horizontal cross-app coupling for platform concerns**:
   - Cross-cutting features (auth roles, encryption, notifications, follow-ups, audit logs, CSV export, job logs, health checks) belong in `core`, **not** duplicated inside domain apps.
   - Import roles and encryption directly from `core.roles` / `core.crypto` (the old `meta_connector.roles` and `hello_guy_ai.crypto` shims were removed).
4. **Data-safe model moves**: When relocating models between apps, use Django `SeparateDatabaseAndState` (see `crm/migrations/0010_move_google_models_to_google_workspace.py` + `google_workspace/migrations/0001_initial.py`) so database tables/rows are preserved cleanly.

---

## 3. Mandatory `core` Reuse Catalog

Before writing any helper, mixin, decorator, or model, check whether `core` already implements it.

### 3.1 Role-Based Access Control (`core.roles`)

- **Roles & hierarchy**: `ADMIN`, `AGENT`, `VIEWER`, `ROLES`, `LEVEL`
- **Functions**:
  - `get_role(user)` — returns normalized user role
  - `has_role(user, minimum: str) -> bool` — checks minimum role level
  - `set_role(user, role: str) -> None` — assigns role cleanly
  - `team() -> QuerySet[User]` — active team members queryset
  - `notify_team(title, body="", url="") -> None` — notifies team via `core.notifications`
- **View / DRF Mixins**:
  - `RoleRequiredMixin`: set `role = VIEWER` (read/GET) and `edit_role = AGENT` (mutating requests) on CBVs
  - `HasRole`: DRF permission class

### 3.2 Field Encryption (`core.crypto`)

- `encrypt(value: str) -> str`
- `decrypt(value: str) -> str`
- Backed by `settings.FIELD_ENCRYPTION_KEY`. Always use these for stored API keys, OAuth tokens, or secrets; never instantiate custom Fernet wrappers per app.

### 3.3 Input Safety & POST Action Dispatch (`core.safety`)

- `safe_url(url, default="") -> str` — validates safe URLs (blocks `javascript:` / unsafe schemes)
- `safe_next(request, fallback) -> str` — validates `?next=` redirect targets against open redirects
- `redirect_next(request, default)` — safe redirect helper
- `int_or(value, default=0) -> int` — defensive integer parsing
- `json_body(request) -> dict` — defensive JSON request body parser
- `ActionsMixin`: for HTML CBVs handling multiple POST actions on one page (`POST action=<name>` dispatches automatically to `post_<name>()`, converting hyphens to underscores; provides `action_exceptions`, `handle_action_error`, `rerender(**forms)`).

### 3.4 Notifications (`core.notifications`)

- Models: `core.models.GlobalNotification`
- Helpers:
  - `notify(user, title, *, body="", url="", category="system", level="info", metadata=None) -> GlobalNotification`
  - `notify_many(users, title, *, body="", url="", category="system", level="info", metadata=None) -> list[GlobalNotification]` (alias: `notify_users`)
  - `notify_staff(title, *, body="", url="", category="system", level="info", metadata=None) -> list[GlobalNotification]`
  - `notifications_for(user, *, unread_only=False, category=None, limit=30)`
  - `unread_count(user) -> int`
  - `mark_read(user, ids=None) -> int`
- Signal: `global_notification_created`
- Global bell icon in `templates/base.html` already polls `/notifications/unread-count/` and `/notifications/` — emit notifications through `core.notifications` instead of creating app-local alert models.

### 3.5 Follow-Ups & Reminders (`core.follow_ups`)

- Models: `core.models.FollowUpChannel`, `core.models.FollowUp`
- Helpers:
  - `DEFAULT_CHANNELS`, `ensure_default_channels()`
  - `get_or_create_channel(name, *, icon="fa-solid fa-bolt", color="indigo", user=None)`
  - `schedule_follow_up(*, title, due_at, channel=None, note="", priority="normal", assigned_to=None, created_by=None, customer=None, opportunity=None, related_label="", related_url="", entity_type="", entity_id="", notify_now=True)`
  - `complete_follow_up(follow_up, user=None)`
  - `snooze_follow_up(follow_up, hours=24, due_at=None)`
  - `cancel_follow_up(follow_up)`
  - `notify_due_follow_ups(user=None) -> int`
  - `visible_followups(user)`, `followup_analytics(user, days=14)`
- To-Do fields on `FollowUp`: `kind` (todo, follow_up, call, meeting, payment), `source` (manual, ai, trigger), `remind_before_minutes`, `recurrence` ("", daily, weekdays, weekly, monthly). `FollowUp` is the single personal work item; do not add another to-do model.
- More helpers: `update_follow_up(fu, **changes)`, `delete_follow_up(fu)`, `next_occurrence(due_at, recurrence)` (completing a repeating item creates the next one), `parse_quick_todo(text)` (LLM with a local fallback that understands "tomorrow 3pm", "kal 3 baje"), `REMIND_OPTIONS`.
- My Day page: `/today/` (`core:today`), one-line add: `POST /today/quick-add/` (`core:quick-todo`).
- AI Tools (`core.ai_tools`): `@tool create_follow_up` (marks items `source=ai`), `list_follow_ups`, `send_global_notification`.

### 3.6 Audit Logging (`core.audit`)

- Model: `core.models.AuditLog` (UI at `/core/audit/`)
- Helper:
  - `log_event(request_or_user=None, *, app="core", action, target_label, target_url="", metadata=None) -> AuditLog | None`
- Call `log_event(...)` on meaningful create/update/delete, credential connection, role change, bulk action, or manual job trigger.

### 3.7 Workspace Briefs & Action Plans (`core.briefs` & `core.models.Brief` / `BriefCategory`)

- Models: `core.models.Brief`, `core.models.BriefCategory` (UI at `/core/briefs/`, `/core/briefs/categories/`, `/core/briefs/<id>/`, `POST /core/briefs/generate/` -> `core:brief-generate`).
- Customizable Categories: Users can create/manage any category via UI or `get_or_create_category(name)` (defaults seeded via `ensure_default_categories()`, never hardcoded-only).
- Universal 1-call creator (`core.briefs`):
  - `create_brief(title, *, category="General", source="manual", app_scope="core", target=None, summary="", key_points=None, next_plan=None, notes="", metrics=None, notify_users=False, ...)`
  - `briefs_for(obj, limit=5)`, `toggle_plan_step(brief, index)`, `convert_step_to_followup(brief, index, *, user)`
  - Domain helpers: `create_meeting_prep`, `create_customer_brief`, `create_opportunity_brief`, `create_project_brief`, `create_daily_workspace_brief`, `prune_old_briefs(days=90)`
  - Auto-hooks: `crm/signals.py` automatically creates a Meeting Prep brief on new `crm.Meeting` and a Customer Onboarding brief on new `crm.Customer`.
- Template tag & partial (`core/templatetags/core_briefs.py`):
  - `{% load core_briefs %}` -> `{% briefs_card obj button_label="Generate Brief" %}` (`templates/components/_briefs_card.html`).
- AI Tools (`core.ai_tools`):
  - `@tool save_brief(...)` and `@tool list_briefs(...)` (mounted on staff assistants `SalesAssistant`, `OpsAnalystAssistant`, `HelloGuyAssistant`; scheduled triggers auto-archive final output in `hello_guy_ai/services/triggers.py` if `save_brief` was not explicitly called).

### 3.8 Safe Streaming CSV Exports (`core.mixins`)

- `safe_csv_cell(value) -> str` — neutralizes spreadsheet formula injection (`=`, `+`, `-`, `@`, etc.)
- `csv_response(filename, headers, rows) -> StreamingHttpResponse` — streams rows without loading entire datasets into RAM.
- Always use `csv_response(...)` for CSV downloads; pair with `.iterator()` on querysets.

### 3.9 Background Jobs, Schedulers & Health (`core.jobs`)

- Model: `core.models.JobRunLog` (UI at `/core/jobs/`, `/core/schedulers/`, `/core/health/`)
- Queue list: `KNOWN_QUEUES` (`hello_guy_ai_chat`, `hello_guy_ai_triggers`, `hello_guy_ai_ingest`, `meta_webhooks`)
- Functions & Middleware:
  - `CoreJobMiddleware`, `install_dramatiq_middleware(broker=None)` — auto-tracks Dramatiq actor execution into `JobRunLog`
  - `touch_heartbeat(name, ttl_seconds=120)` / `get_heartbeat(name, client=None)` — Redis TTL heartbeats for worker & scheduler liveness
  - `record_job_run(job_name, queue, fn, *, detail="")` — wraps non-actor scheduled tasks and records duration/status/errors in `JobRunLog`
  - `fail_stale_job_logs(max_age_minutes=60)` — marks stuck `"running"` logs as failed if a worker crashed
  - `prune_old_job_logs(days=14)` — prevents unbounded `JobRunLog` growth
  - `inspect_queues()` — inspects Redis queue depths for `KNOWN_QUEUES`
  - `scheduled_jobs_status()` / `run_scheduled_job(key, *, request_or_user=None)` — unified status & safe manual trigger for scheduled jobs
  - `system_health_snapshot()` — aggregates DB, Redis, worker/scheduler heartbeats, queue depth, and disk/system checks

### 3.10 Customer Memory (`crm.facts`, `crm.models.CustomerFact`)

- `CustomerFact`: a talking point on a customer (`kind`: risk, delay, no_reply, payment, sentiment, opportunity, promise, preference, note; `importance` 1-3). Facts with a `key` are rule-made and kept in sync; facts without one come from people or AI.
- `refresh_facts(customer)` adds, updates and resolves rule facts: follow-ups with no reply, late project tasks/milestones, open pipeline, stale deals (14 days), unpaid payments, upset last email. `refresh_all_facts()` runs daily. `talking_points(customer)`, `add_fact(customer, text, kind=, importance=, user=, by_ai=)`.
- Shown as "Talking points" on the customer page (`crm/_talking_points.html`) and included in meeting prep briefs.
- AI tools (`crm.ai_tools`): `get_talking_points`, `remember_customer_fact`, `customers_needing_attention`.

### 3.11 Chat Channels (`meta_connector.providers`)

- After "a message arrived", every channel shares one path: `message_received` signal → AI auto-reply / approval queue / team hand-off → Inbox → CRM links. `send_message(contact, text)` works for every channel.
- Every platform is a `Channel` in `meta_connector.providers.CHANNELS` (label, icon, colour, text limit, reply window); the pages, filters, reply box and AI reply length read it from there. Non-Meta channels are providers: `meta_connector/providers/<name>.py` implementing the `ChannelProvider` protocol (`authentic`, `handle_update`, `send_text`, `verify`, `setup`, optional `describe` for the webhook log), one `Channel(..., provider=...)` line and a `PlatformAccount.PLATFORM_CHOICES` entry. Telegram is the reference implementation; step by step in `meta_connector/providers/README.md`. `tests/test_channels.py` fails when a provider misses a piece.
- `TokenService.verify(account)` powers the "Verify connection" button (Meta: token + live ID check; providers: their `verify`).

### 3.12 Agents (`/ai/agents/`)

- Each assistant is shown as a team member: role, tools, recurring jobs (scheduled `Trigger`s), 7-day runs and failures. `SUGGESTED_JOBS` in `hello_guy_ai/console_views.py` gives one-click recurring jobs (follow-up sweep, project watch). Jobs are ordinary Triggers, editable at `/ai/triggers/?edit=<id>`.

### 3.14 AI Settings (`/ai/settings/`, `hello_guy_ai.models.AIConfig` / `AgentProfile`)

- `AIConfig.get_solo()`: language voices (`voice_for("en"|"hi"|"gu")`), speech-to-text (`effective_stt()`), calling/LiveKit (`effective_livekit()`). Blank fields fall back to the environment, then local defaults. Secrets are stored with `core.crypto`.
- `AgentProfile`: per assistant voice, accent, meeting role, `in_meeting`, and an `llm` override (wins over the class's `llm`). Read by `services/meeting.py` and `AIAssistant.to_spec`.
- `hello_guy_ai.services.voice.VOICE_CHOICES` is the one voice list for every picker; `language_voices()` loads defaults (sync only: async code such as the LiveKit worker loads it once and passes `voices=`).
- `LLMModel.Kind.IMAGE`: the default image model gives Creative Studio images an AI background.
- `hello_guy_ai.services.agents.complete_json(prompt, timeout=, temperature=)`: one call to the default chat model that must answer JSON. Use it instead of hand-rolling litellm calls.

### 3.15 Creative Studio rendering

- `creative_studio/script.py` (`write_script`, `clean_script`), `creative_studio/render.py` (`render_image`, `render_video`, `render_pack`), `creative_studio/tasks.py` (`run_script`, `run_render` + actors on queue `creative_studio`).
- Videos: the Remotion project is `remotion/` at the repo root (one composition, `Kinetic`, in `remotion/src/kinetic/`, ported from YTStudio's renderer). `settings.STUDIO_REMOTION_DIR` points at it (Docker: `/app/remotion`). Local setup: `cd remotion && npm ci`. Preview with `npm run studio`; typecheck with `npm run typecheck`.
- **Kinetic pipeline** (`render.render_video`): voiceover → word times → storyboard → timeline → Remotion (silent H.264) → ffmpeg mix (voice + ducked music + sfx, -14 LUFS, `kinetic/mux.py`). Every spoken word appears on screen when it is said, so the script's `voiceover` IS the on-screen text. Script shape: `scenes[{beat|type, voiceover, screen?}]`, `style` kinetic/editorial; `story`, `story_for`, `story_screens`, `voice_used` are kept from the last render (`script.VIDEO_STATE`) and re-planned only when the words or screenshots change.
- **Storyboard** (`kinetic/storyboard.py` + `storyboard.md`): the LLM returns only a design per scene (sentences, bg, layout, emphasis words, a sticker or one visual: checklist, list, chat, typing, messages, number, compare, note, product screen). Python writes the lines from the exact words (`to_story`), repairs bad sentence groups, drops step tags where no steps are counted, and puts every uploaded screenshot on the scene that says it. `kinetic/plan.py` (`from_sentences`, `plan`) validates and times it; when the LLM fails the plan is rule-based (`auto_story`). After editing `kinetic/schema.py` or `theme.py` regenerate the TypeScript: `python -c 'from creative_studio.kinetic import codegen; codegen.write()'`.
- **Voice** (`creative_studio/narrator.py`): `narrate()` speaks sentence by sentence and returns units with heard word times (faster-whisper, `STUDIO_WHISPER_MODEL`, cached under `HF_HOME`). Chatterbox runs on the Mac's GPU: `tools/chatterbox.sh` (server `tools/chatterbox_server.py`, `STUDIO_CHATTERBOX_URL`, Docker: `http://host.docker.internal:8765`; `run.sh` starts it when its venv exists). Each sentence is judged against what was heard: babble after it is cut, a wrong take is said again. `StudioVoice` = "My voices" (`/creative-studio/voices/`, a 10-30 s recording with consent, converted to 24 kHz mono by `media.voice_sample`); `CreativeAsset.voice` = "" (default voice) / `clone:<id>` / `chatterbox` / an Edge voice id. Chatterbox voices fall back to Edge when the server is off or for Gujarati.
- **Stickers, textures, sfx**: `remotion/public/{stickers,textures,sfx,fonts}` (Fluent 3D emoji, MIT; `plan.STICKER_HINTS` maps words to stickers). Each render copies `remotion/public` into a temp job folder (Remotion's `--public-dir`) with the staged screenshots and logo.
- Workers must load `creative_studio.tasks`: `dramatiq hello_guy_ai.tasks.worker creative_studio.tasks`.
- **Fonts** (OFL): `remotion/public/fonts`. Videos and posters use Inter Tight, Bebas Neue, Playfair Display, Source Serif 4 (`kinetic/fonts.ts`); content packs bundle Inter Tight, Instrument Serif, JetBrains Mono and Noto Devanagari in `creative_studio/explainer/fonts`.
- **Images are poster carousels** drawn by the same Remotion renderer (`render._poster_story`): one scene per slide (cover with "swipe →", "02 / 08" counters, highlighter / highlight box on *starred* words, a big sticker and outline keyword, stat slides count up, the CTA as a red button), stills taken by `remotion/stills.mjs` from one bundle. Output is one PNG or a ZIP of PNGs; `creative_studio:slide` serves a slide. `script.normalized()` upgrades older single-image scripts.
- **Content packs** (`kind=pack`, `render.render_pack`, `creative_studio/explainer/`): one script of beats `{say, title, visual{type, lines}, short, mood}` becomes a long video (16:9, every beat), a short (9:16, beats marked short) and a 4:5 carousel (cover, "STEP 0x" slides, closing slide), each switched on with `make_long` / `make_short` / `make_images`, look `theme` light/dark. One HTML/GSAP component library (`runtime.js`, `style.css`) draws all three; visuals are plain lines parsed by `explainer.parse_visual` (terminal, checklist, flow, grid, table, messages, device, screens, …). Outputs: `output` (long), `short_output`, `images_output` (ZIP); `creative_studio:file?part=long|short|images`.
- Kinds: `pack` (content pack), `video` (kinetic short, 40-50 s, beats hook/tension/turn/proof/cta), `product` (SaaS product video, kinetic: hook/problem/feature/stat/quote/cta, real screenshots in app windows), `image`. (The PDF kind was removed.)
- **Skills** (`creative_studio/skills/<kind>.md`, Claude Code `SKILL.md` style with frontmatter): the playbook injected into every script/rework prompt via `script.skill_for(kind)`. Admins override them on `/creative-studio/skills/` (`StudioSkill`); deleting the override restores the file.
- **Pictures**: `media.image_slots(asset)` lists what each asset can use (product: a screenshot per feature scene's `screen` + logo; video: optional logo for the end screen; image: photo + logo; pack: a screenshot per device/screens beat + logo). Uploads go through `media.check_image` (Pillow verify, PNG/JPG/WebP, 8 MB). Autopilot product videos stop as Draft and notify until recommended screenshots are added (`tasks.missing_pictures`).
- **Sound**: `sounds.builtin_sound("whoosh"|"click"|"music")`: whoosh and click are generated with ffmpeg once (MEDIA_ROOT); the built-in music bed is the bundled `creative_studio/music/speed-returns.mp3` (an ffmpeg beat if the file is missing). `MusicTrack` is the uploaded music library (one default); `CreativeAsset.music` = auto / none / builtin / track id. Uploaded tracks are levelled to -23 LUFS, then `kinetic/mux.py` ducks them under the voice (sidechain) and adds pops, whooshes and clicks on stickers, scene changes and taps.
- Research → ideas → review: `research.py` (Google News RSS, YouTube Data API with the key from AI Settings, own CMS/CRM data), `ContentIdea`, `tasks.approve_idea` / `request_rework`, daily job `content_research`. Statuses: draft → queued (only once a job is sent) → scripting → rendering → done/failed; `CreativeAsset.stuck` flags a job no worker will finish (never sent, or past its time limit) and the page offers Queue again; `review` = pending/approved/rework.

### 3.13 Scheduled job: `customer_memory`

- Daily from 08:00 (before the 09:00 brief) in `hello_guy_scheduler`: `core.jobs.run_customer_memory()` = `crm.facts.refresh_all_facts()` + `pms.services.notify_project_delays()`. Listed on `/core/schedulers/` and runnable by hand.

---

## 4. Background Workers, Performance & Resource Hygiene

Follow these engineering rules to avoid deadlocks, CPU spikes, socket exhaustion, and RAM leaks:

1. **Dramatiq & Scheduler Registration**:
   - Wire `install_dramatiq_middleware()` on any worker/broker entrypoint (already wired in `hello_guy_ai/tasks/actors.py`).
   - Add new periodic jobs to the scheduler registry in `core/jobs.py` (`scheduled_jobs_status` / `run_scheduled_job`) and run them via `record_job_run(...)` so `/core/schedulers/` and `/core/jobs/` reflect every recurring job accurately.
   - Always run `fail_stale_job_logs()` and `prune_old_job_logs()` in periodic maintenance.
2. **Redis Connection Hygiene**:
   - Never open raw `redis.Redis.from_url(...)` repeatedly inside hot loops or request views without closing or using a shared pool (`core/jobs.py` manages shared pooling).
3. **Database Connection & Lock Discipline**:
   - Long-running worker loops and background threads must close stale Django DB connections (`close_old_connections()`).
   - Under SQLite WAL (`config/settings/local.py`), never hold a write transaction open across slow external network calls (Meta Graph API, Google APIs, LLM calls). Perform external I/O first, then commit small atomic DB updates.
4. **Memory & Query Efficiency**:
   - Portal views (`HubPortalView`) and header context processors must remain lightweight (`.count()` / `.aggregate()`, never `len(queryset)` or N+1 loops).
   - Export/sync jobs must iterate with `.iterator()` / `.only()` / `.values_list()` rather than materializing full ORM model lists in RAM.

---

## 5. Frontend & UI Design System

All HTML views share a cohesive design system rooted in `backend/templates/`:

### Base Templates & Partials

- `templates/base.html` — Global chrome: top bar (`Hub | Core | CRM | CMS | Projects | Meta | AI | Google`), `Quick Search` (`⌘K` -> `/search/`), Notification Bell, module-specific `Quick Add` (`{% block quick_add_label %}` & `{% block quick_add_items %}` overridden in every `<app>/base.html` to match that module's sidebar tables), Floating AI Chat.
- `templates/portal.html` — Minimal flat app launcher (`Good morning/afternoon/evening, <Full Name>` + role pill + boxless app icons without cards or rounded borders). Preserve this clean aesthetic on `/`.
- `templates/components/_theme_head.html` — CSS tokens (`--bg`, `--surface`, `--subtle`, `--line`, `--ink`, `--muted`, `--accent`) and utility classes (`.card`, `.btn`, `.btn-primary`, `.btn-ghost`, `.btn-sm`, `.pill`, `.caps`, `.table-head`, `.cell`).
- `templates/components/_fields.html` — Consistent form field rendering.
- `templates/components/_toasts.html` — Django messages toast notifications.
- `templates/components/_pagination.html` — Shared pagination bar (`page_obj`).
- `templates/components/_empty_state.html` — Shared empty state card.
- `templates/components/_page_header.html` — Title, subtitle, primary action (hidden when `can_edit` is false).
- `templates/components/_delete_button.html` — The one delete control: POST `action=delete` (or `action=`), native `confirm()` naming the object, optional `field`/`value` for child rows.
- `templates/components/_stat_card.html` — KPI card with optional delta vs last period.
- `templates/components/_chart.html` — The only chart system: Chart.js 4.4.1 (loaded once, pinned), theme-token colours. Pass `chart = {"type": "bar|line|doughnut", "labels": [...], "datasets": [{"label", "data", "color"?}], "stacked"?}` built in the view or service, never in the template.

### Standard actions (every page)

- Every model a user manages gets Create, Edit and Delete in the UI. Show a button only to roles the server accepts (`can_edit`, `is_admin`); the server checks again.
- Delete always confirms with the object's name. Rule-made or history records (system activities, auto facts) are resolved or deactivated, not deleted.

### Standard List View Structure

All domain list pages across `core`, `crm`, `cms`, `pms`, `meta_connector`, `hello_guy_ai`, and `google_workspace` should follow this exact structure:

```html
<!-- 1. Page Header -->
<header class="flex flex-wrap items-center justify-between gap-4">
  <div>
    <h1 class="text-[26px] font-display font-bold tracking-tight">Section Title</h1>
    <p class="text-sm text-muted">Short description.</p>
  </div>
  <a href="..." class="btn btn-primary btn-sm">+ Primary Action</a>
</header>

<!-- 2. Search & Filter Bar -->
<form method="get" class="card p-3 flex flex-wrap items-center justify-between gap-3" role="search">
  <div class="relative flex-1 min-w-[220px]">
    <input type="search" name="q" value="{{ q }}" class="h-9 pl-9 ..." placeholder="Search..." />
  </div>
  <!-- Optional <select> filters + Apply button -->
</form>

<!-- 3. Table Card -->
<section class="card overflow-hidden">
  <div class="px-5 py-3.5 border-b border-line flex items-center justify-between">
    <h2 class="text-sm font-semibold">Items</h2>
    <span class="pill">{{ page_obj.paginator.count|intcomma }} total</span>
  </div>
  <!-- Table using .table-head and .cell px-5 -->
  {% include "components/_pagination.html" %}
  <!-- Or {% include "components/_empty_state.html" %} when empty -->
</section>
```

---

## 6. Protocol for Adding New Modules & Updating Guidelines

Whenever a feature introduces structural changes, **complete this checklist before finishing your task**:

1. **New Django App**:
   - Verify package name does not collide with any dependency (especially `google`).
   - Add dedicated `<app>/base.html` extending `templates/base.html` with self-contained sidebar links.
   - Wire into `config/settings/base.py` (`INSTALLED_APPS`), `config/urls.py`, `templates/base.html` (header tab if workspace-facing), and `config/views.py` (`HubPortalView`).
   - Enforce `RoleRequiredMixin` / `HasRole` from `core.roles` and emit `core.audit.log_event(...)` on mutations.
2. **New Core Utility / Model / Mixin**:
   - Place shared logic inside `backend/core/`.
   - Write targeted unit tests in `core/test_core_platform.py` (or a focused module test).
   - Add the new symbol/signature to **Section 3** of `docs/SYSTEM_GUIDELINES.md`.
3. **New Background Actor or Scheduled Job**:
   - Ensure broker middleware `install_dramatiq_middleware()` covers the actor's queue (`KNOWN_QUEUES` in `core/jobs.py` if adding a queue).
   - Register any periodic job in `core/jobs.py` (`scheduled_jobs_status` / `run_scheduled_job`) wrapped with `record_job_run(...)`.
   - Document the new queue or scheduled job in `docs/SYSTEM_GUIDELINES.md`.
4. **Keep AI Rules Synchronized**:
   - Update `docs/SYSTEM_GUIDELINES.md` in the same change set whenever any app route, `core` API, queue, or convention changes.
   - Update `AGENTS.md` at the repo root if an always-on rule, app inventory row, or primary verification command changes.
