# localpane

Ephemeral companion server on localhost for CLI tools and scripts that open a live browser UI.

Each instance binds to `127.0.0.1:0` under a per-key lock file and is reused by key, recovering automatically from stale server records.

Built-in protocol:
- `GET /api/state` (optional `?id=<entry_id>`) returning `{"state": {...}, "active_id": "...", "history": [...], "instance_key": "..."}`
- `POST /api/state` updating SQLite history and broadcasting an SSE `"state"` event on `GET /events`
- Exact same-origin `Origin` checks on all mutating HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`), `Content-Type: application/json` enforcement on `POST /api/state`, `TrustedHostMiddleware(["127.0.0.1", "localhost"])`, and `Cache-Control: no-store` on `/api/*` and `/events`
- Direct `http.client` loopback requests (immune to `HTTP_PROXY`/`http_proxy`)
- Event-driven idle auto-exit and optional detached daemon startup (`--daemon`)

## Usage

Use `push()` (or `localpane push` / `localpane serve --daemon`) for fast stdlib-only calls that never import Starlette or Uvicorn, or define a `LocalPane` to serve custom routes and push updates:

```python
from starlette.exceptions import HTTPException
from starlette.requests import Request
from localpane import LocalPane, push

# Producer (stdlib-only; pushes live if running or saves to SQLite):
push("build-monitor", {"title": "Run 42", "passed": 42, "failed": 0}, key="./my-app")

# Optional custom routes:
pane = LocalPane("build-monitor", key="./my-app", static_dir="./ui", history_limit=10)
@pane.get("/api/summary")
async def summary():
    return {"status": "ok"}

@pane.get("/api/search")
def search(request: Request):
    q = request.query_params.get("q", "")
    if not q:
        raise HTTPException(400, "Missing query parameter 'q'")
    return {"query": q, "matches": []}

pane.run(open=True)
```

Or from the command line:

```bash
localpane push build-monitor --key ./my-app --static ./ui --open < status.json
localpane serve build-monitor --key ./my-app --static ./ui --daemon --open
```

> **Security note:** Browser writes are restricted to exact same-origin (`http://<host>`), and `POST /api/state` requires `Content-Type: application/json`. Any local process that can reach `127.0.0.1` can `POST` to `/api/state`.
