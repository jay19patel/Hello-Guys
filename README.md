# NJ Tech Studio OS (Hello-Guys Platform)

> **Unified AI Agency Operating System for [NJ Tech Studio](https://njtechstudio.in)** — running CRM, Project Management (PMS), Hinglish/English Follow-ups, Omnichannel Inbox, CMS + RAG Knowledge Base, and a Multi-Agent **LiveKit WebRTC Bilingual Voice Team** (English · Hindi · Hinglish · Gujarati) from one async **FastAPI** codebase.

---

## Platform Walkthrough Video (`16:9` Long + `9:16` Short + PDF Deck)

### Full Walkthrough Video (`16:9` Widescreen — 1:49)

<video src="https://github.com/jay19patel/Hello-Guys/raw/fastapi/docs/media/njtechstudio-os-long.mp4" poster="docs/screenshots/08d-long-video-poster.png" controls muted playsinline width="100%"></video>

[![Watch Full 16:9 Walkthrough Video](docs/media/njtechstudio-os-long-preview.gif)](docs/media/njtechstudio-os-long.mp4)

- **Watch / Download Long Video (`16:9`, 1:49, 26 MB):** [docs/media/njtechstudio-os-long.mp4](docs/media/njtechstudio-os-long.mp4)
- **Watch / Download Short Reel (`9:16`, 1:16, 22 MB):** [docs/media/njtechstudio-os-short.mp4](docs/media/njtechstudio-os-short.mp4)
- **Download Complete 9-Page Slide Deck (PDF, 813 KB):** [docs/media/njtechstudio-os-carousel.pdf](docs/media/njtechstudio-os-carousel.pdf)

| `16:9` Long Video Frame | `9:16` Short Reel Preview | Closing Meta Slide (`Slide 9`) |
| :---: | :---: | :---: |
| [![Long Video Frame](docs/screenshots/08d-long-video-poster.png)](docs/media/njtechstudio-os-long.mp4) | [![Short Reel Preview](docs/media/njtechstudio-os-preview.gif)](docs/media/njtechstudio-os-short.mp4) | ![Rendered by This System](docs/screenshots/08c-carousel-last-slide.png) |

---

## Complete Company Management OS for NJ Tech Studio

Every department at **NJ Tech Studio (`njtechstudio.in`)** operates on one shared source of truth:

1. **Lead Capture & Omnichannel Inbox (`/chats/inbox`, `/chats`, `/website`)** — Website widget, WhatsApp, Instagram, Messenger, and Telegram inquiries flow into a unified inbox with CMS RAG knowledge sync (`company-public`) and 1-click AI draft approvals.
2. **Sales, Proposals & Google Meet (`/sales`, `/google`)** — Customer directory, talking-point facts, opportunity pipeline stages, Google Calendar + Meet scheduling, and Google Sheets/Docs sync.
3. **Client Delivery & PMS (`/projects`)** — Delivery timeline (Gantt), Kanban tasks, milestones, health tracking (`on_track` / `at_risk`), and logged vs expected hours.
4. **Daily Execution & Hinglish Follow-Ups (`/my-day/follow-ups`, `/settings/jobs`)** — Natural-language English & Hinglish reminders (e.g. `"Kal shaam 5pm Priya ko proposal bhejna hai"`), due sweeps, operational briefs, and `arq` background job telemetry.
5. **Real-Time AI Voice Team (`/ai/chat`, `/ai/dash`)** — 8 specialist AI agents collaborate live in voice/text with automatic English, Hindi, Hinglish, and Gujarati speech handling and paginated execution analytics.

---

## Multi-Agent AI Team & Bilingual Voice Architecture

```mermaid
flowchart LR
    User["Voice (LiveKit WebRTC) / Web Chat"] --> Router["Smart AI Meeting Router (Keyword + LLM)"]
    Router --> General["general_assistant (Host)"]
    Router --> Sales["sales_assistant (CRM & Deals)"]
    Router --> Inbox["inbox_assistant (Replies & Broadcasts)"]
    Router --> PM["project_planner (PMS & Milestones)"]
    Router --> Est["solution_estimator (BRD & Quotes)"]
    Router --> WS["workspace_assistant (Google Calendar/Meet/Sheets)"]
    Router --> Site["site_analyst (CMS & SEO)"]
    Router --> Ops["ops_analyst (Ops & Briefs)"]
```

### 8 Streamlined Meeting Specialists (+ Public Site Bot)

| Agent ID | Role | Key Domain Tools |
| :--- | :--- | :--- |
| `general_assistant` | Host & Smart Router | Direct bilingual replies, cross-agent delegation |
| `sales_assistant` | Sales & CRM Lead | `create_customer`, `update_customer`, `get_customer` (360), `create_opportunity`, `update_opportunity(_status)`, `add_crm_note`, `deals_needing_attention`, `crm_summary`, payments, `create_followup` |
| `inbox_assistant` | Replies, chats, emails & wishes | `list_awaiting_replies`, `get_contact_conversation`, `send_message`, `send_broadcast`, `confirm_pending_send` (sends only after the user says yes in a new message) |
| `project_planner` | Project Manager | `list_projects`, `get_project`, `project_health`, `create_project`, `update_project`, `set_project_member`, `list_tasks`, `create_task`, `update_task`, `log_time`, `add_milestones`, `update_milestone` |
| `solution_estimator` | Solution Architect & Estimator | `get_opportunity`, `list_crm_services`, `save_estimate`, `create_requirements_doc` |
| `workspace_assistant` | Google Workspace Coordinator | `schedule_google_meeting`, `create_google_sheet`, `append_google_sheet_rows`, `create_google_doc` |
| `site_analyst` | Website & Traffic Analyst | `site_content_summary`, `top_blog_posts`, `search_blog_posts`, `search_projects`, `search_faqs` |
| `ops_analyst` | Ops Analyst | `project_health`, `list_tasks`, `crm_summary`, `list_awaiting_replies`, `list_follow_ups`, `save_brief` |
| `website_assistant` | Public Site & Channel Bot | `search_knowledge`, `create_opportunity` (isolated to public chat/channels) |

### Bilingual Hindi / Hinglish / Gujarati / English Voice Pipeline
1. **Silero VAD → MLX Whisper STT** (`mlx-community/whisper-small-mlx` on Apple Silicon `:8090`, auto-detecting language cleanly).
2. **Smart Router + LiteLLM** (`Ollama`, OpenAI, Groq, Gemini, OpenRouter): voice calls reply in 1–3 concise spoken sentences in the user's language (Devanagari Hindi when spoken in Hindi/Hinglish).
3. **Resilient Edge TTS Auto-Switching:** Retries transient disconnects automatically and switches to `hi-IN-SwaraNeural` / `hi-IN-MadhurNeural` for Hindi/Hinglish and `gu-IN-DhwaniNeural` for Gujarati.

---

## Visual Walkthrough Across Every Module

### Hub & Executive Analytics (`/`, `/my-day/reports`)
| Workspace Hub (`/`) | Core Executive Overview (`/my-day/reports`) |
| :---: | :---: |
| ![Hub Portal](docs/screenshots/01-hub-portal.png) | ![Core Overview](docs/screenshots/02-core-dashboard.png) |

### AI Meeting Room & Filtered Execution Telemetry (`/ai/chat`, `/ai/dash`)
- **3-Column AI Room:** Enriched `Conversations` (first-prompt titles, previews, counts, delete) | Live Transcript | Full-height **Meeting Participants** showing real-time **`Thinking`**, **`Writing`**, **`Speaking`**, and **`Listening`** states across all 8 agents.
- **Paginated AI Analytics:** Per-agent utilization cards and searchable, filterable **Recent Agent Executions** (`agent_id`, `status`, `q`, `page_size`).

![AI Meeting Room](docs/screenshots/05-ai-meeting.png)

| Agent Utilization & Live Runs (`/ai/dash`) | Filtered & Paginated Executions (`#executions`) |
| :---: | :---: |
| ![AI Analytics](docs/screenshots/06-ai-analytics.png) | ![AI Analytics Executions](docs/screenshots/06b-ai-analytics-runs.png) |

### CRM Pipeline & PMS Delivery
| CRM Pipeline (`/sales`) | Project Delivery Timeline (`/projects`) |
| :---: | :---: |
| ![CRM Pipeline](docs/screenshots/03-crm.png) | ![PMS Projects](docs/screenshots/04-pms.png) |

### Follow-Ups, CMS & RAG, Omnichannel Inbox, Ops & Settings
| Smart Follow-Ups (`/my-day/follow-ups`) | CMS & Knowledge Base (`/website`) |
| :---: | :---: |
| ![Follow Ups](docs/screenshots/11-followups.png) | ![CMS Studio](docs/screenshots/10-cms.png) |

| Unified Omnichannel Inbox (`/chats/inbox`) | Workspace Ops & Jobs (`/settings/jobs`) |
| :---: | :---: |
| ![Omnichannel Inbox](docs/screenshots/12-inbox.png) | ![Workspace Ops](docs/screenshots/13-ops.png) |

**Segregated Configuration (`/settings`):** Clean 4-section workspace configuration with local/bridge discovery (`Ollama`, `MLX Whisper`, `Chatterbox`), inline LLM Edit + Connection Test, switchable TTS/STT providers, per-agent voices & accents, and Google OAuth.

![Workspace Settings](docs/screenshots/14-settings.png)

---

## Quick Start

### Option 1: Core SaaS via Docker Compose
Starts the lightweight core stack (`app`, `worker`, `redis`) with zero local GPU or ML dependencies:

```bash
cp .env.example .env
docker compose up -d --build
```

Open **`http://localhost:8081`** and choose **Continue with Google**. Google is the only way to sign in.

**Google setup (once):**
1. In Google Cloud Console, enable the Calendar, Drive, Sheets and Gmail APIs.
2. Create an OAuth client of type *Web application* with this redirect URI (add one more for your live domain):
   `http://localhost:8081/auth/google/callback`
3. Put `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET` and your own email in `ADMIN_EMAILS` in `.env`, then restart.

Invite everyone else by Google email in **Settings > Team & Google**. Each person's meetings, sheets and emails use their own Google account.

### Option 2: Optional Local AI & SSH / Ngrok Bridge (Mac GPU -> Server)
If you want to power LLM (`Ollama`), STT (`MLX Whisper`), or Voice Cloning (`Chatterbox`) from your Mac without paid cloud API keys:

```bash
# Localhost / Docker Desktop:
./local_ai/bridge.sh

# Or tunnel privately to your remote server / expose over HTTPS ngrok:
./local_ai/bridge.sh nj-studio
./local_ai/bridge.sh --mode ngrok
```

### Seed Demo Data (Optional)
```bash
docker compose exec app /app/.venv/bin/python scripts/seed_cms_dummy.py
docker compose exec app /app/.venv/bin/python scripts/seed_workspace_demo.py
```

---

## Tech Stack & Repository Structure

- **Backend:** Python 3.11+, FastAPI, SQLAlchemy 2.0 Async + SQLite (`aiosqlite`), Alembic
- **AI & Voice:** LiteLLM, Native FastAPI WebSocket + Browser VAD Voice Calls, Configurable TTS (`Edge TTS` / `OpenAI` / `Chatterbox`), Configurable STT (`Groq` / `OpenAI` / `local_ai` bridge)
- **Workers & Audio:** `arq` + Redis, `ffmpeg`
- **Frontend:** Jinja2 SSR + HTMX + Alpine.js + Tailwind CSS

```text
├── app/
│   ├── core/                     # Config, DB, security (JWT/Fernet), cache, realtime
│   ├── modules/
│   │   ├── auth_identity/        # Google sign-in, JWT + cookie sessions, RBAC
│   │   ├── crm/                  # Customers, opportunities, facts, meetings, proposals
│   │   ├── pms/                  # Projects, milestones, tasks, time logs
│   │   ├── cms/                  # Solutions, portfolio, blog, FAQs, RAG knowledge sync
│   │   ├── channels/             # WhatsApp, Instagram, Messenger, Telegram, web widget
│   │   ├── google_workspace/     # Google OAuth, Calendar, Meet, Sheets, Drive
│   │   ├── hello_guy_ai/         # Multi-agent engine, tools, WebSocket voice call, analytics
│   │   └── workspace_ops/        # Follow-ups (Hinglish NLP), briefs, notifications, audit jobs
│   └── web/                      # SSR routes, templates, static JS/CSS
├── local_ai/                     # Standalone host AI runtime (MLX STT, Chatterbox, SSH/ngrok bridge)
├── scripts/                      # seed_cms_dummy.py, seed_workspace_demo.py
├── tests/                        # Integration & unit tests (pytest + respx)
├── docs/                         # README screenshots, walkthrough videos & PDF carousel deck
├── Dockerfile
└── docker-compose.yml
```

---

## Environment Variables (`.env.example` & `docker-compose.yml`)

Key variables configured in `.env` / `docker-compose.yml` (LLM keys, TTS/STT endpoints, voices, and Google OAuth can also be saved encrypted in `/settings`):

| Variable | Purpose | Default / Example |
| :--- | :--- | :--- |
| `APP_ENV` | Runtime environment (`local`, `test`, `production`) | `local` |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Google OAuth client used for sign-in and Workspace access | Required |
| `ADMIN_EMAILS` | Google emails that may always sign in as Admin (first setup, recovery) | Required in production |
| `DATABASE_URL` | Async SQLite database path | `sqlite+aiosqlite:///./data/app.db` |
| `REDIS_URL` | Redis broker for `arq` workers & realtime events | `redis://localhost:6379/0` |
| `TTS_PROVIDER` / `TTS_BASE_URL` | TTS backend (`edge`, `openai`, `chatterbox`) | `edge` (configured in `/settings`) |
| `STT_BASE_URL` / `STT_MODEL` | OpenAI-compatible STT endpoint (`Groq`, `OpenAI`, bridge) | Configured in `/settings` |
| `HG_WHISPER_MODEL` | Local MLX Whisper STT model (used by `local_ai/bridge.sh`) | `mlx-community/whisper-small-mlx` |

---

## Verification Checks

```bash
uv run ruff check app tests
uv run mypy
uv run pytest -q
```
