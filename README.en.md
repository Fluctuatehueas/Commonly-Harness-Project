# Common Harness

[中文](./README.md) | **English**

> A business-agnostic, source-deliverable, embeddable general-purpose agent runtime.
> Using Harness Engineering, it constrains probabilistic LLM generation into **operable, recoverable, auditable, and continuously improvable** task execution.

> The `main` branch only keeps the license and this page. **Full source lives in version branches** — pick one from the version navigation below.

---

## 1. Overview

Calling an LLM API gives you "a single generation". It does not give you "a reliable execution". The gap between them is what a harness fills:

| Layer | Problem | Approach |
| :-- | :-- | :-- |
| Context | What to show each turn, what to do when too long | Context injection, progressive disclosure, tool-result offloading, auto-summary, compression & evaluation |
| Tools | Where tools come from, where they run, how they are isolated | MCP tools, built-in tools, sub-agent tools, OpenSandbox isolation |
| Orchestration | What first, when to delegate, when to stop | LangGraph main graph, `write_todos`, sync/async sub-agents, HITL approval |
| Memory | Where the session is, what survives a restart | PostgreSQL checkpointer + store, user preferences, project & session index |
| Observability | What happened, why it failed | Trace events, token usage, context occupancy, scheduler checkpoints |
| Guardrails | Wrong tools, privilege escalation, loops, dead sandbox | Call limits, path validation, HITL, sandbox proxy hot-swap, retry & fallback |

**What it is not**: not a business system (no business logic or prompts), not a RAG product or vector store, not an MCP server (host/client only), not an identity or permission center (identity is injected by the gateway).

**Tech stack**

| Layer | Choice |
| :-- | :-- |
| Core | Python 3.12+ · FastAPI · LangGraph · deepagents |
| Frontend | Vue 3 · TypeScript · Element Plus · Pinia · ECharts |
| Desktop | Electron · electron-vite |
| Storage | PostgreSQL (LangGraph persistence) · optional MySQL (auth store) |
| Isolation | OpenSandbox |
| Model | DeepSeek-compatible API |

**Capabilities**: chat & SSE streaming, HITL interrupt/approval, sandbox & hot-swap, skill management, MCP client, sync/async sub-agents, context engineering with compression evaluation, long-term memory, project workspace, traces & usage, agent team, message feedback & retry, session archiving, RAG integration, task scheduling (tiers / plans / checkpoints), plugin system & marketplace, command system, voice input.

---

## 2. Version navigation

| Branch | Version | Last commit | Role | Highlights |
| :-- | :-- | :-- | :-- | :-- |
| `v1.0` | v1.0 | 2026-11-26 | First complete release (former `main` history, all commits kept) | Chat/SSE, HITL, sandbox, skills, MCP, sub-agents, context engineering, task flow, RAG, scheduling, traces |
| `v1.1` | v1.1 | 2026-12-06 | Feature expansion | Plugin system & marketplace, command system, command-triggered task flows, official DeepSeek model/balance/session titles, voice input, privacy notice, quick options, OpenCV in sandbox, context compression fixes |
| `v1.2` | v1.2 (in dev) | 2026-12-06 | **Latest development line** | Ongoing work continues on `v1.2`; currently points to the same commit as `v1.1` |
| `main` | — | — | Repository landing page | Only `LICENSE` and `README`, no source |

**Get the source**

```bash
git clone -b v1.2 git@github.com:Fluctuatehueas/Commonly-Harness-Project.git
# or a stable version
git clone -b v1.0 git@github.com:Fluctuatehueas/Commonly-Harness-Project.git
```

HTTPS: `https://github.com/Fluctuatehueas/Commonly-Harness-Project.git`.

Full docs (design, development, API, usage, operations) are on the [Wiki](https://github.com/Fluctuatehueas/Commonly-Harness-Project/wiki).

---

## 3. Developer quick start

The steps below use `v1.2` and get the backend, the sandbox, and the web console running locally.

### 3.1 Prerequisites

| Dependency | Requirement |
| :-- | :-- |
| Python | 3.12+ |
| Node.js | `^22.18.0` or `>=24.12.0` |
| PostgreSQL | 13+ (16 recommended) for LangGraph persistence |
| Docker | Build the sandbox image |
| OpenSandbox Server | Reachable address + API key |
| Model service | DeepSeek-compatible API key |
| Linux host | Builds and runs the sandbox image (Windows / Docker Desktop must use the server proxy) |

### 3.2 Backend

```powershell
git clone -b v1.2 git@github.com:Fluctuatehueas/Commonly-Harness-Project.git
cd Commonly-Harness-Project

python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

Copy-Item .env.example .env
```

At minimum fill these in `.env`:

```dotenv
DEEPSEEK_API_KEY=sk-xxx
DB_HOST=127.0.0.1
DB_PORT=5432
DB_NAME=harness_db
DB_USER=harness
DB_PASSWORD=123456
OPEN_SANDBOX_HOST=127.0.0.1
OPEN_SANDBOX_PORT=18083
OPEN_SANDBOX_API_KEY=sk-harness-local-7c1a9e4b2d8f6a35
```

**Start PostgreSQL** (Docker, if you don't have an instance):

```powershell
docker run -d --name harness-postgres `
  -e POSTGRES_USER=harness -e POSTGRES_PASSWORD=123456 -e POSTGRES_DB=harness_db `
  -p 5432:5432 -v harness_pgdata:/var/lib/postgresql/data postgres:16
```

Tables are created automatically on first use. Deploy the sandbox as described in the next section, then start the backend:

```powershell
.\.venv\Scripts\python.exe main.py
```

### 3.3 Deploy the sandbox (Linux host)

The sandbox image must be built on the host from its Dockerfile, so copy the three inputs first — they are not synchronized with Python dependencies:

```bash
# On the dev machine, from the repository root
tar czf sandbox-deploy.tar.gz sandbox/Dockerfile sandbox/setup-runtime.sh sandbox/sandbox.toml
scp sandbox-deploy.tar.gz root@<linux-host>:/opt/opensandbox/

# On the Linux host
mkdir -p /opt/opensandbox && cd /opt/opensandbox
tar xzf sandbox-deploy.tar.gz && mv sandbox/sandbox.toml sandbox.toml
chmod +x sandbox/setup-runtime.sh
sed -i 's/\r$//' sandbox/setup-runtime.sh        # CRLF from Windows must be converted
sed -i '1s/^\xEF\xBB\xBF//' sandbox.toml          # strip the BOM

DOCKER_BUILDKIT=1 docker build -t myagent-sandbox:1 sandbox
uv tool install 'opensandbox-server==0.1.14'
opensandbox-server --config /opt/opensandbox/sandbox.toml
```

Layout matters: `sandbox/Dockerfile` references `setup-runtime.sh` via `COPY`, so both must be in the same build context; `sandbox.toml` sits one level above `sandbox/`.

`api_key` in `sandbox/sandbox.toml` must equal `OPEN_SANDBOX_API_KEY`, and `port` must equal `OPEN_SANDBOX_PORT` in `.env`.

**Open the sandbox port (firewall / security group)**

If the Linux firewall or the cloud security group does not allow `OPEN_SANDBOX_PORT`, the typical symptom is a **connection timeout**, not a 401. The default port is `18083`; replace it everywhere if you use another one.

```bash
# 1. Find out which firewall is active
systemctl status firewalld
ufw status
iptables -L -n

# 2. firewalld (CentOS / RHEL / Rocky)
sudo firewall-cmd --permanent --add-port=18083/tcp
sudo firewall-cmd --reload
sudo firewall-cmd --list-ports

# 3. ufw (Ubuntu / Debian)
sudo ufw allow 18083/tcp comment 'opensandbox'
sudo ufw reload
sudo ufw status

# 4. iptables (only when neither of the above is used; rules are not persistent by default)
sudo iptables -I INPUT -p tcp --dport 18083 -j ACCEPT
sudo iptables -L INPUT -n --line-numbers
# Persist (pick one for your distro):
sudo netfilter-persistent save                 # Debian / Ubuntu
sudo service iptables save                     # CentOS / RHEL (needs iptables-services)
```

Verify the listening address and reachability:

```bash
# Linux host: must be 0.0.0.0:18083, not 127.0.0.1:18083
ss -lntp | grep 18083

# Cross-machine check
curl http://<linux-host>:18083/health
```

```powershell
# From Windows
Test-NetConnection <linux-host> -Port 18083
```

Two commonly missed points: `server.host` in `sandbox.toml` must be `0.0.0.0`, and a cloud host also needs the same port opened in the console security group. Do not mix `firewalld`, `ufw`, and `iptables` — configure only the one your system actually uses.

### 3.4 Frontend

```powershell
# Web console
cd frontend/HarnessControlPlatform
npm install
npm run dev                 # http://localhost:5173

# Desktop (optional)
cd frontend/Desktop/HarnessDesktop
npm install
npm run dev                 # electron-vite dev
npm run build:win           # also build:mac / build:linux
```

The frontend calls `http://127.0.0.1:8000` by default. For a different origin, set `VITE_API_BASE_URL` in `frontend/HarnessControlPlatform/.env.production` and add the frontend origin to `HARNESS_CORS_ORIGINS`.

### 3.5 Verify

| Check | Command | Expected |
| :-- | :-- | :-- |
| Liveness | `curl http://127.0.0.1:8000/health` | `{"status":"ok",...}` |
| API docs | open `http://127.0.0.1:8000/docs` | Swagger loads |
| Sandbox reachable | `curl http://<sandbox-ip>:18083/health` | 200 |
| Readiness | `curl http://127.0.0.1:8000/settings/readiness` | `llm` / `sandbox` match config |
| One chat | `POST /chat` with `{"message":"hi","user_id":"alice"}` | Model answer returned |

### 3.6 Troubleshooting

| Symptom | Cause | Fix |
| :-- | :-- | :-- |
| `error while attempting to bind on address` | Port in use | Change `HARNESS_API_PORT` or stop the process |
| Backend fails, UI says "backend unreachable" | PostgreSQL unreachable or DB settings empty | Check `DB_HOST` / `DB_USER` / `DB_PASSWORD`, start the database |
| "Model not configured" dialog | Empty `DEEPSEEK_API_KEY` | Fill it in system settings (hot reload) or restart |
| Sandbox creation fails | Service down / key mismatch / clock skew | Check port 18083, keys, time sync |
| Sandbox connection timeout (not 401) | Firewall or cloud security group blocks the port | Open `OPEN_SANDBOX_PORT` as in 3.3 and confirm it listens on `0.0.0.0` |
| Browser blocks requests | CORS | Add the frontend origin to `HARNESS_CORS_ORIGINS` |

---

## 4. Docs

Full documentation lives on the [Wiki](https://github.com/Fluctuatehueas/Commonly-Harness-Project/wiki), split by version:

- Project description and architecture
- Design docs (agent, context, task flow, scheduling, RAG, sandbox, plugins…)
- Development and API docs
- Integration guide and pitfalls
- Deployment and operations

---

Author: GuiQiHueas · License: [MIT](./LICENSE)
