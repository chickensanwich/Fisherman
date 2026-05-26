# CLAUDE.md — Fisherman Chatbot Project Reference

This file exists so a new Claude session can get up to speed instantly without re-exploring the codebase.

---

## What This Project Is

An AI-powered chatbot for **Bangladeshi fishermen**. Users ask questions in Bengali or English about fishing (bait, gear, fish species, regulations, seasons, locations). The system retrieves relevant facts from a **Neo4j knowledge graph** and passes them to a **local LLM (Ollama)** to generate a grounded answer in the user's language. It is deliberately privacy-focused — no cloud LLM, all inference runs locally.

---

## File Structure

```
Fisherman-demo-ver/
├── server.py          # FastAPI backend — single file, all logic here
├── index.html         # Main chat UI (login, chat, feedback, voice)
├── settings.html      # Operator settings page
├── admin.html         # Admin dashboard (user approval, KG editor, feedback)
├── requirements.txt   # Python dependencies
├── css/styles.css     # Global stylesheet (Material Design palette)
├── js/script.js       # Frontend JS for index.html (vanilla, no framework)
├── assets/            # SVG logo
├── tts_audio/         # Cached TTS audio files
└── *.json             # Flat-file storage (see Data Storage below)
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| Backend framework | FastAPI + Uvicorn |
| LLM inference | Ollama (local) — default model `gemma3:1b` |
| Knowledge graph | Neo4j (Bolt protocol) |
| Speech-to-text | Google Cloud Speech-to-Text API |
| Translation | `deep-translator` (GoogleTranslator) |
| Language detection | `langdetect` |
| Frontend | Vanilla HTML/CSS/JS — no framework, no build step |
| Data storage | JSON flat files (see below) |

---

## Running the Project

```bash
# 1. Install Python deps
pip install -r requirements.txt

# 2. Start Neo4j (default: bolt://localhost:7687, user: neo4j)

# 3. Start Ollama and pull the model
ollama serve
ollama pull gemma3:1b

# 4. Start the API server
uvicorn server:app --reload
# Server runs on http://localhost:8000

# 5. Open index.html in a browser (open as file:// or serve statically)
```

All frontend pages hardcode `http://localhost:8000` as the API base URL.

---

## Data Storage

All data is stored as **JSON flat files** in the project root. There is no ORM or migration system.

| File | Contents |
|---|---|
| `users.json` | User accounts (`fishermanId`, `name`, `country`, `location`, `password_hash`, `status`) |
| `chats.json` | Chat sessions (`chat_id`, `user_id`, `title`, `messages[]`, `pinned`, timestamps) |
| `feedbacks.json` | User feedback submissions |
| `contributions.json` | Pending knowledge graph contributions from users |
| `settings.json` | Persisted operator settings (generated on first save — see Settings below) |

---

## server.py — Architecture

The entire backend lives in `server.py`. Key sections (marked with `# =====` banners):

### Config & Defaults
- Hardcoded defaults for Ollama URL, model name, Neo4j connection, system prompt
- `_DEFAULTS` dict merges with `settings.json` on load
- `_load_settings()` → `_apply_settings()` called at boot and after every settings save

### Settings System
Stored in `settings.json`. Fields:

```python
neo4j_mode            # "local" or "cloud"
neo4j_uri             # local bolt URI (default: bolt://localhost:7687)
neo4j_user            # local username
neo4j_password        # local password
neo4j_cloud_uri       # cloud bolt/neo4j+s URI
neo4j_cloud_user
neo4j_cloud_password
tunnel_hostname       # custom domain for named Cloudflare tunnel (optional)
tunnel_token          # Cloudflare tunnel token (optional)
ollama_url            # default: http://localhost:11434/api/chat
model_name            # default: gemma3:1b
google_creds_path     # path to GCP service account JSON (optional)
system_prompt         # overrides compiled default if set
```

`_apply_settings()` connects Neo4j using the appropriate creds based on `neo4j_mode`.

### Chat Pipeline (`POST /chat`)
1. Detect language (`langdetect`)
2. Translate to English if Bengali (`deep-translator`)
3. Extract keywords via Ollama LLM call (lightweight prompt)
4. Query Neo4j with keywords → build fact context string
5. If no facts found → return hardcoded "I don't have that information" reply
6. Call Ollama with system prompt + facts + user message
7. Translate reply back to Bengali if needed
8. Save to `chats.json`
9. Auto-generate chat title if it's still the default "নতুন চ্যাট"

### Auth
- `fishermanId` is the unique identifier (not email)
- Passwords stored as SHA-256 hashes
- New accounts start as `status: "pending"` — must be approved by admin
- Auth is header-based: `X-Fisherman-Id` sent with every authenticated request
- No JWT or session tokens

### Cloudflare Tunnel (`/tunnel/*`)
Three endpoints manage a subprocess running `cloudflared`:
- `GET /tunnel/status` — returns `{running, url, mode}`
- `POST /tunnel/start` — reads `tunnel_token` from settings:
  - **Token present** → named tunnel: `cloudflared tunnel run --token <TOKEN>`, sets URL to entered hostname
  - **No token** → quick tunnel: `cloudflared tunnel --url http://localhost:8000`, parses `*.trycloudflare.com` URL from stderr
- `POST /tunnel/stop` — terminates the subprocess

The tunnel process is a module-level global (`_tunnel_process`, `_tunnel_url`). Stderr is monitored on a daemon thread.

---

## settings.html — Key Sections

Each section is a `.card` div. Cards in order:

1. **Neo4j Graph Database** — pill toggle (Local / Cloud) switches between two sets of connection fields. Both sets are always saved; the active set is determined by the toggle.
2. **Ollama LLM** — API URL and model name
3. **Google Cloud Speech-to-Text** — credentials file path
4. **Chatbot System Prompt** — textarea overriding the compiled default
5. **Internet Access (Cloudflare Tunnel)** — custom domain + tunnel token fields (saved with Save Settings), plus a live Enable/Disable toggle that hits `/tunnel/start` and `/tunnel/stop` directly

All fields are loaded on page load via `GET /settings` and saved via `POST /settings`.

---

## admin.html — Capabilities

- **Pending user approval/rejection** — polls `GET /admin/pending-users`
- **Knowledge graph editor** — search nodes, create/edit/delete nodes and relationships via `/admin/graph/*`
- **Contribution review** — approve/reject user-submitted KG facts via `/admin/contributions/review`
- **Feedback viewer** — reads `GET /feedbacks`

---

## API Endpoint Summary

```
POST /signup                        Register new user (status: pending)
POST /login                         Authenticate
GET  /chats                         List user's chats (header: X-Fisherman-Id)
POST /chats                         Create new chat
GET  /chats/{id}                    Get chat messages
DELETE /chats/{id}                  Delete chat
PUT  /chats/{id}/title              Rename chat
PUT  /chats/{id}/pin                Pin/unpin chat
POST /chat                          Send message, get reply
POST /feedback                      Submit feedback
GET  /feedbacks                     List all feedback (admin)
POST /transcribe                    Voice → text (Google STT, multipart/form-data)
POST /contribute                    Submit KG fact for review
GET  /admin/pending-users           Users awaiting approval
POST /admin/approve/{id}            Approve user
POST /admin/reject/{id}             Reject user
GET  /admin/contributions           List pending contributions
POST /admin/contributions/review    Approve/reject a contribution
GET  /admin/graph/search            Search KG nodes
POST /admin/graph/node              Create node
PUT  /admin/graph/node              Update node
DELETE /admin/graph/node            Delete node
POST /admin/graph/relationship      Create relationship
DELETE /admin/graph/relationship    Delete relationship
GET  /settings                      Get current settings
POST /settings                      Save and apply settings
GET  /tunnel/status                 Cloudflare tunnel status
POST /tunnel/start                  Start tunnel (reads token/hostname from settings)
POST /tunnel/stop                   Stop tunnel
```

---

## Known Constraints & Gotchas

- **No CORS restriction** — `allow_origins=["*"]` is set intentionally so the HTML pages can call the API when opened as `file://` URLs.
- **JSON storage is not concurrent-safe** — the flat files are read and written whole. Fine for a demo/single-operator deployment, not for multi-instance or high-concurrency.
- **Ollama must be running separately** — the FastAPI server does not start Ollama; it just calls it over HTTP.
- **Google Cloud STT requires credentials** — either set `GOOGLE_APPLICATION_CREDENTIALS` env var or configure the path in settings. If not configured, the `/transcribe` endpoint will fail.
- **Neo4j mode switch reconnects live** — changing from local to cloud (or vice versa) and saving settings immediately reconnects the driver; any in-flight queries may fail.
- **Cloudflare Quick Tunnel URL changes on every restart** — if no token is configured, the public URL is ephemeral.
- **Named tunnel requires domain on Cloudflare DNS** — the custom domain field alone does nothing; the routing must also be configured in the Cloudflare Zero Trust dashboard.
- **`tts_audio/` directory** — audio files are cached here by filename including IP and timestamp. Not cleaned up automatically.
- **`from typer import prompt`** — this import exists in server.py but `prompt` is never actually used. It's dead code and can be removed without consequence.

---

## Sprint 4 Changes (what was added in this session)

All of the following were added during Sprint 4 and are not in the original README:

1. **Cloudflare Tunnel toggle** in settings.html + `/tunnel/*` endpoints in server.py
2. **Named tunnel support** — `tunnel_hostname` and `tunnel_token` fields in settings, branching logic in `/tunnel/start`
3. **Neo4j Local/Cloud toggle** in settings.html — pill toggle with separate field sets, `neo4j_mode` / `neo4j_cloud_*` fields in settings and `_DEFAULTS`
