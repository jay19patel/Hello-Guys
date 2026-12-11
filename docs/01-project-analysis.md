# Phase 1 — Project Analysis: Hello Guys SaaS Platform

> **Audit Scope:** Read-only inspection of `/home/sanskar/Desktop/Learning/Hello-Guys` (`frontend/`, `backend/`, `docker-compose.yml`). Zero existing source files were modified during this phase.

---

## 1. Existing Framework & Technology Stack

### Frontend (`frontend/`)
| Layer | Technology / Version | Notes |
| --- | --- | --- |
| Meta-framework | **Next.js `^15.3.0`** (App Router, `output: "standalone"`) | Server-side catch-all proxy route + client-rendered dashboard pages (`"use client"`). |
| UI Runtime | **React `^19.0.0`**, `react-dom ^19.0.0` | TypeScript `^5.7.0` (`strict: true`, `@/*` path alias to `./src/*`). |
| Styling | **Tailwind CSS `^4.0.0`** (`@tailwindcss/postcss ^4.0.0`) | CSS-first `@import "tailwindcss";` + `@theme inline` tokens in `globals.css`. |
| Icons | **`lucide-react ^0.475.0`** | Used uniformly across navigation and dashboard cards. |
| Fonts | `next/font/google` (**Inter**, **Plus Jakarta Sans**) | Exposed as `--font-inter` and `--font-jakarta`. |
| Charting / Tables / Animation | *None installed* | No `recharts`, `chart.js`, `@tanstack/react-table`, or toast library installed yet. |
| Linting / Checks | ESLint `^9.0.0` (`eslint-config-next`), `tsc --noEmit` | No frontend unit/E2E test runner (Vitest/Jest/Playwright) configured yet. |

### Backend (`backend/`)
| Layer | Technology / Version | Notes |
| --- | --- | --- |
| API Framework | **FastAPI `>=0.166.0`** (Python `>=3.11`, Uvicorn) | Modular monolith under `/api/v1` with OpenAPI docs at `/docs`. |
| Persistence | **SQLAlchemy `[asyncio] >=2.1.10`** + `aiosqlite` + Alembic | Single-node SQLite with WAL/busy-timeout configuration. |
| Cache & Realtime | **Redis `>=5.3.1`** + **`sse-starlette >=3.7.1`** | Powers `RealtimeHub` SSE notification stream and rate limiting. |
| Background Jobs | **`arq >=0.28.0`** + `croniter` | Separate `worker` service in `docker-compose.yml` for async tasks & cron sweeps. |
| Auth & Security | **PyJWT**, **pwdlib (Argon2)**, **cryptography (Fernet)** | JWT access/refresh rotation + encrypted third-party credentials (LLM keys, Google OAuth). |
| Infrastructure | **Docker Compose** (`redis`, `backend`, `worker`, `frontend`) | Frontend proxies `/api/v1/[...path]` to `BACKEND_INTERNAL_URL` (default `http://127.0.0.1:8000`). |

---

## 2. Existing Folder Structure

```text
Hello-Guys/
├── docker-compose.yml
├── backend/
│   ├── alembic/
│   ├── app/
│   │   ├── main.py                      # FastAPI factory, lifespan, v1 router wiring
│   │   ├── core/                        # config, database, permissions, realtime, security, cache
│   │   ├── shared/                      # schemas (Page, AckResponse), csv_export, text_utils
│   │   ├── workers/                     # arq WorkerSettings & job_tracker
│   │   └── modules/                     # 11 domain modules:
│   │       ├── auth_identity/           # JWT auth, users, RoleGuard
│   │       ├── workspace_ops/           # portal, search, follow-ups, notifications, briefs, ops/jobs, audit
│   │       ├── crm/                     # customers, opportunities, meetings, billing milestones, analytics
│   │       ├── pms/                     # projects, Kanban tasks, milestones, hours
│   │       ├── cms/                     # site settings, solutions, projects, FAQs, blog posts, RAG sync
│   │       ├── hello_guy_ai/            # multi-agent profiles, LLM models, threads, tool runs
│   │       ├── conversations/           # website live chats & human handoff
│   │       ├── channels/                # Meta (WA/IG/FB), Telegram, pending AI reply approvals
│   │       ├── webhooks_gateway/        # inbound webhook logs, replay, outbound webhooks
│   │       ├── creative_studio/         # content ideas & media assets review workflow
│   │       └── google_workspace/        # OAuth2 PKCE, Calendar, Meet, Sheets, Drive files
│   └── tests/                           # pytest unit + integration test suites
└── frontend/
    ├── package.json
    ├── next.config.ts
    ├── tsconfig.json
    └── src/
        ├── components/                  # EMPTY — no shared UI component library exists yet
        ├── lib/
        │   ├── api.ts                   # Typed DTOs, token storage, refresh lock, apiFetch, CSV download
        │   └── session.tsx              # SessionContext (user, health, unreadCount, pendingFollowups)
        └── app/
            ├── layout.tsx               # RootLayout: Google fonts + inline FOUC-prevention theme script
            ├── globals.css              # Design tokens, @theme inline, @layer components
            ├── api/v1/[...path]/route.ts# Next.js proxy forwarding requests & headers to FastAPI
            ├── login/page.tsx           # Sign-in & first-Admin bootstrap registration
            └── (dashboard)/             # Authenticated route group
                ├── layout.tsx           # Shared shell: Sidebar, Mobile Drawer, Topbar, Cmd+K, Bell
                ├── page.tsx             # Main dashboard ("Today & Portal", 799 lines monolithic)
                ├── follow-ups/page.tsx
                ├── notifications/page.tsx
                ├── agents/page.tsx
                ├── inbox/page.tsx
                ├── crm/page.tsx
                ├── pms/page.tsx
                ├── cms/page.tsx
                ├── studio/page.tsx
                ├── ops/page.tsx
                ├── channels/page.tsx
                ├── google/page.tsx
                └── google/callback/page.tsx
                └── settings/page.tsx
```

---

## 3. Existing Routing Architecture

- **Public Routes:**
  - `/login` — Dual-mode Sign In and first-Admin bootstrap registration (`POST /api/v1/auth/register` + `/auth/login`).
- **API Proxy Route:**
  - `/api/v1/[...path]` (`route.ts`) — Proxies `GET`, `POST`, `PUT`, `PATCH`, `DELETE` to FastAPI while forwarding `authorization`, `content-type`, `x-forwarded-for`, `x-real-ip`, `if-none-match`, and `x-request-id`.
- **Authenticated Dashboard Route Group (`(dashboard)/`):**
  - Wrapped by `src/app/(dashboard)/layout.tsx`, which enforces client-side bootstrap auth check and provides `SessionContext`.
  - **13 Routes** organized into 3 sidebar groups:
    1. **Workspace:** `/` (`Today & Portal`), `/follow-ups`, `/notifications`, `/agents`, `/inbox`
    2. **Agency OS:** `/crm`, `/pms`, `/cms`, `/studio`
    3. **Operations:** `/ops`, `/channels`, `/google` (+ `/google/callback`), `/settings`

---

## 4. Existing Components

- `frontend/src/components/` is **completely empty**.
- All UI elements (cards, modals, popovers, tables, lists, pills, forms) are currently **implemented inline inside individual `page.tsx` files and `(dashboard)/layout.tsx`**.
- `(dashboard)/page.tsx` alone is **799 lines** containing hero header, attention pill strip, 4 uniform KPI cards, a 10-tile app launchpad, and a 2-column list layout (follow-ups, jobs, notifications, meetings) with no reusable widget abstraction (`BentoCard`, `KPICard`, `AnalyticsCard`, etc.).
- There are **no shared Loading skeletons, Toast systems, Confirm dialogs, Drawers, DataTable, or Chart components**.

---

## 5. Current CSS and Styling Approach

- Uses **Tailwind CSS v4** (`@import "tailwindcss";`) in `frontend/src/app/globals.css`.
- Defines semantic RGB channel CSS custom properties on `:root` and `html.dark`, mapped into Tailwind via `@theme inline`:
  - `--bg`, `--surface`, `--subtle`, `--line`, `--ink`, `--muted`, `--accent`, `--on-accent`, `--ok`, `--warn`, `--bad`.
- Uses `@layer components` for utility-overridable base classes: `.input`, `.btn`, `.btn-primary`, `.btn-ghost`, `.btn-danger`, `.btn-sm`, `.card`, `.lift`, `.pill`, `.caps`, `.table-head > th`.
- Includes `@media (prefers-reduced-motion: reduce)` and `:focus-visible` focus rings, plus `.stack > *` staggered entrance animation (`rise`).
- **Dark mode** is toggled via `html.dark` class and persisted in `localStorage` under `"hg-theme"` with an inline `<script>` in `RootLayout` to avoid theme flash.

---

## 6. Existing API Integrations

`frontend/src/lib/api.ts` implements a centralized `apiFetch<T>()` helper and `apiDownloadCsv()` helper targeting `/api/v1/*`:
- **Portal & Search:** `GET /portal` (returns `unread_notifications`, `pending_followups`, and `modules.workspace_metrics`), `GET /search?q=...&limit=...` (federated Cmd+K search across 8 entity types).
- **Follow-ups:** `GET /follow-ups`, `GET /follow-ups/stats` (includes `pending`, `overdue`, `due_today`, `done`, `cancelled`, `total`, `completion_rate`), `POST /follow-ups/quick-add` (Hinglish/English NLP parser), `POST /follow-ups/{id}/action`.
- **Notifications:** `GET /notifications`, `GET /notifications/unread-count`, `POST /notifications/read`, `GET /notifications/stream` (**SSE stream exists on backend**, not yet consumed by frontend!).
- **CRM & Billing Analytics:** `GET /crm/analytics` returns `total_customers`, `scheduled_meetings`, `pipeline_by_stage` (counts & estimated values per deal stage), and `payments` (`collected`, `pending`, `overdue`). Also `/crm/customers`, `/crm/opportunities`, `/crm/meetings`, `/crm/milestones`.
- **Ops, Jobs & Briefs:** `GET /ops/jobs/stats`, `GET /ops/jobs`, `GET /ops/schedulers`, `GET /ops/audit`, `POST /ops/jobs/trigger`, `GET /briefs`, `POST /briefs/generate`.
- **Other Modules:** `/pms/projects`, `/pms/projects/{id}/tasks`, `/ai/agents`, `/ai/threads`, `/inbox`, `/channels/accounts`, `/channels/approvals`, `/webhooks/logs`, `/studio/ideas`, `/studio/assets`, `/cms/*`, `/google/*`, `/health`, `/ready`.

---

## 7. Existing Authentication and Authorization

- **Token Mechanism:** JWT access + refresh token pair stored in `localStorage` (`hg_access_token`, `hg_refresh_token`).
- **Single-flight Refresh:** `apiFetch` uses a shared `refreshInFlight` promise so concurrent `401` responses trigger only one `POST /api/v1/auth/refresh` rotation call; failure redirects to `/login`.
- **RBAC Roles (Backend `UserRole` enum):**
  - `Admin` — Full access, including `/ops/*` jobs/schedulers/audit, `/settings` (LLM keys & Google OAuth), and user registration.
  - `Agent` — Standard staff access to CRM, PMS, Follow-ups, Inbox, Studio, Briefs, and AI Agents.
  - `Viewer` — Read-only access (e.g., quick-add and follow-up mutation buttons are hidden in `page.tsx` when `user.role === "Viewer"`).
  - `SystemBot` — Backend internal service role.
- **Limitation:** Route protection is purely **client-side** inside `(dashboard)/layout.tsx` (`useEffect` checking `getStoredTokens()` + `/auth/me`); there is no Next.js Edge Middleware protecting routes server-side, and no dedicated `/settings` or `/ops` route-level guard UI beyond API error messages.

---

## 8. Existing State Management

- **Global Session State:** React Context (`SessionContext` / `useSession()`) in `src/lib/session.tsx` storing `user`, `health`, `unreadCount`, `pendingFollowups`, and `refreshCounters()`.
- **Local Component State:** Every page uses `React.useState` + `useCallback` + `useEffect` directly with `apiFetch`.
- **Real-time Updates:** No active WebSocket or SSE subscription on the client yet, even though `/api/v1/notifications/stream` exists on the backend; counters only refresh on page actions or manual reloads.
- **No Client Cache / Query Library:** No SWR or TanStack Query — switching routes re-fetches all page data from scratch.

---

## 9. Existing Design System Assessment

A foundational token set exists in `globals.css` (`Inter` + `Plus Jakarta Sans`, Indigo `#4F46E5` accent, Slate neutral scale, Emerald/Amber/Rose semantic statuses, light + dark mode variables), **but it is incomplete for a scalable SaaS Bento Grid system**:
1. **Missing Semantic Tokens:** No dedicated `info` token, secondary brand color, surface elevation hierarchy (canvas vs. sunken vs. raised vs. overlay), or multi-series chart palette.
2. **Missing Component Library:** `src/components/` is empty; cards, buttons, inputs, dialogs, tables, and loading/empty/error states are duplicated inconsistently across 13 pages.
3. **Uniform Card Layout:** The current `/` dashboard uses 4 identical-sized KPI cards + a uniform 10-card launchpad grid + a standard 2-column stack, rather than a hierarchical Bento Grid with varied `col-span` / `row-span` priorities.
4. **Underutilized Backend Data:** `crm/analytics` (`pipeline_by_stage`, `payments`), `follow-ups/stats` (`completion_rate`), `briefs`, `inbox` (`waiting_chats`), `channels` (`pending_ai_replies`), and `pms` (`open_projects`) have rich metrics that are not visually surfaced on the main dashboard.

---

## 10. Existing Responsive Behavior

- **Desktop (`lg:` >= 1024px):** Sticky `256px` (`w-64`) left sidebar, sticky `56px` (`h-14`) frosted topbar, `max-w-6xl` (`1152px`) centered content container.
- **Tablet (`sm:` / `md:` 640px–1023px):** Sidebar hidden behind mobile hamburger drawer; KPI grid switches to 2 columns; Launchpad switches to 3 columns; two-column operations grid collapses to 1 column until `lg:`.
- **Mobile (`< 640px`):** Single-column stack; search trigger narrows to `w-52`; secondary topbar links (`Follow-ups`, `Jobs & Ops`) hide on small screens.
- **Responsive Gaps:** `max-w-6xl` constrains large desktop monitors (`1440px+`) unnecessarily for multi-widget Bento Grids; no dedicated tablet (`md`/`lg`) asymmetric grid breakpoints; `table` views in sub-pages lack unified responsive overflow/card patterns.

---

## 11. Technical Limitations & Risks Identified

1. **Zero Reusable UI Components:** `src/components/` is empty; refactoring `/` without extracting clean primitives will worsen duplication.
2. **Client-Only Auth Bootstrapping:** No SSR/Edge auth check; initial render always displays a blocking `"Initializing Hello-Guys Workspace..."` screen until `Promise.all` resolves.
3. **Live SSE Stream Unused:** Backend `/notifications/stream` uses `sse-starlette`, while Next.js `route.ts` proxy buffers or passes streams depending on runtime; SSE connection handling (with `Authorization` header vs. query/fetch-event-source) needs explicit design because native `EventSource` cannot send `Bearer` headers.
4. **No Charting Library Installed:** Rendering analytics (CRM pipeline, revenue/payments, job health) requires either adding a lightweight React charting library (e.g., `recharts` or custom accessible SVG charts) — note React 19 peer dependency compatibility must be verified.
5. **No Automated Frontend Tests:** Only `eslint` and `tsc --noEmit` exist in `frontend/package.json`; test setup should be considered in Phase 9.
6. **Role Variance on `/`:** `Admin` sees `jobStats` and `recentJobs` while `Agent` and `Viewer` do not (currently leaving an empty state message `"No background job logs yet. Click Run Ping..."` even for non-Admins who cannot see or trigger jobs!).
