# Hello Guys — Redesign & Improvement Prompt

> Paste this whole file into your coding agent. Work phase by phase; finish, migrate and test each phase before starting the next.

---

## 0. Role & rules

You are a senior Django engineer redesigning **Hello Guys**, an internal "AI-run company" workspace (Django 5 + DRF, server-rendered templates with Tailwind, Dramatiq + Redis worker/scheduler, SQLite). Read `docs/SYSTEM_GUIDELINES.md`, `docs/CODEBASE_ANALYSIS.md`, `docs/WEBSITE_CHAT.md` and `AGENTS.md` first and follow them.

Design philosophy (like Paperclip-style "company of agents" open-source projects, but minimal):
- **Agents are employees.** Each agent has a role, a goal, tools, a schedule/trigger, and writes its output into the same records humans use (tasks, follow-ups, notes). No separate "AI-only" data.
- **One record, many views.** Customer is the centre. Everything (chats, opportunities, follow-ups, tasks, projects, meetings, emails) links back to the customer and shows up on their timeline.
- **Minimal, clean, powerful.** Reuse `core` primitives (`notify`, `log_event`, `create_follow_up`, `briefs`, `jobs`, roles/RBAC, `safe_url`, `encrypt`). No new dependencies unless unavoidable. Delete duplicated code when you merge things.
- Build the shared UI components and generic CRUD mixins from Phase 8 **first**, so every later phase uses them from the start.
- Every phase: data migration for existing rows (never drop user data), update tests, update `SYSTEM_GUIDELINES.md`.

---

## 1. What exists today (current state)

| App | What it does |
|---|---|
| `core` | `FollowUp` + `FollowUpChannel` (due_at, priority, status, assigned_to, customer, opportunity, entity_type/id), `GlobalNotification`, `AuditLog`, `JobRunLog`, `Brief` + `BriefCategory` (AI summaries with points/next_plan/metrics, generic target), roles/RBAC, jobs/health/scheduler pages, quick search |
| `crm` | `Customer`, `Opportunity`, `Activity`, `Meeting`, `MeetingTranscript`, `Proposal`, `PaymentMilestone`, `EmailMessage` (with sentiment), `Service`. AI: `SalesAssistant`, `SolutionEstimatorAssistant` + `crm/ai_tools.py` |
| `pms` | `Project` (status, owner, customer, opportunity, budget, members, dates) and `Task` (parent/is_group, status, priority, assignee, due_date as **date only**, expected/actual hours). AI: `OpsAnalystAssistant`, `ProjectPlannerAssistant` |
| `meta_connector` | `MetaConfig` (app secret, verify token), `PlatformAccount` (whatsapp/instagram/facebook only, encrypted token, `ai_auto_reply`, `ai_require_approval`, token_is_valid/expires/scopes), `Contact`, `Message`, `PendingAIReply` (approval queue), `WebhookLog`, `AutoDMRule`/`AutoDMLog` (Instagram comment → DM). `TokenService` has `inspect/prepare/apply/refresh/refresh_stale/alerts` |
| `conversations` | Website chat inbox (`WebsiteChatListView`, `/chats/<thread_id>/` opens any channel), human hand-off (`chat_needs_a_person`) |
| `hello_guy_ai` | Agent engine: `AIAssistant` classes, `Thread`/`Run`/`Message`, `LLMModel`, `KnowledgeBase`/`Document` (RAG), `AgentMemory`, `Trigger` (model created/updated/deleted or cron → agent prompt, condition via safe expression, `auto_approve`), `@tool` registry (orm, time, knowledge, live_chat `request_human`), public website-chat API, voice/LiveKit, Dramatiq worker |
| `cms` | Website content studio (blog, projects, FAQ, testimonials…) + `cms/ai_tools.py` |
| `google_workspace` | Google OAuth, Gmail, Drive, Calendar, `GoogleFile` linked to customer |

Known problems:
1. **Messaging is Meta-only.** `PlatformAccount`, `Contact`, `Message` and all URLs live under `meta_connector` / `/meta/…`. Adding Telegram or LinkedIn would mean hacking a Meta app. Website chat lives in a separate `conversations` app with its own inbox → two inboxes.
2. **No way to test a connected account.** There is no "Verify connection" button; token state is only refreshed in the background.
3. **Auto-DM is shown as a global menu** (`templates/dashboard/base.html` sidebar + `_activity_tabs.html`) and `InstagramOnlyMixin` redirects away when no Instagram account exists. Rules belong to one Instagram account but the UI does not show that.
4. **No personal To-Do / daily planner.** `FollowUp` is half a to-do already (due_at with time, assignee, priority) but PMS `Task` is separate and has date-only due dates. Nothing shows "what I must do today, at 3 PM".
5. **PMS is basic**: no milestones/board view, no time logging, no dependencies, no delay detection linked to the customer.
6. **Customer has no memory.** Facts from opportunities, unanswered follow-ups, delayed project tasks, chat sentiment are not collected into a customer-level "talking points" list for meetings.

---

## 2. Phase 1 — Meta account "Verify connection" (small, do first)

- Add `POST /meta/accounts/<pk>/verify/` (role: AGENT+) that calls `TokenService.refresh(account)` plus one live call per platform (WhatsApp: `GET /{phone_number_id}`, Instagram: `GET /{instagram_id}?fields=username`, Facebook: `GET /me`) and stores the result (`token_is_valid`, `token_error`, `token_checked_at`, scopes, expiry).
- Add a **"Verify connection"** button on the account detail page and in the accounts list in Settings. Show a clear result: ✅ connected (name/username, scopes, expiry) or ❌ with the redacted Meta error and what to fix (missing scope, expired token, wrong ID). Also a "Test webhook" hint showing the callback URL + verify token to copy.
- Reuse `_redact_secrets`; write an `AuditLog` entry. Tests: success, invalid token, network error (mock `_get`).

## 3. Phase 2 — Auto-DM belongs to the Instagram account

- Remove the global "Auto-DM Rules / Auto-DM Logs" sidebar links and the Auto-DM tabs from the global activity tabs.
- Show Auto-DM as a section/tab **inside each Instagram account page** (`/channels/accounts/<pk>/auto-dm/`), listing that account's rules + logs; create/edit rule there with `platform_account` fixed from the URL (never chosen from a global dropdown).
- Validate server-side that a rule can only be attached to an `instagram` account. Delete `InstagramOnlyMixin` redirects; non-Instagram accounts simply don't show the tab.
- Keep old URLs as redirects to the right account (or to the account list if more than one).

## 4. Phase 3 — Unified "Channels" inbox (Meta + Website + Telegram, LinkedIn-ready)

Goal: one inbox for every chat channel, where adding a new channel = one adapter file.

- Create app `channels` (or rename `meta_connector` → `channels` carefully with migrations; prefer a new app + data migration so nothing is lost).
- Models (generalise, don't duplicate):
  - `ChannelAccount` — `provider` (`whatsapp`, `instagram`, `facebook`, `telegram`, `website`, `linkedin`), display name, `credentials` (encrypted JSON via `core.crypto`), `config` JSON (phone_number_id, instagram_id, bot username…), `is_active`, `ai_auto_reply`, `ai_require_approval`, health fields (`is_valid`, `last_error`, `checked_at`, `expires_at`).
  - `ChannelContact` (per account external id, name, username, phone, email, avatar) with optional FK **`customer` → `crm.Customer`** (auto-match by phone/email, or "Link to customer" button).
  - `Conversation` (account, contact, status open/waiting/closed, assigned_to, `needs_human`, last_message_at, unread count, optional link to `hello_guy_ai.Thread`).
  - `ChannelMessage` (conversation, direction, type, text, media, external_id, status, raw payload).
  - Keep `PendingAIReply`, `WebhookLog`, `AutoDMRule/Log` but point them at the new models.
- Provider adapter interface (plain Python class in `channels/providers/<name>.py`), registered in a dict:
  `verify(account)`, `parse_webhook(request) -> list[InboundEvent]`, `send_text(conversation, text)`, `send_media(...)` (optional), `fetch_profile(contact)` (optional), `webhook_url(account)`.
  Move existing WhatsApp/Instagram/Facebook services into adapters. Add **Telegram** (Bot API: token, `setWebhook`, secret-token header check, `sendMessage`). Add **Website** adapter that wraps the current `conversations`/public chat API. Leave a **LinkedIn** adapter stub with a clear `NotImplementedError` and docs, so it can be filled later.
- One webhook route: `/hooks/<provider>/<account_id>/` with per-provider signature/secret validation (keep Meta HMAC + verify token).
- One inbox UI `/inbox/`: left = conversation list with filters (channel, unread, needs human, assigned to me), middle = chat thread with reply box, AI draft/approve, hand-off; right = contact card + linked customer (opportunities, open follow-ups, talking points). Website chats appear here too; remove the separate website-chat inbox (redirect old URLs).
- "Verify connection" (Phase 1) becomes generic: calls `adapter.verify()`.
- AI auto-reply works the same for every provider (existing `meta_connector/ai_reply.py` logic, moved to provider-agnostic service).
- Tests per adapter: webhook parsing, signature rejection, send, verify. Data migration test for existing Meta rows.

## 5. Phase 4 — To-Do / daily planner + smarter follow-ups

Do **not** create a third task model. Make `core.FollowUp` the single personal work item ("To-Do"), and show PMS tasks next to it.

- Extend `FollowUp`: `kind` (`todo`, `follow_up`, `call`, `meeting_prep`, `payment`…), `due_at` already has time — use it, add `remind_before_minutes`, `recurrence` (none/daily/weekly — simple rule string), `source` (`manual`, `ai`, `agent:<id>`, `trigger`), optional generic link to a PMS `Task`/`Conversation`. Rename UI label "Follow-ups" → "To-Do" (keep URLs `/follow-ups/` as aliases).
- **My Day page** (`/today/`): timeline of today (overdue, by hour: "3:00 PM — send quote to X"), PMS tasks due today assigned to me, meetings from CRM/Google Calendar, quick-add box with natural language ("call Rahul tomorrow 3pm about website") parsed by the LLM into a FollowUp.
- Reminder job: existing `notify_due_follow_ups` runs every minute via the scheduler and respects `remind_before_minutes`; recurring items create the next instance on completion.
- **Follow-up intelligence**: when a follow-up is done with no reply (email/chat with no inbound message within N days) → increase an `attempts` counter and suggest the next step (different channel, escalate, or mark cold). Show "3 follow-ups, no reply" badge on customer and opportunity.
- **AI creates to-dos**: when an account/agent has AI enabled, agents may call a `create_todo` tool (wrap `create_follow_up`) — e.g. chat says "call me at 3", meeting transcript action items, proposal sent → follow-up in 3 days. AI-created items are marked `source=ai` and shown with an "AI" chip; user can accept/edit/dismiss.

## 6. Phase 5 — PMS upgrade (keep it simple)

- `Task`: add `due_at` time support (keep `due_date` for compatibility or migrate), `started_at`, `completed_at`, `blocked_by` (M2M self, dependencies), `customer_visible` flag.
- `Milestone` model (project, title, due_date, status) and tasks optionally belong to one.
- Simple `TimeLog` (task, user, minutes, note, date) → `actual_hours` computed from logs.
- Views: Kanban board (drag between statuses, htmx/vanilla JS), list, and "My tasks". Project page: progress %, overdue count, burn (expected vs actual hours), milestones.
- **Delay detection** job (daily): task/milestone past due and not done → mark `is_delayed`, notify owner, and push a fact to the linked customer (Phase 6). Project health = on-track / at-risk / delayed.

## 7. Phase 6 — Customer 360 & "customer memory"

- Add `CustomerFact` (or reuse `Brief` with a `customer_point` category if it fits cleanly — pick one, don't do both): customer, text, `kind` (risk, opportunity, preference, delay, no_reply, sentiment, promise), source object (generic FK), `is_active`, created_by (user or agent), `resolved_at`.
- Facts are created automatically by signals/jobs:
  - opportunity created/won/lost/stale;
  - N follow-ups done with no reply;
  - linked project task/milestone delayed;
  - negative email/chat sentiment;
  - promises made in meetings/chats ("we will send design by Friday").
  - Dedupe by (customer, kind, source); auto-resolve when the cause clears.
- Customer page becomes a **360 view**: header (stage, value, owner, health score), "Talking points for next meeting" (active facts, newest/most important first), unified timeline (chats from all channels, emails, meetings, follow-ups, tasks, proposals, payments), linked projects with health, open to-dos.
- Meeting prep: `create_meeting_prep` in `core/briefs.py` must include these facts.

## 8. Phase 7 — Agents as employees

- Agent registry page (`/agents/`): each agent shows role, description, tools, trigger(s)/schedule, last runs, success/failure, items it created (to-dos, facts, replies, briefs). Enable/disable per agent.
- Reuse `hello_guy_ai.Trigger` and `Run`; add a lightweight per-agent "job description" (goal + cron) instead of new infrastructure.
- Ship these default agents (each small, using existing tools + the new `create_todo`, `add_customer_fact`, `send_channel_message` (approval-gated) tools):
  1. **Inbox Agent** — replies on all channels (existing auto-reply), detects intents like "call me at 3 PM" → to-do, links contact to customer.
  2. **Follow-up Agent** — daily: finds silent customers/opportunities, proposes next follow-up with suggested message.
  3. **Project Watch Agent** — daily: delays, blockers, at-risk projects → notifications + customer facts.
  4. **Daily Planner Agent** — 8 AM: builds "My Day" brief per user (reuse `create_daily_workspace_brief`).
  5. Existing Sales / Estimator / Ops / Planner / Support assistants stay as chat assistants.
- Every agent action is visible, auditable (`AuditLog`), and anything that messages a customer goes through the approval queue unless explicitly auto-approved.

## 9. Phase 8 — UI: one standard, simple, with charts

Today the UI is inconsistent: some lists have Edit/Delete and some don't, actions sit in different places, and pages look different from app to app. Fix this with **one standard pattern used everywhere**. Audit every list/detail/form page in `templates/` (crm, pms, core, conversations, dashboard/meta, cms, google_workspace, hello_guy_ai) and make a checklist table of page → missing actions → fixed.

**Navigation**
- Sidebar: **Today · Inbox · Customers · Opportunities · Projects · To-Do · Agents · Website (CMS) · Settings** (Settings → Channels/accounts, AI models, Knowledge, Team, Jobs/Health).
- Remove `/meta/...` naming from user-facing URLs (keep redirects). Breadcrumbs on every detail page.

**Standard CRUD pattern (every model the user can manage)**
- Build shared components in `templates/components/` (they already have `_empty_state`, `_field(s)`, `_pagination`, `_toasts`) and add: `_page_header.html` (title, count, primary "+ New" button, secondary actions), `_list_toolbar.html` (search, filters, sort), `_table.html` / row partial with a **consistent row-actions menu (View · Edit · Delete, plus model-specific actions)**, `_confirm_delete.html` (modal with object name; soft-delete/archive where data matters), `_detail_header.html`, `_form_card.html`, `_status_badge.html`.
- Backend: one generic mixin set in `core/mixins.py` (List/Create/Update/Delete with role checks, success toast, `AuditLog`, redirect back to `?next=`). Every model view uses it, so Edit/Delete exist everywhere and behave the same. Permissions decide whether a button is shown — never a missing view.
- Same places for the same things: primary action top-right, row actions on the right, bulk actions (select + delete/assign/status) on lists, inline status change dropdowns where useful.
- Forms: same field component, inline validation errors, Cancel goes back, Save shows a toast. Long forms split into sections.
- Every list: empty state with the next step, pagination, filter state kept in the URL.

**Charts & dashboards (keep it light)**
- Use **one** chart library loaded from CDN with a pinned version (Chart.js 4) via a single `components/_chart.html` partial that takes JSON data (`json_script`) and a type. Respect light/dark theme tokens. No chart framework per page.
- Add charts only where they answer a question:
  - **Today / Home**: to-dos done vs due this week, overdue count, today's meetings.
  - **CRM**: pipeline value by stage (bar), won/lost per month (line), lead source split, follow-up response rate.
  - **Customer 360**: activity timeline sparkline, health score trend.
  - **PMS**: project progress %, expected vs actual hours (bar), task status per project, delayed tasks trend, burndown per milestone.
  - **Inbox/Channels**: messages per channel per day, AI-replied vs human-replied, average first-response time.
  - **Agents**: runs per day, success/failure, items created per agent.
- KPI stat cards (number + change vs last period) above charts; same card component everywhere. Reuse existing analytics functions (`crm/analytics.py`, `core.follow_ups.followup_analytics`, `hello_guy_ai/analytics.py`) — compute in services, not templates.

**General**
- Simple and clean: fewer colours, consistent spacing, readable tables, mobile-friendly (no horizontal page scroll), keyboard accessible, `aria-label` on icon-only buttons.
- Loading/empty/error states for every async part (inbox, AI chat, charts).

---

## 10. Definition of done (every phase)

- Migrations (with data migration for existing rows) apply cleanly on a copy of the current `db.sqlite3`.
- `pytest` passes; new tests for each new service/adapter/job.
- No secrets in logs/templates; every new endpoint has a role check; webhooks validate signatures.
- Old URLs redirect; no dead links in templates (`grep` for old url names).
- Every new/changed page uses the standard components (header, toolbar, row actions with Edit/Delete, confirm modal, empty state); new data pages get their KPI cards/charts.
- `docs/SYSTEM_GUIDELINES.md` updated with the new architecture.
- Short changelog at the end of each phase: what changed, what was migrated, what is left.
