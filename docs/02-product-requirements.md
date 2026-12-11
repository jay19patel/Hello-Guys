# Phase 2 — Product Requirements Document (PRD): Hello Guys Bento Dashboard

> **Source Basis:** Derived from the existing codebase audit ([01-project-analysis.md](file:///home/sanskar/Desktop/Learning/Hello-Guys/docs/01-project-analysis.md)) and explicit stakeholder product decisions collected before design.

---

## 1. Application Purpose

**Hello Guys** is an internal **AI-powered Agency Operating System & Multi-Agent CRM Console** unifying customer relationship management, natural-language follow-up tracking (English & Hinglish), omnichannel customer messaging (Website Live Chat, WhatsApp, Instagram, Facebook, Telegram), project delivery (PMS), CMS & RAG knowledge sync, creative studio workflows, Google Workspace integration (Calendar, Meet, Sheets, Drive), and background worker/cron operations (`arq` + Redis).

The goal of this redesign is to transform the **Main Dashboard (`/`)** and **Shared Application Shell** (`AppLayout`, `Sidebar`, `Header`, and reusable UI component library) into a **clean, hierarchical, role-adaptive Bento Grid interface** that prioritizes actionable daily operations without visual clutter.

---

## 2. Target Users

| Persona | Primary Goals on `/` | Usage Pattern |
| --- | --- | --- |
| **Agency Founder / Operations Admin** | Monitor workspace health, worker/cron job reliability, overdue follow-ups, billing/CRM activity, AI approvals, and pinned daily briefs. | Morning triage, mid-day exception handling, triggering manual worker jobs. |
| **Sales / Account / Support Agent** | Execute due/overdue follow-ups, quick-add tasks in English/Hinglish, join upcoming Google Meet calls, respond to waiting inbox chats, and review AI replies. | Continuous active desk usage throughout the workday. |
| **Executive / Stakeholder Viewer** | Track operational KPIs, follow-up completion progress, meeting schedule, and workspace briefs in read-only mode. | Periodic status checks without mutating data. |

---

## 3. User Roles & Permissions Matrix

Aligned with backend `UserRole` (`backend/app/core/permissions.py`):

| Capability / Surface | `Admin` | `Agent` | `Viewer` |
| --- | --- | --- | --- |
| View `/` Overview, KPIs, Follow-ups, Notifications, Meetings, Briefs | Yes | Yes | Yes |
| Quick-add Follow-up (`POST /follow-ups/quick-add`) & Complete/Snooze actions | Yes | Yes | **Hidden / Disabled** |
| View & Approve/Reject Pending AI Channel Replies | Yes | Yes | **Hidden / Read-only** |
| View Background Jobs Telemetry & Stats (`/ops/jobs`, `/ops/jobs/stats`) | Yes | **Hidden** (card not rendered or replaced by role-relevant Ops/Inbox summary) | **Hidden** |
| Trigger Worker Ping / Manual Jobs (`POST /ops/jobs/trigger`) | Yes | **Hidden** | **Hidden** |
| Access `/ops` (Audit/Jobs) & `/settings` (LLM & Google OAuth) | Yes | Restricted | Restricted |
| Global `Cmd+K` Federated Search (`GET /search`) | Full workspace | Scoped to assigned follow-ups & member projects | Scoped to visible items |

> **Rule:** Role-restricted widgets must **never** display empty-state admin prompts (e.g., `"Click Run Ping"`) to `Agent` or `Viewer` users. Instead, non-Admin roles receive a tailored Bento grid layout without admin-only telemetry gaps.

---

## 4. Main Modules (Platform Scope)

### Redesign Scope (In Scope for Phase 8 Implementation)
1. **Shared Application Shell (`AppLayout`)**: Collapsible desktop `Sidebar`, responsive mobile drawer, sticky `Header` with global `Cmd+K` search, live Notification Bell popover, quick theme switcher (Light default + Dark mode), and User Profile menu.
2. **Main Bento Dashboard (`/`)**: Role-adaptive Bento Grid replacing the current monolithic 799-line `page.tsx`.
3. **Reusable UI & Bento Component Library (`frontend/src/components/`)**: Foundational primitives (`BentoCard`, `KPICard`, `AnalyticsCard`, `ActivityCard`, `QuickActionsCard`, `NotificationCard`, `DataTable`, `ThemeProvider`, Toast, Dialog, Drawer, Empty/Loading/Error states).

### Existing Linked Sub-Modules (Preserved Routes & Navigation Targets)
- **Workspace:** `/` (Today & Portal), `/follow-ups`, `/notifications`, `/agents`, `/inbox`
- **Agency OS:** `/crm`, `/pms`, `/cms`, `/studio`
- **Operations:** `/ops`, `/channels`, `/google`, `/settings`

---

## 5. Dashboard Requirements (`/`)

The main Bento Dashboard must answer **"What needs my attention right now, how is execution tracking today, and where do I act in one click?"**:

1. **Welcome & Contextual Operational Summary + Attention Strip**:
   - Time-aware greeting (`Good morning / afternoon / evening, <Name>`), role badge, workspace health indicator (`ReadyRead` SQLite/Redis status), and inline **"Needs Attention"** status pills (overdue follow-ups, waiting chats, pending AI approvals, failed 24h jobs for Admins).
2. **Asymmetric Hero & KPI Metrics**:
   - Concise high-contrast metric cards with trend/sub-context: Pending Follow-ups (with overdue/today split), Unread Notifications, CRM & Scheduled Meetings, and Role-Scoped Operational Metric (Admin: Background Job Runs & Worker Health; Non-Admin: Open Projects / Waiting Chats).
3. **Actionable Follow-ups & Quick-Add Workspace**:
   - Inline Hinglish/English quick-add input (hidden for `Viewer`), priority/overdue tags, and one-click `Done` and `+1h Snooze` actions.
4. **Omnichannel Inbox & AI Insights / Daily Briefs**:
   - Surfaces waiting website/channel chats, pending AI reply approvals count with quick route to `/inbox` or `/channels`, and the latest pinned/active Operational Brief (`GET /briefs`) with key bullet insights.
5. **Upcoming Google Meet & CRM Meetings**:
   - Chronological list of upcoming scheduled meetings with direct external `Join Meet` action when `meet_url` is present.
6. **Live Notifications Feed**:
   - Compact recent alerts list with unread dot indicators, category tags, and one-click `Mark all read`.
7. **Quick Launchpad / Quick Actions**:
   - Compact navigation shortcuts to high-frequency modules (`/agents`, `/follow-ups`, `/inbox`, `/crm`, `/pms`, `/ops`, etc.) without dominating the visual hierarchy.
8. **Background Jobs & Worker Telemetry (Admin Only)**:
   - Live `arq` worker status, 24h failure indicator, recent job execution log list, and one-click `Run Ping` action.

---

## 6. Navigation Requirements

- **3-Group Information Architecture preserved:**
  - *Workspace:* Today & Portal (`/`), Follow-ups (`/follow-ups`, live pending badge), Notifications (`/notifications`, live unread badge), AI Agents (`/agents`), Unified Inbox (`/inbox`).
  - *Agency OS:* CRM Pipeline (`/crm`), Projects (PMS) (`/pms`), CMS & Knowledge (`/cms`), Creative Studio (`/studio`).
  - *Operations:* Ops, Jobs & Briefs (`/ops`), Channels & Webhooks (`/channels`), Google Workspace (`/google`), Settings (`/settings`).
- **Collapsible Desktop Sidebar:** Expanded (`256px`) with group headers, labels, and badges; Collapsed (`72px`) icon-rail with accessible tooltips on hover/focus; state persisted in `localStorage`.
- **Topbar (`Header`):** Mobile menu trigger (`< lg`), `Cmd+K` / `Ctrl+K` Global Search trigger, quick-access status pills, Notification Bell dropdown, Light/Dark theme toggle, and User Profile menu (profile summary, role badge, theme preference, sign out).

---

## 7. Data Visualization Requirements

Focused on the stakeholder-selected analytical dimensions:
1. **Follow-up & Task Execution Progress (`FollowUpStatsRead`):**
   - Visual segmented progress bar + radial/donut or stacked completion indicator showing `completion_rate %`, `done`, `due_today`, `overdue`, and `pending` counts.
2. **Background Jobs & Worker Telemetry (`JobStatsRead`, Admin):**
   - Compact execution health ratio bar (`success` vs. `failed` vs. `running`), worker online pulse indicator (`workers_online`, `redis_ok`), and average duration (`avg_duration_ms`).
3. **Omnichannel Inbox & AI Insights (`PortalOverviewRead` + `BriefRead`):**
   - Channel/Inbox queue breakdown (`waiting_chats`, `pending_ai_replies`, `active_channels`) paired with pinned AI/Operational Brief summary and key points.
4. **Currency & Formatting Standards:**
   - Default currency display uses **INR (`₹`)** formatted with Indian/standard grouping (`Intl.NumberFormat('en-IN')`), dynamically respecting `Opportunity.currency` / `PaymentMilestone.currency` when deal records specify another ISO code (e.g., `USD`).

---

## 8. User Interaction Requirements

- **Zero-Reload Mutations:** Quick-adding a follow-up, completing/snoozing a follow-up, marking notifications read, and triggering `ping_worker` must update UI optimistically or refresh targeted state with non-blocking feedback (toast notifications) and disabled busy states.
- **Global Search (`Cmd+K`):** Keyboard-navigable dialog (`ArrowUp`/`ArrowDown`/`Enter`/`Esc`) with debounced `180ms` query to `/api/v1/search`.
- **Real-Time Notifications:** Leverage existing `Notification` polling/refresh and graceful SSE integration path (`/api/v1/notifications/stream`) with automatic counter sync via `SessionContext`.
- **Role-Aware Affordances:** Read-only `Viewer` accounts never see broken mutation buttons; `Admin`-only controls clearly indicate Admin scope.
- **Feedback States:** Every Bento card independently handles `loading` (skeletons matching card geometry), `empty` (calm illustrative guidance), and `error` (non-destructive inline retry banner) without crashing sibling cards.

---

## 9. Mobile and Tablet Requirements

- **Breakpoints:**
  - **Mobile (`< 640px`):** Single-column Bento stack (`grid-cols-1`), `12px–16px` grid gap, slide-over navigation drawer, compact header (`Cmd+K` icon/short bar + Bell + Theme), 44px minimum touch targets.
  - **Tablet (`640px – 1023px`):** 2-column / 6-column Bento grid (`md:grid-cols-6`), KPI cards in `2x2`, larger analytics/follow-up cards spanning full width (`col-span-6`) and secondary cards side-by-side (`col-span-3`), slide-over navigation drawer.
  - **Desktop (`>= 1024px`):** 12-column asymmetric Bento Grid (`xl:grid-cols-12`) inside a spacious container (`max-w-[1440px]`) paired with collapsible `256px` / `72px` sidebar.
- **Zero Horizontal Overflow:** All tables, badges, and long strings (`truncate` / `min-w-0`) must wrap or scroll cleanly within their card bounds.

---

## 10. Accessibility Requirements

- **WCAG 2.1 AA Compliance:**
  - Normal text contrast ratio >= `4.5:1`; large text and UI border/icon contrast >= `3:1` in both Light and Dark themes.
- **Keyboard Navigation:** Full `Tab` / `Shift+Tab` order, visible `:focus-visible` `2px` accent rings, `Escape` dismissal for modals/drawers/popovers, and `aria-expanded` / `aria-controls` on sidebar collapse, bell popover, and user menu.
- **Semantic Landmarks & ARIA:** `<aside aria-label="Primary navigation">`, `<header>`, `<main>`, `<section aria-labelledby="...">`, `role="dialog" aria-modal="true"`, `aria-live="polite"` for toast announcements and live counter updates.
- **Motion Sensitivity:** Respect `prefers-reduced-motion: reduce` by disabling entrance animations and hover lifts.
- **Color Independence:** Statuses (`overdue`, `failed`, `success`, `waiting`) pair color with icons and explicit text labels — never color alone.
