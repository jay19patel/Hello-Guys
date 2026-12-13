# Hello-Guys — AI Agency OS, LiveKit Voice Team & Creative Studio

An all-in-one, async **FastAPI** platform uniting an agency **CRM**, **Project Management (PMS)**, **Hinglish/English Follow-ups**, **CMS + RAG Knowledge Base**, **Omnichannel Inbox**, a **Multi-Agent AI Meeting Room** with real-time **LiveKit WebRTC Hindi/English Voice**, and an automated **Creative Studio** video & carousel production engine (**HyperFrames + Remotion**).

---

## Creative Studio Example Output (`/studio/1`)

Rendered automatically from a single brief (*"AI WhatsApp Receptionist for Local Businesses"*) via **AI Script Writer → Edge TTS Voiceover → HyperFrames / Remotion HTML5 + GSAP Compositor**:

| Live Preview (Short Reel 9:16) | Studio Asset Player (`/studio/1`) |
| :---: | :---: |
| ![Creative Studio Reel Preview](docs/media/studio-demo-preview.gif) | ![Creative Studio Asset Detail](docs/screenshots/08-studio-detail.png) |

**Download / Play Rendered MP4 Outputs:**
- **Short Reel (9:16, 0:38, 4.7 MB):** [studio-demo-short.mp4](docs/media/studio-demo-short.mp4)
- **Long Explainer Video (16:9, 1:07, 9.2 MB):** [studio-demo-long.mp4](docs/media/studio-demo-long.mp4)

<video src="docs/media/studio-demo-short.mp4" controls muted playsinline width="360"></video>

---

## Core Architecture & Multi-Agent AI Team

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

### Streamlined Specialist Agents

| Agent ID | Role | Core Capabilities |
| :--- | :--- | :--- |
| `general_assistant` | Host & Smart Router | Direct replies, bilingual guidance, multi-agent delegation |
| `sales_assistant` | Sales & CRM Lead | Create/deduplicate customers, open opportunities, talking points, schedule follow-ups & Meet |
| `studio_producer` | Creative Studio & Content Producer | Inspect live Studio queue/renders/failures/ideas, create packs/videos, queue renders, write blog drafts |
| `project_planner` | Project Manager | PMS project health, overdue tasks, milestones, task creation & updates |
| `solution_estimator` | Solution Architect & Estimator | Draft hour-based estimates/proposals & BRD/FRD/SOW docs |
| `workspace_assistant` | Google Workspace Coordinator | Google Calendar + Meet links, Google Sheets read/write, Google Docs |
| `site_analyst` | Website & Traffic Analyst | CMS counts, popular blogs, portfolio lookup, FAQs |
| `ops_analyst` | Ops Analyst | Cross-company briefings (projects, follow-ups, pipeline, Studio queue) |
| `website_assistant` | Public Website & Channel Bot | Visitor-facing CMS RAG Q&A & lead capture (excluded from internal team meetings) |

### Bilingual Hindi / Hinglish / Gujarati / English Voice Pipeline
1. **Silero VAD → MLX Whisper STT** (`mlx-community/whisper-small-mlx` on Apple Silicon `:8090`, auto-detecting language cleanly).
2. **Smart Router + LiteLLM** (`Ollama`, OpenAI, Groq, Gemini, OpenRouter): voice mode replies in 1–3 crisp spoken sentences in the user's language (Devanagari Hindi when spoken in Hindi/Hinglish).
3. **Automatic Edge TTS Voice Switching:** automatically switches to `hi-IN-SwaraNeural` / `hi-IN-MadhurNeural` for Devanagari or Hinglish replies and `gu-IN-DhwaniNeural` / `gu-IN-NiranjanNeural` for Gujarati, even when called from an English-configured agent.

---

## Visual Walkthrough

### 1. Hub & Workspace Analytics
| Workspace Hub (`/`) | Core Executive Overview (`/core`) |
| :---: | :---: |
| ![Hub Portal](docs/screenshots/01-hub-portal.png) | ![Core Overview](docs/screenshots/02-core-dashboard.png) |

---

### 2. AI Meeting Room & Live Agent Telemetry
- **3-Column Meeting UI (`/ai/meeting`):** Enriched `Conversations` sidebar (first-prompt titles, previews, message counts, hover delete) | Live Voice & Chat Stream | Full-height **Meeting Participants** showing live **`Thinking`**, **`Writing`**, **`Speaking`**, and **`Listening`** states across all 8 specialists.
- **AI Analytics (`/ai/analytics`):** Live running monitors, per-agent run & token utilization, and paginated **Recent Agent Executions** with search, agent filter, status filter, and token breakdown.

![AI Meeting Room](docs/screenshots/05-ai-meeting.png)

| Agent Utilization & KPIs (`/ai/analytics`) | Filtered & Paginated Executions (`#executions`) |
| :---: | :---: |
| ![AI Analytics](docs/screenshots/06-ai-analytics.png) | ![AI Analytics Executions](docs/screenshots/06b-ai-analytics-runs.png) |

---

### 3. Creative Studio (`/studio`, `/studio/1`, `/studio/ideas`)
End-to-end automated content pipeline: **Google News & YouTube Trend Research → AI Storyboard & Script → Edge TTS / Chatterbox Voice Cloning → HyperFrames & Remotion 16:9 + 9:16 Videos + Slide Carousels**.

| Creative Studio Hub (`/studio`) | AI Content Research Ideas (`/studio/ideas`) |
| :---: | :---: |
| ![Creative Studio](docs/screenshots/07-creative-studio.png) | ![Content Ideas](docs/screenshots/09-studio-ideas.png) |

---

### 4. CRM Pipeline & PMS Project Delivery
| CRM Pipeline (`/crm`) | Project Delivery Timeline (`/pms`) |
| :---: | :---: |
| ![CRM Pipeline](docs/screenshots/03-crm.png) | ![PMS Projects](docs/screenshots/04-pms.png) |

---

### 5. Follow-Ups, CMS & RAG, Omnichannel Inbox, Ops & Settings
| Smart Follow-Ups (`/follow-ups`) | CMS & Knowledge Base (`/cms`) |
| :---: | :---: |
| ![Follow Ups](docs/screenshots/11-followups.png) | ![CMS Studio](docs/screenshots/10-cms.png) |

| Unified Omnichannel Inbox (`/inbox`) | Workspace Ops & Jobs (`/ops`) |
| :---: | :---: |
| ![Omnichannel Inbox](docs/screenshots/12-inbox.png) | ![Workspace Ops](docs/screenshots/13-ops.png) |

**Segregated Configuration (`/settings`):** Clean 5-section settings with local auto-discovery (`Ollama`, `MLX Whisper`, `LiveKit`, `Chatterbox`), inline LLM Edit + Connection Test, per-agent voices & accents, and Google OAuth.

![Workspace Settings](docs/screenshots/14-settings.png)

---

## Quick Start

### Option 1: Unified Launcher (`./run.sh` — Recommended on macOS)
Starts host **MLX Whisper STT (`:8090`)**, optional **ngrok** tunnel, and the **Docker Compose** stack (`app`, `worker`, `livekit`, `livekit-agent`, `redis`):

```bash
./run.sh
```

To run directly on localhost without Docker:

```bash
./run.sh --local
```

### Option 2: Docker Compose Only
```bash
cp .env.example .env
docker compose up -d --build
```

Open **`http://localhost:8000`** in your browser and register your initial Admin workspace account on `/login`.

---

## Seed Realistic Demo Data (Optional)

Populate CMS solutions/blogs/FAQs + company-public RAG Knowledge Base, and realistic CRM customers, deals, meetings, PMS projects, tasks, Hinglish follow-ups, and WhatsApp inbox messages:

```bash
docker compose exec app /app/.venv/bin/python scripts/seed_cms_dummy.py
docker compose exec app /app/.venv/bin/python scripts/seed_workspace_demo.py
```

---

## Tech Stack & Project Layout

- **Backend:** Python 3.11+, FastAPI, SQLAlchemy 2.0 Async + SQLite (`aiosqlite`), Alembic
- **AI & Voice:** LiteLLM, LiveKit Agents (`livekit-plugins-silero`, `livekit-plugins-openai`), MLX Whisper, Edge TTS, Chatterbox
- **Background Queue:** `arq` + Redis
- **Video Renderers:** HyperFrames (`0.10.20`) & Remotion + `ffmpeg`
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
│   │   ├── hello_guy_ai/         # Multi-agent engine, tools, LiveKit worker, MLX STT, analytics
│   │   └── workspace_ops/        # Follow-ups (Hinglish NLP), briefs, notifications, audit jobs
│   └── web/                      # SSR routes, templates, static JS/CSS
├── scripts/                      # seed_cms_dummy.py, seed_workspace_demo.py
├── tests/                        # Integration & unit tests (pytest + respx)
├── docs/                         # README screenshots & rendered Studio demo outputs
├── Dockerfile
├── docker-compose.yml
└── run.sh
```

---

## Environment Variables (`.env.example` & `docker-compose.yml`)

Key variables configured in `.env` / `docker-compose.yml` (API keys, LLM profiles, LiveKit credentials, and Google OAuth can also be managed encrypted inside `/settings`):

| Variable | Purpose | Default / Example |
| :--- | :--- | :--- |
| `APP_ENV` | Runtime environment (`local`, `test`, `production`) | `local` |
| `DATABASE_URL` | Async SQLite database path | `sqlite+aiosqlite:///./data/app.db` |
| `REDIS_URL` | Redis broker for `arq` workers & realtime events | `redis://localhost:6379/0` |
| `LIVEKIT_URL` / `LIVEKIT_PUBLIC_URL` | LiveKit WebRTC server & browser URL | `ws://localhost:7880` |
| `HG_WHISPER_MODEL` | Local MLX Whisper STT model | `mlx-community/whisper-small-mlx` |
| `STT_BASE_URL` | OpenAI-compatible STT server endpoint | `http://host.docker.internal:8090/v1` |
| `OLLAMA_API_BASE` | Local Ollama endpoint | `http://host.docker.internal:11434` |

---

## Development & Quality Checks

```bash
uv run ruff check app tests
uv run mypy
uv run pytest -q
```
