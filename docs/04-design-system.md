# Phase 4 — Design System Specification: Hello Guys SaaS UI

> **Design Philosophy:** Calm, high-contrast operational clarity. Built by extending the existing Tailwind CSS v4 CSS-variable tokens in [globals.css](file:///home/sanskar/Desktop/Learning/Hello-Guys/frontend/src/app/globals.css) while strictly avoiding decorative gradients, heavy drop shadows, gratuitous glassmorphism, and distracting motion.

---

## 1. Color System (Light Default & Dark Mode)

All semantic colors are stored as space-separated RGB channels (`R G B`) in `:root` and `html.dark` so Tailwind v4 opacity modifiers (`bg-accent/12`, `border-bad/30`) work natively across every token.

### Brand & Semantic Palette

| Token | Role | Light Mode (`:root`) | Dark Mode (`html.dark`) | Contrast Note |
| --- | --- | --- | --- | --- |
| `--accent` | **Primary Brand** (Indigo) | `#4F46E5` (`79 70 229`) | `#818CF8` (`129 140 248`) | Primary buttons, active nav, focus rings |
| `--on-accent` | Text on Primary | `#FFFFFF` (`255 255 255`) | `#0F172A` (`15 23 42`) | >= 4.5:1 AA contrast |
| `--secondary` | **Secondary Brand** (Slate-Violet) | `#334155` (`51 65 85`) | `#CBD5E1` (`203 213 225`) | Secondary actions, neutral badges |
| `--bg` | **App Canvas Background** | `#F8FAFC` (`248 250 252`) | `#0B0F19` (`11 15 25`) | Outer workspace canvas |
| `--surface` | **Card / Rail Surface** | `#FFFFFF` (`255 255 255`) | `#111827` (`17 24 39`) | Bento cards, Sidebar, Topbar |
| `--surface-raised` | **Popover / Modal Surface** | `#FFFFFF` (`255 255 255`) | `#161F33` (`22 31 51`) | Dropdowns, Cmd+K modal, Toasts |
| `--subtle` | **Muted / Hover Fill** | `#F1F5F9` (`241 245 249`) | `#1E293B` (`30 41 59`) | Input tracks, hover rows, pills |
| `--line` | **Hairline Border** | `#E2E8F0` (`226 232 240`) | `#263144` (`38 49 68`) | `1px` structural dividers |
| `--ink` | **Primary Text** | `#0F172A` (`15 23 42`) | `#F1F5F9` (`241 245 249`) | > 13:1 on `--surface` |
| `--muted` | **Secondary Text** | `#64748B` (`100 116 139`) | `#94A3B8` (`148 163 184`) | >= 4.6:1 on `--surface` |
| `--ok` | **Success** (Emerald) | `#059669` (`5 150 105`) | `#34D399` (`52 211 153`) | Done tasks, healthy jobs, connected |
| `--warn` | **Warning** (Amber) | `#D97706` (`217 119 6`) | `#FBBF24` (`251 191 36`) | Due today, waiting chats, degraded |
| `--bad` | **Error / Danger** (Rose) | `#E11D48` (`225 29 72`) | `#FB7185` (`251 113 133`) | Overdue, failed jobs, destructive CTA |
| `--info` | **Informational** (Sky) | `#0284C7` (`2 132 199`) | `#38BDF8` (`56 189 248`) | AI briefs, sync notices, tips |

### Data Visualization & Module Accent Tints (10% Surface Tints)
For segmented progress bars, status dots, and compact launchpad icon badges:
- Primary / AI: `rgb(var(--accent) / 0.12)` background with `rgb(var(--accent))` foreground.
- Success / CRM: `rgb(var(--ok) / 0.12)` background with `rgb(var(--ok))` foreground.
- Warning / Follow-up: `rgb(var(--warn) / 0.12)` background with `rgb(var(--warn))` foreground.
- Error / Alert: `rgb(var(--bad) / 0.12)` background with `rgb(var(--bad))` foreground.
- Info / Inbox: `rgb(var(--info) / 0.12)` background with `rgb(var(--info))` foreground.

---

## 2. Typography System

### Font Families
- **Display & Headings (`--font-display`):** `"Plus Jakarta Sans"`, `"Inter"`, system-ui sans-serif (`letter-spacing: -0.02em`).
- **UI & Body (`--font-sans`):** `"Inter"`, system-ui sans-serif (`font-feature-settings: "cv02", "cv03", "cv04", "cv11"` for crisp tabular clarity).
- **Monospace / Codes (`--font-mono`):** `ui-monospace, SFMono-Regular, Menlo, monospace` (used for `<kbd>` shortcuts, webhook keys, durations, and IDs).
- **Numeric Rule:** All KPIs, table numbers, timestamps, and INR (`₹`) / currency amounts MUST apply `tabular-nums` (`font-variant-numeric: tabular-nums`).

### Type Scale

| Role | Token / Class | Font Family | Size | Line Height | Weight | Tracking | Usage |
| --- | --- | --- | --- | --- | --- | --- | --- |
| **KPI Hero Number** | `text-kpi` | Display | `28px` (`1.75rem`) | `32px` | `700` | `-0.025em` | Primary KPI strip values |
| **Page Title (H1)** | `text-h1` | Display | `24px` (`1.5rem`) | `30px` | `700` | `-0.02em` | Greeting & page headers |
| **Section / Bento Title (H2)** | `text-h2` | Display | `16px` (`1rem`) | `22px` | `600` | `-0.015em` | Bento widget headers |
| **Card Subhead (H3)** | `text-h3` | Sans | `14px` (`0.875rem`) | `20px` | `600` | `0` | Sub-panels, drawer headers |
| **Body Default** | `text-body` | Sans | `14px` (`0.875rem`) | `20px` | `400 / 500` | `0` | List titles, descriptions, forms |
| **Body Compact** | `text-sm` | Sans | `13px` (`0.8125rem`) | `18px` | `400 / 500` | `0` | Nav items, secondary rows, buttons |
| **Metadata / Caption** | `text-xs` | Sans | `12px` (`0.75rem`) | `16px` | `400 / 500` | `0` | Timestamps, sub-KPI labels |
| **Overline / Caps** | `.caps` | Sans | `11px` (`0.6875rem`) | `16px` | `600` | `0.06em` | Uppercase KPI labels, sidebar groups |

---

## 3. Spacing, Layout & Grid Rhythm

Built on a strict **`4px` base unit** (`1 unit = 4px`):

| Property | Value | Tailwind / CSS Spec |
| --- | --- | --- |
| **Spacing Scale** | `4, 8, 12, 16, 20, 24, 32, 40, 48px` | `1, 2, 3, 4, 5, 6, 8, 10, 12` |
| **Bento Grid Gap** | `20px` Desktop / `16px` Tablet / `14px` Mobile | `gap-3.5 md:gap-4 xl:gap-5` |
| **Standard Bento Card Padding** | `20px` (`p-5`) header & body; `16px` (`p-4`) for compact KPIs | `p-4` (KPI) / `px-5 py-4` (Bento header + list rows) |
| **Section Vertical Rhythm** | `20px`–`24px` | `space-y-5 md:space-y-6` |
| **Main Container Margins** | `16px` Mobile / `28px` Tablet & Desktop, capped at `1440px` | `mx-auto max-w-[1440px] px-4 py-5 md:px-7 md:py-6` |
| **Sidebar Width** | `256px` expanded / `72px` collapsed | `w-64` / `w-[72px]` |
| **Topbar Height** | `56px` | `h-14` |

---

## 4. Component Geometry, Borders, Shadows & States

| Token / Pattern | Specification |
| --- | --- |
| **Card Border Radius** | `14px` (`rounded-[14px]`) for Bento cards; `12px` (`rounded-xl`) for inner tiles & nav items. |
| **Button Radius** | `10px` (`rounded-[10px]`) default `36px` height; `8px` (`rounded-lg`) for `sm` `30px` height. |
| **Input Styles** | `36px` height (`h-9`), `10px` radius, `1px solid rgb(var(--line))`, `bg-surface`, `13.5px` font, focus border `--accent` + `0 0 0 3px rgb(var(--accent) / 0.15)`. |
| **Borders** | Crisp `1px solid rgb(var(--line))` on all cards, inputs, popovers, and table separators. |
| **Shadows (Restrained)** | Light mode card: `0 1px 2px rgb(15 23 42 / 0.04), 0 1px 3px rgb(15 23 42 / 0.05)`. Popover/Modal: `0 16px 36px -12px rgb(15 23 42 / 0.18)`. Dark mode relies primarily on `1px` `--line` border contrast + subtle elevation surface (`--surface-raised`). |
| **Hover States** | Interactive cards shift border to `rgb(var(--accent) / 0.35)` with `1px` lift (`-translate-y-0.5` on clickable KPIs only); list rows shift background to `rgb(var(--subtle) / 0.55)`; ghost buttons shift to `bg-subtle`. |
| **Focus States** | Global `:focus-visible { outline: 2px solid rgb(var(--accent)); outline-offset: 2px; }` — never stripped without replacement ring. |
| **Motion Discipline** | `150ms cubic-bezier(0.2, 0.7, 0.2, 1)` micro-transitions only; **no continuous pulse/bounce** except status dots (`animate-pulse` on loading skeletons); fully disabled under `@media (prefers-reduced-motion: reduce)`. |

---

## 5. Theme Governance (Light Default & Dark Mode)

- **Default Theme:** **Light Mode** (`#F8FAFC` canvas, `#FFFFFF` cards) initialized via blocking head script reading `localStorage.getItem("hg-theme") || "light"`.
- **Theme Persistence & Modes:** Supports `"light"`, `"dark"`, and `"system"` via `ThemeProvider` (`hg-theme` key), keeping `html.dark` synchronized across tabs (`storage` event listener) and instant header toggle (`Light` <-> `Dark`).
- **Anti-Bloat Guardrails:**
  - Zero rainbow background gradients on Bento cards.
  - Zero glassmorphism blur on standard Bento cards (`backdrop-blur` reserved strictly for sticky Topbar & modal backdrop).
  - Currency formatting helper `formatCurrency(amount, currency = "INR")` defaults to `en-IN` (`₹1,24,500`) and adapts cleanly when a CRM record specifies `USD` (`$`), `EUR` (`€`), etc.
