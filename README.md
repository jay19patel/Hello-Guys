# NJ Tech Studio OS (Hello-Guys Platform)

> **Unified AI Agency Operating System for [NJ Tech Studio](https://njtechstudio.in)** — running CRM, Project Management (PMS), Hinglish/English Follow-ups, Omnichannel Inbox, CMS + RAG Knowledge Base, a Multi-Agent **LiveKit WebRTC Bilingual Voice Team** (English · Hindi · Hinglish · Gujarati), and automated **Creative Studio** video + PDF production from one async **FastAPI** codebase.

---

## Platform Walkthrough Video (`16:9` Long + `9:16` Short + PDF Deck)

> **Meta Proof:** The **`16:9` Long Explainer Video**, **`9:16` Short Reel**, AI voiceover, and **9-slide PDF presentation** below were **scripted, voiced, and rendered inside NJ Tech Studio's own Creative Studio** ([/studio/2](http://localhost:8081/studio/2)).

### Full Walkthrough Video (`16:9` Widescreen — 1:49)

<video src="https://github.com/jay19patel/Hello-Guys/raw/fastapi/docs/media/njtechstudio-os-long.mp4" poster="docs/screenshots/08d-long-video-poster.png" controls muted playsinline width="100%"></video>

[![Watch Full 16:9 Walkthrough Video](docs/media/njtechstudio-os-long-preview.gif)](docs/media/njtechstudio-os-long.mp4)

- **Watch / Download Long Video (`16:9`, 1:49, 26 MB):** [docs/media/njtechstudio-os-long.mp4](docs/media/njtechstudio-os-long.mp4)
- **Watch / Download Short Reel (`9:16`, 1:16, 22 MB):** [docs/media/njtechstudio-os-short.mp4](docs/media/njtechstudio-os-short.mp4)
- **Download Complete 9-Page Slide Deck (PDF, 813 KB):** [docs/media/njtechstudio-os-carousel.pdf](docs/media/njtechstudio-os-carousel.pdf)

| `16:9` Long Video Frame | `9:16` Short Reel Preview | Closing Meta Slide (`Slide 9`) |
| :---: | :---: | :---: |
| [![Long Video Frame](docs/screenshots/08d-long-video-poster.png)](docs/media/njtechstudio-os-long.mp4) | [![Short Reel Preview](docs/media/njtechstudio-os-preview.gif)](docs/media/njtechstudio-os-short.mp4) | ![Rendered by This System](docs/screenshots/08c-carousel-last-slide.png) |

![Studio Walkthrough Asset #2 UI](docs/screenshots/08b-studio-njtechstudio-os.png)

<details>
<summary>Additional Example Output: WhatsApp AI Receptionist Pack (/studio/1)</summary>

| Reel Preview (`9:16`) | Asset Detail (`/studio/1`) | Downloads |
| :---: | :---: | :--- |
| ![WhatsApp Receptionist Preview](docs/media/studio-demo-preview.gif) | ![Creative Studio #1 Detail](docs/screenshots/08-studio-detail.png) | • [Short 9:16 MP4 (0:38, 4.7 MB)](docs/media/studio-demo-short.mp4)<br>• [Long 16:9 MP4 (1:07, 9.2 MB)](docs/media/studio-demo-long.mp4) |

</details>

---

## Complete Company Management OS for NJ Tech Studio

Every department at **NJ Tech Studio (`njtechstudio.in`)** operates on one shared source of truth:

1. **Lead Capture & Omnichannel Inbox (`/inbox`, `/channels`, `/cms`)** — Website widget, WhatsApp, Instagram, Messenger, and Telegram inquiries flow into a unified inbox with CMS RAG knowledge sync (`company-public`) and 1-click AI draft approvals.
2. **Sales, Proposals & Google Meet (`/crm`, `/google`)** — Customer directory, talking-point facts, opportunity pipeline stages, Google Calendar + Meet scheduling, and Google Sheets/Docs sync.
3. **Client Delivery & PMS (`/pms`)** — Delivery timeline (Gantt), Kanban tasks, milestones, health tracking (`on_track` / `at_risk`), and logged vs expected hours.
4. **Daily Execution & Hinglish Follow-Ups (`/follow-ups`, `/ops`)** — Natural-language English & Hinglish reminders (e.g. `"Kal shaam 5pm Priya ko proposal bhejna hai"`), due sweeps, operational briefs, and `arq` background job telemetry.
5. **Real-Time AI Voice Team (`/ai/meeting`, `/ai/analytics`)** — 8 specialist AI agents collaborate live in voice/text with automatic English, Hindi, Hinglish, and Gujarati speech handling and paginated execution analytics.
6. **Automated Content Marketing (`/studio`)** — Google News & YouTube trend research → AI multi-beat script → Edge TTS / Chatterbox voiceover → HyperFrames + Remotion videos & slide decks.

---

## Multi-Agent AI Team & Bilingual Voice Architecture

```mermaid
flowchart LR
    User["Voice (LiveKit WebRTC) / Web Chat"] --> Router["Smart AI Meeting Router (Keyword + LLM)"]
    Router --> General["general_assistant (Host)"]
    Router --> Sales["sales_assistant (CRM & Deals)"]
    Router --> Studio["studio_producer (Creative Studio & Blogs)"]
    Router --> PM["project_planner (PMS & Milestones)"]
    Router --> Est["solution_estimator (BRD & Quotes)"]
    Router --> WS["workspace_assistant (Google Calendar/Meet/Sheets)"]
    Router --> Site["site_analyst (CMS & SEO)"]
    Router --> Ops["ops_analyst (Ops & Briefs)"]
    Studio --> Worker["arq + Redis Worker (HyperFrames / Remotion / Research)"]
```

### 8 Streamlined Meeting Specialists (+ Public Site Bot)

| Agent ID | Role | Key Domain Tools |
| :--- | :--- | :--- |
| `general_assistant` | Host & Smart Router | Direct bilingual replies, cross-agent delegation, `studio_pipeline_status` |
| `sales_assistant` | Sales & CRM Lead | `create_customer`, `create_opportunity`, `get_talking_points`, `create_followup`, `schedule_google_meeting` |
| `studio_producer` | Creative Studio & Content Producer | `studio_pipeline_status`, `list_studio_assets`, `get_studio_asset`, `list_studio_ideas`, `create_studio_asset`, `queue_studio_render`, `create_blog_draft` |
| `project_planner` | Project Manager | `project_health`, `list_projects`, `get_project`, `create_task`, `update_task`, `add_milestones` |
| `solution_estimator` | Solution Architect & Estimator | `get_opportunity`, `list_crm_services`, `save_estimate`, `create_requirements_doc` |
| `workspace_assistant` | Google Workspace Coordinator | `schedule_google_meeting`, `create_google_sheet`, `append_google_sheet_rows`, `create_google_doc` |
| `site_analyst` | Website & Traffic Analyst | `site_content_summary`, `top_blog_posts`, `search_blog_posts`, `search_projects`, `search_faqs` |
| `ops_analyst` | Ops Analyst | `project_health`, `list_follow_ups`, `studio_pipeline_status`, `save_brief` |
| `website_assistant` | Public Site & Channel Bot | `search_knowledge`, `create_opportunity` (isolated to public chat/channels) |

### Bilingual Hindi / Hinglish / Gujarati / English Voice Pipeline
1. **Silero VAD → MLX Whisper STT** (`mlx-community/whisper-small-mlx` on Apple Silicon `:8090`, auto-detecting language cleanly).
2. **Smart Router + LiteLLM** (`Ollama`, OpenAI, Groq, Gemini, OpenRouter): voice calls reply in 1–3 concise spoken sentences in the user's language (Devanagari Hindi when spoken in Hindi/Hinglish).
3. **Resilient Edge TTS Auto-Switching:** Retries transient disconnects automatically and switches to `hi-IN-SwaraNeural` / `hi-IN-MadhurNeural` for Hindi/Hinglish and `gu-IN-DhwaniNeural` for Gujarati.

---

## Visual Walkthrough Across Every Module

### Hub & Executive Analytics (`/`, `/core`)
| Workspace Hub (`/`) | Core Executive Overview (`/core`) |
| :---: | :---: |
| ![Hub Portal](docs/screenshots/01-hub-portal.png) | ![Core Overview](docs/screenshots/02-core-dashboard.png) |

### AI Meeting Room & Filtered Execution Telemetry (`/ai/meeting`, `/ai/analytics`)
- **3-Column AI Room:** Enriched `Conversations` (first-prompt titles, previews, counts, delete) | Live Transcript | Full-height **Meeting Participants** showing real-time **`Thinking`**, **`Writing`**, **`Speaking`**, and **`Listening`** states across all 8 agents.
- **Paginated AI Analytics:** Per-agent utilization cards and searchable, filterable **Recent Agent Executions** (`agent_id`, `status`, `q`, `page_size`).

![AI Meeting Room](docs/screenshots/05-ai-meeting.png)

| Agent Utilization & Live Runs (`/ai/analytics`) | Filtered & Paginated Executions (`#executions`) |
| :---: | :---: |
| ![AI Analytics](docs/screenshots/06-ai-analytics.png) | ![AI Analytics Executions](docs/screenshots/06b-ai-analytics-runs.png) |

### CRM Pipeline, PMS Delivery & Creative Studio
| CRM Pipeline (`/crm`) | Project Delivery Timeline (`/pms`) |
| :---: | :---: |
| ![CRM Pipeline](docs/screenshots/03-crm.png) | ![PMS Projects](docs/screenshots/04-pms.png) |

| Creative Studio Hub (`/studio`) | AI Trend Research Ideas (`/studio/ideas`) |
| :---: | :---: |
| ![Creative Studio](docs/screenshots/07-creative-studio.png) | ![Content Ideas](docs/screenshots/09-studio-ideas.png) |

### Follow-Ups, CMS & RAG, Omnichannel Inbox, Ops & Settings
| Smart Follow-Ups (`/follow-ups`) | CMS & Knowledge Base (`/cms`) |
| :---: | :---: |
| ![Follow Ups](docs/screenshots/11-followups.png) | ![CMS Studio](docs/screenshots/10-cms.png) |

| Unified Omnichannel Inbox (`/inbox`) | Workspace Ops & Jobs (`/ops`) |
| :---: | :---: |
| ![Omnichannel Inbox](docs/screenshots/12-inbox.png) | ![Workspace Ops](docs/screenshots/13-ops.png) |

**Segregated Configuration (`/settings`):** Clean 5-section workspace configuration with local/bridge discovery (`Ollama`, `MLX Whisper`, `Chatterbox`), inline LLM Edit + Connection Test, switchable TTS/STT providers, per-agent voices & accents, and Google OAuth.

![Workspace Settings](docs/screenshots/14-settings.png)

---

## Quick Start

### Option 1: Core SaaS via Docker Compose
Starts the lightweight core stack (`app`, `worker`, `redis`) with zero local GPU or ML dependencies:

```bash
cp .env.example .env
docker compose up -d --build
```

Open **`http://localhost:8081`** and create your Admin account on `/login`.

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
- **Workers & Rendering:** `arq` + Redis, HyperFrames (`0.10.20`), Remotion, `ffmpeg`, Pillow
- **Frontend:** Jinja2 SSR + HTMX + Alpine.js + Tailwind CSS

```text
├── app/
│   ├── core/                     # Config, DB, security (JWT/Argon2/Fernet), cache, realtime
│   ├── modules/
│   │   ├── auth_identity/        # Users, JWT + cookie auth, RBAC
│   │   ├── crm/                  # Customers, opportunities, facts, meetings, proposals
│   │   ├── pms/                  # Projects, milestones, tasks, time logs
│   │   ├── cms/                  # Solutions, portfolio, blog, FAQs, RAG knowledge sync
│   │   ├── channels/             # WhatsApp, Instagram, Messenger, Telegram, web widget
│   │   ├── creative_studio/      # Research, AI scripting, Edge TTS, HyperFrames & Remotion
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
