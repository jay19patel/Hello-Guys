# Phase 3 — Complete UI/UX Specification: Hello Guys Bento Dashboard

> **Reference:** Built on [01-project-analysis.md](file:///home/sanskar/Desktop/Learning/Hello-Guys/docs/01-project-analysis.md) and [02-product-requirements.md](file:///home/sanskar/Desktop/Learning/Hello-Guys/docs/02-product-requirements.md).

---

## A. Overall Application Layout

### 1. Main Application Shell (`AppLayout`)
A persistent two-region SaaS shell inside `(dashboard)/layout.tsx` wrapping all 13 authenticated routes:
- **Outer Frame:** Full-viewport flex container (`min-h-screen bg-canvas text-ink`).
- **Left Navigation Rail (`Sidebar`):** Fixed/sticky full-height rail (`h-screen sticky top-0`) on desktop (`lg` >= 1024px); off-canvas slide-over drawer on tablet/mobile (`< 1024px`).
- **Right Content Column:** Flexible vertical column (`flex-1 min-w-0 flex flex-col`) containing sticky `Header` + fluid `<main>` canvas (`max-w-[1440px] mx-auto w-full px-4 py-6 md:px-7`).

### 2. Sidebar Navigation (`Sidebar`)
- **Dimensions:**
  - Expanded Desktop: `256px` (`w-64`).
  - Collapsed Desktop (Icon-Rail): `72px` (`w-[72px]`), toggled via header/rail collapse button and persisted in `localStorage` (`hg-sidebar-collapsed`).
  - Mobile/Tablet Drawer: `280px` (`w-[280px]`) over a dimmed `bg-ink/40` backdrop.
- **Structure (Top to Bottom):**
  1. **Brand Header:** `32x32` Indigo emblem (`HG`), `"Hello Guys"` display wordmark, live backend status dot (`health?.status === "ok"` -> Emerald, degraded -> Amber), `"FastAPI · SQLite"` subtitle, plus desktop collapse/expand icon button (`PanelLeftClose` / `PanelLeftOpen`).
  2. **Navigation Groups (3 Preserved Groups, 13 Routes):**
     - **Workspace:** `Today & Portal` (`/`), `Follow-ups` (`/follow-ups`, live pending badge), `Notifications` (`/notifications`, live unread badge), `AI Agents` (`/agents`), `Unified Inbox` (`/inbox`).
     - **Agency OS:** `CRM Pipeline` (`/crm`), `Projects (PMS)` (`/pms`), `CMS & Knowledge` (`/cms`), `Creative Studio` (`/studio`).
     - **Operations:** `Ops, Jobs & Briefs` (`/ops`), `Channels & Webhooks` (`/channels`), `Google Workspace` (`/google`), `Settings` (`/settings`).
     - *Collapsed Behavior:* Group titles condense to subtle `1px` dividers; nav items center their `18px` Lucide icons, replace pill badges with an `8px` top-right status dot, and expose accessible `Tooltip` labels on hover/focus.
  3. **Sidebar Footer (Quick Session Strip):** User avatar initials, full name/username, role label (`Admin` / `Agent` / `Viewer`), and quick sign-out button (hidden text when collapsed).

### 3. Header / Topbar (`Header`)
- **Dimensions:** Sticky `56px` height (`h-14`), subtle translucent surface (`bg-surface/85 backdrop-blur-md border-b border-line`).
- **Left Cluster:**
  - Mobile drawer hamburger trigger (`lg:hidden`, `40x40` hit area).
  - Desktop sidebar collapse toggle (optional mirror or in sidebar header).
  - **Global Search Trigger:** Pill-rounded bar (`w-48 sm:w-72 md:w-80`) displaying search icon, placeholder `"Search CRM, tasks, follow-ups..."`, and `<kbd>⌘K</kbd>` shortcut hint.
- **Right Cluster:**
  - Quick status links (desktop `md:inline-flex`): `Follow-ups` (with pending count pill) and `Jobs & Ops` (Admin-only).
  - **Notification Center Bell:** Icon button with unread count badge (`99+` cap) opening a `360px–384px` popover showing the latest 6 notifications, unread indicator dots, `Mark all read` action, and `"Open full notification center ->"` link.
  - **Theme Toggle:** Single-click Light/Dark switch (`Sun` / `Moon`) updating `html.dark` and `localStorage["hg-theme"]`.
  - **User Profile Menu:** Avatar + name button opening a compact dropdown with user email/username, role badge, quick link to `/settings` (Admin), theme mode selector (`Light` / `Dark` / `System`), and `Sign out`.

### 4. Main Content Area & Bento Grid Container
- **Container:** `max-w-[1440px] mx-auto` providing ample horizontal breathing room for asymmetric 12-column Bento rows on standard laptops (`1280px–1440px+`) without stretching excessively on ultrawide displays.
- **Grid System:**
  - Desktop (`xl:` >= 1280px / `lg:` >= 1024px): `grid-cols-12 gap-4 xl:gap-5 auto-rows-[minmax(120px,auto)]`.
  - Tablet (`md:` 768px–1023px): `grid-cols-6 gap-4`.
  - Mobile (`< 768px`): `grid-cols-1 gap-3.5` (with KPI pair sub-grid `grid-cols-2 gap-3` on `sm:` >= 480px).

### 5. Footer
- **Decision:** **No heavy global marketing/page footer** — SaaS operational consoles maximize above-the-fold density. Instead, a subtle inline **Workspace Status Line** at the bottom of `<main>` (optional, `12px` muted text) reports API readiness (`SQLite` / `Redis` status) and keyboard shortcut reminder (`Press ⌘K to search`).

### 6. Global Search (`Cmd+K` Modal)
- **Trigger:** Click topbar search bar or press `Cmd+K` / `Ctrl+K`.
- **Layout:** Centered modal (`max-w-xl`, `mt-20`), auto-focused input, `180ms` debounced `GET /api/v1/search?q=...&limit=6`.
- **Keyboard Flow:** `ArrowDown` / `ArrowUp` highlights result rows; `Enter` navigates to `hit.url` and closes; `Escape` closes. Results group visually with module tag pills (`followups`, `crm`, `pms`, `cms`, `ops`).

### 7. Notification Center & User Profile Menu
- **Bell Popover:** Anchored bottom-right to the Bell button, closes on outside `pointerdown` or `Escape`. Displays unread highlight (`bg-accent/5`), category + timestamp metadata, and links directly to `n.url || "/notifications"`.
- **SSE Live Sync:** Background subscription helper connects to `/api/v1/notifications/stream` (via fetch-based SSE reader supporting `Bearer` auth with exponential backoff fallback to 30s polling) to increment `unreadCount` and trigger non-intrusive toast alerts.

---

## B. Bento Grid Specifications (`/` Today & Portal)

The dashboard intentionally uses **varied card sizes and visual weights** across a 12-column desktop grid:

| ID | Widget Name | Desktop Span | Tablet Span | Mobile Order | Priority |
| --- | --- | --- | --- | --- | --- |
| **W1** | Welcome & Attention Overview | `8 cols × 1 row` | `6 cols × 1 row` | 1 | P0 |
| **W2** | Quick Actions & Module Launchpad | `4 cols × 1 row` | `6 cols × 1 row` | 7 | P1 |
| **W3a** | KPI: Pending Follow-ups | `3 cols × 1 row` | `3 cols × 1 row` | 2a | P0 |
| **W3b** | KPI: Unread Notifications | `3 cols × 1 row` | `3 cols × 1 row` | 2b | P1 |
| **W3c** | KPI: CRM & Google Meet | `3 cols × 1 row` | `3 cols × 1 row` | 2c | P1 |
| **W3d** | KPI: Workers & Ops *(Admin)* / Inbox & Projects *(Staff)* | `3 cols × 1 row` | `3 cols × 1 row` | 2d | P0 |
| **W4** | Follow-up & Task Execution Hub | `7 cols × 2 rows` | `6 cols × 2 rows` | 3 | P0 |
| **W5** | Omnichannel Inbox & AI Insights (Brief) | `5 cols × 1 row` | `3 cols × 1 row` | 4 | P0 |
| **W6** | Upcoming Meetings (Google Meet) | `5 cols × 1 row` | `3 cols × 1 row` | 5 | P1 |
| **W7** | Background Jobs & Worker Telemetry *(Admin only)* | `7 cols × 1 row` | `6 cols × 1 row` | 6 *(Admin)* | P1 |
| **W8** | Live Notifications Feed | `5 cols × 1 row` *(Admin)* / `7 cols × 1 row` *(Staff)* | `6 cols × 1 row` | 6 / 7 | P1 |
| **W9** | Agency OS Quick Directory *(Staff/Viewer balancing card)* | `5 cols × 1 row` *(Staff only)* | `6 cols × 1 row` | 8 | P2 |

> **Grid Integrity Check:**
> - Row 1: `8 + 4 = 12`
> - Row 2: `3 + 3 + 3 + 3 = 12`
> - Rows 3–4: Left `7 cols × 2 rows` + Right stacked (`5 cols × 1 row` + `5 cols × 1 row`) -> `7 + 5 = 12` across both rows!
> - Row 5 (Admin): `7 + 5 = 12` (`W7` + `W8`)
> - Row 5 (Agent/Viewer): `7 + 5 = 12` (`W8` + `W9`)

### Detailed Widget Specifications

#### W1 — Welcome & Attention Overview Card
- **Purpose:** Anchors the user's daily context with greeting, role identity, system status, and immediate triage pills.
- **Dimensions:** `8 cols × 1 row` (~`140–170px` height).
- **Priority:** P0 (Primary Orientation).
- **Information Displayed:** Time-based greeting + `user.full_name || user.username`, `user.role` pill, system readiness pill (`readiness.status`), and **"Needs Attention"** interactive alert pills (`overdue_followups`, `due_today_followups`, `unread_notifications`, `waiting_chats`, `pending_ai_replies`, `failed_jobs_24h` for Admin). When zero alerts exist, shows a calm `"All clear — no urgent blockers"` confirmation pill.
- **Data Requirements:** `SessionContext.user`, `GET /api/v1/portal` (`modules.workspace_metrics`, `unread_notifications`), `GET /api/v1/ready`.
- **User Interactions:** Clicking any attention pill routes directly to the filtered target (`/follow-ups?status=overdue`, `/inbox`, `/channels`, `/ops`, `/notifications`).
- **Responsive Behavior:** Full width on Tablet (`6 cols`) and Mobile (`1 col`); attention pills wrap cleanly with `flex-wrap gap-2`.

#### W2 — Quick Actions & Module Launchpad
- **Purpose:** Provides 1-click navigation to top workspace modules and common creation flows without taking over the main canvas.
- **Dimensions:** `4 cols × 1 row` (~`140–170px` height).
- **Priority:** P1.
- **Information Displayed:** Compact 3×2 tile grid of high-frequency destinations (`AI Agents`, `Unified Inbox`, `CRM`, `Projects`, `Channels`, `Google`) with `28px` tinted icon badges and terse labels.
- **Data Requirements:** Static route map filtered/labeled by `user.role` (e.g., `Ops` shortcut highlighted for `Admin`, `CMS` / `Studio` accessible via W9 or sidebar).
- **User Interactions:** Hover surface lift + click navigation; keyboard focusable grid links.
- **Responsive Behavior:** `4 cols` on Desktop; `6 cols` (`grid-cols-3 sm:grid-cols-6`) on Tablet; `2-col` compact launcher below core queues on Mobile.

#### W3a–W3d — KPI Statistics Cards (4-Card Strip)
- **Purpose:** At-a-glance quantitative health indicators across Follow-ups, Alerts, CRM/Meetings, and Ops/Inbox.
- **Dimensions:** Each `3 cols × 1 row` (`min-h-[124px]`).
- **Priority:** P0 (`W3a`, `W3d`) / P1 (`W3b`, `W3c`).
- **Information Displayed:**
  - **W3a (Pending Follow-ups):** `fuStats.pending`, miniature SVG completion ring (`fuStats.completion_rate %`), and `"X overdue · Y today"` sub-label.
  - **W3b (Unread Notifications):** `portal.unread_notifications`, live SSE dot indicator, and `"Live alerts ->"` link.
  - **W3c (CRM & Google Meet):** `crmStats.total_customers`, `crmStats.scheduled_meetings` count, and Google Workspace connection pill (`Connected` / `Setup pending`).
  - **W3d (Role-Adaptive KPI):**
    - *Admin:* `jobStats.total` runs, `jobStats.workers_online` online badge, `jobStats.failed_24h` error highlight if `> 0`.
    - *Agent / Viewer:* `metrics.waiting_chats` + `metrics.open_projects` active summary (`"X waiting chats · Y active projects"`).
- **Data Requirements:** `GET /api/v1/follow-ups/stats`, `GET /api/v1/portal`, `GET /api/v1/crm/analytics`, `GET /api/v1/google/status`, `GET /api/v1/ops/jobs/stats` (Admin).
- **User Interactions:** Entire card acts as an accessible `<Link>` to `/follow-ups`, `/notifications`, `/crm`, `/ops` (or `/inbox`).
- **Responsive Behavior:** `3 cols` (4 across) on Desktop; `3 cols` (2×2) on Tablet; `2×2` grid on `sm:` and `1-col` on `< 480px`.

#### W4 — Follow-up & Task Execution Hub (Hero Bento Card)
- **Purpose:** Primary daily execution workspace combining completion progress visualization, natural-language task capture, and immediate action buttons.
- **Dimensions:** `7 cols × 2 rows` (~`420–480px` height).
- **Priority:** P0 (Highest functional density on `/`).
- **Information Displayed:**
  1. Card header with `"Open Follow-ups ->"` link.
  2. **Execution Progress Strip:** Horizontal stacked bar visualizing `done` (Emerald), `due_today` (Amber), `overdue` (Rose), and upcoming `pending` (Slate), paired with `completion_rate%` metric.
  3. **Quick-Add Form** (hidden for `Viewer`): Hinglish/English NLP input (`"kal shaam urgent call Ravi for Google Meet demo"`) + `Add` primary button.
  4. **Pending Queue List (top 6):** Title, `kind` pill, `urgent` / `overdue` status pills, formatted due timestamp, and `Done` / `+1h` action buttons (hidden for `Viewer`).
- **Data Requirements:** `GET /api/v1/follow-ups/stats`, `GET /api/v1/follow-ups?status_filter=pending&page_size=6`, `POST /api/v1/follow-ups/quick-add`, `POST /api/v1/follow-ups/{id}/action`.
- **User Interactions:** Form submit creates follow-up & refreshes stats/list + fires toast; `Done` / `+1h` executes action with per-row busy spinner; empty state encourages adding a follow-up or asking an AI agent.
- **Responsive Behavior:** `7×2` on Desktop; full-width (`6 cols`) on Tablet; stacks action buttons neatly below title on narrow Mobile (`< 480px`).

#### W5 — Omnichannel Inbox & AI Insights (Daily Brief)
- **Purpose:** Surfaces real-time conversational demand (waiting human handoffs & AI reply approvals) alongside the latest operational/AI Brief.
- **Dimensions:** `5 cols × 1 row` (~`210–240px` height).
- **Priority:** P0.
- **Information Displayed:**
  - **Queue Trio Pills/Counters:** `Waiting Chats` (`/inbox`), `AI Approvals` (`/channels`), `Active Channels` (`/channels`).
  - **Pinned / Latest Operational Brief:** Brief title, `app_scope` / `status` pill, 2-line summary, up to 2 bullet `key_points_json`, and action link to `/ops` (or `/agents` for non-Admin).
- **Data Requirements:** `GET /api/v1/portal` (`waiting_chats`, `pending_ai_replies`, `active_channels`), `GET /api/v1/briefs?page_size=3` (prefer `is_pinned === true`, fallback to most recent).
- **User Interactions:** Clicking queue counters opens `/inbox` or `/channels`; clicking brief opens brief preview drawer or navigates to `/ops` (`briefs` tab).
- **Responsive Behavior:** Stacked cleanly in right Bento column on Desktop (`5 cols`); pairs side-by-side with `W6` (`3 cols` each) on Tablet; single column on Mobile.

#### W6 — Upcoming Meetings (Google Meet)
- **Purpose:** Keeps scheduled client & team calls visible with one-click video meeting entry.
- **Dimensions:** `5 cols × 1 row` (~`200–230px` height).
- **Priority:** P1.
- **Information Displayed:** Up to 4–5 upcoming `MeetingRead` records showing meeting title, formatted `start_at` timestamp (tabular-nums), status pill, and external `Join Meet` button when `meet_url` exists.
- **Data Requirements:** `GET /api/v1/crm/meetings?page_size=5`.
- **User Interactions:** `Join Meet` opens `meet_url` in new tab (`noopener noreferrer`); header `"CRM ->"` opens `/crm`.
- **Responsive Behavior:** `5 cols` on Desktop; `3 cols` beside `W5` on Tablet; `1 col` on Mobile.

#### W7 — Background Jobs & Worker Telemetry (Admin Only)
- **Purpose:** Provides Admins live visibility into `arq` background workers, cron job reliability, and quick ping diagnostics.
- **Dimensions:** `7 cols × 1 row` (~`240–280px` height).
- **Priority:** P1 (Rendered **only** when `user.role === "Admin"`).
- **Information Displayed:**
  - **Health Ratio Bar:** Compact proportional bar (`success` / `failed` / `running`) + `avg_duration_ms` + Redis/worker online badge.
  - **Recent Job Runs (5 items):** `job_name`, `(queue)`, execution result/error summary, duration (`ms`), and semantic status pill (`success` / `failed` / `running`).
  - **Controls:** `Run Ping` button (`POST /api/v1/ops/jobs/trigger`) + `"All jobs ->"` link to `/ops`.
- **Data Requirements:** `GET /api/v1/ops/jobs/stats`, `GET /api/v1/ops/jobs?page_size=5`, `POST /api/v1/ops/jobs/trigger`.
- **User Interactions:** `Run Ping` executes diagnostic ping job, shows loading spinner, updates telemetry, and displays toast confirmation.

#### W8 — Live Notifications Feed
- **Purpose:** Surfaces recent workspace alerts directly on `/` with instant read-state management.
- **Dimensions:** `5 cols × 1 row` for Admin (alongside `W7`), or `7 cols × 1 row` for Agent/Viewer.
- **Priority:** P1.
- **Information Displayed:** Up to 5–6 recent `NotificationRead` items with unread dot, title link (`n.url`), 1-line truncated body, uppercase category tag, and relative/formatted timestamp; header includes `Read all` button (`POST /api/v1/notifications/read`).
- **Data Requirements:** `GET /api/v1/notifications?page_size=6`, `POST /api/v1/notifications/read`.
- **User Interactions:** Click notification to navigate; click `Read all` to clear unread state across feed, header bell, and sidebar badge.

#### W9 — Agency OS Quick Directory (Agent & Viewer Balancing Card)
- **Purpose:** Replaces the Admin-only `W7` slot for non-Admin roles so the 12-column Bento grid remains balanced while surfacing secondary tools (`CMS & KB`, `Creative Studio`, `Channels`, `Google Workspace`).
- **Dimensions:** `5 cols × 1 row` (Rendered when `user.role !== "Admin"`).
- **Priority:** P2.
- **Information Displayed:** 4 structured shortcut tiles with descriptions and live Google connection status indicator.

---

## C. UI Component Specifications

All reusable components will reside in `frontend/src/components/` organized by layer (`ui/`, `layout/`, `bento/`, `charts/`):

1. **Cards (`BentoCard`, `KPICard`):**
   - `BentoCard`: Supports `title`, `subtitle`, `icon`, `headerAction`, `colSpan` / `rowSpan` class props, `loading`, `error`, `onRetry`, `empty`, and `noPadding` (for flush list dividers). Consistent `14px` radius, `1px` `--line` border, `bg-surface`.
   - `KPICard`: Standardized metric tile with uppercase label (`11px` `.caps`), icon slot, tabular-num primary value (`24–28px`), optional inline progress/delta badge, and link wrapper with subtle hover border accent.
2. **Buttons (`Button`):**
   - Variants: `primary` (Indigo fill), `secondary` / `ghost` (Surface + border), `subtle` (Subtle fill), `danger` (Rose fill), `link`.
   - Sizes: `sm` (`30px` height), `md` (`36px`), `lg` (`40px`), `icon` (`36x36` square).
   - Built-in `loading` spinner state preserving button width and `disabled` semantics.
3. **Dropdowns (`DropdownMenu`):**
   - Accessible menu trigger (`aria-haspopup="menu"`, `aria-expanded`) with keyboard arrow navigation, `Escape` dismissal, and click-outside handling (used for User Profile menu, row actions, and filter menus).
4. **Tabs (`Tabs`):**
   - Pill-segmented (`bg-subtle p-1 rounded-xl`) and underline variants with `role="tablist"`, `role="tab"`, `aria-selected`, and arrow-key switching (reusable across `/ops`, `/crm`, `/cms`, `/studio`).
5. **Tables (`DataTable`):**
   - Typed generic `<DataTable<T>>` with sortable column headers, sticky `.table-head`, tabular numeric alignment, empty/loading row skeletons, and responsive horizontal scroll wrapper (`overflow-x-auto`) or mobile stacked card slot.
6. **Charts (`CompletionRing`, `SegmentedBar`, `RatioBar`):**
   - **Zero heavy dependency requirement** — crisp, accessible custom SVG & CSS-flex data visualizations supporting Light/Dark tokens and `prefers-reduced-motion`:
     - `CompletionRing`: SVG `<circle>` progress ring (`44px`–`56px`) with centered percentage label (`aria-label`).
     - `SegmentedBar`: Multi-segment horizontal proportion bar with interactive hover legend (used in `W4` Follow-up breakdown & `W7` Job status ratio).
     - `SparkMetric` (optional future extension): Lightweight SVG polyline for time-series trends.
7. **Search (`GlobalSearchModal`, `SearchInput`):**
   - `SearchInput`: Debounced input with leading icon, clear (`X`) button, and `⌘K` badge slot.
   - `GlobalSearchModal`: Portal/dialog overlay with keyboard list selection (`ArrowUp`/`ArrowDown`/`Enter`).
8. **Filters (`FilterPills`, `Select`):**
   - Horizontal scrollable pill group with count badges and active accent state; clean styled `<select>` matching `.input` height (`36px`).
9. **Dialogs (`Modal`, `ConfirmDialog`):**
   - Focus-trapped `role="dialog" aria-modal="true"`, backdrop click & `Escape` close, header/body/footer slots. `ConfirmDialog` standardizes destructive confirmations (replacing native `window.confirm`).
10. **Drawers (`Drawer`):**
    - Left-anchored (`MobileNavDrawer`) and right-anchored (`DetailDrawer`, e.g., for inspecting full Brief key points or Follow-up notes without leaving `/`).
11. **Tooltips (`Tooltip`):**
    - Lightweight CSS/React hover+focus tooltip (`role="tooltip"`) essential for the collapsed `72px` Sidebar icon-rail and truncated metadata.
12. **Loading States (`Skeleton`, `BentoSkeleton`):**
    - Subtle `animate-pulse` neutral `--subtle` blocks shaped to match KPI cards, list rows, and progress bars (preventing layout shift during data load).
13. **Empty States (`EmptyState`):**
    - Centered muted icon badge (`40px`), concise title, 1-line guidance copy, and optional primary CTA button.
14. **Error States (`ErrorBanner`, `CardErrorState`):**
    - Rose-tinted border (`border-bad/30 bg-bad/10`), warning icon, human-readable error message, and `"Retry"` button scoped per widget so one failing endpoint never breaks the whole dashboard.
15. **Toast Notifications (`ToastProvider`, `useToast`):**
    - Bottom-right stack (`aria-live="polite"`), semantic variants (`success`, `error`, `info`, `warning`), `4s` auto-dismiss with manual close button and pause-on-hover.
