# localpane

Single-hub-per-app companion server on localhost for CLI tools and scripts that open a live browser UI.

Each `app` runs one hub process bound to `127.0.0.1` (`server.json` + `server.lock` under the app cache dir), serving every registered `key` at a stable `/p/<pane_id>/` URL (`pane_id = sha256(key)[:12]`) and recovering automatically from stale server records.

Built-in protocol:
- `GET /api/health` returning `{"app": "<app>"}`
- `GET /p/<pane_id>` redirecting (`307`) to `/p/<pane_id>/` (`index.html` from `static_dir`; bare `/` and `/index.html` return `404`)
- `GET /p/<pane_id>/api/state` (optional `?id=<entry_id>`) returning `{"state": {...}, "active_id": "...", "history": [...], "pane_id": "...", "key": "..."}`
- `POST /p/<pane_id>/api/state` updating SQLite history and broadcasting a scoped SSE `"state"` event on `GET /p/<pane_id>/events`
- Custom routes registered via `@pane.get("/api/...")` automatically mount under `/p/<pane_id>/api/...` with `request.state.instance` (`pane_id`, `key`, `meta`) already validated (`404` on unknown IDs)
- Static files (including `index.html` and assets) are mounted under `/p/<pane_id>/`; UIs use relative URLs (`style.css`, `app.js`, `api/state`, `events`, custom `api/...`), so no client-side URL parsing is needed
- Exact same-origin `Origin` checks on all mutating HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`), `Content-Type: application/json` enforcement on `POST /p/<pane_id>/api/state`, `TrustedHostMiddleware(["127.0.0.1", "localhost"])`, and `Cache-Control: no-store` on `/api/health`, `/p/*/api/*`, and `/p/*/events`
- Direct `http.client` loopback requests (immune to `HTTP_PROXY`/`http_proxy`)
- Event-driven idle auto-exit and optional detached daemon startup (`--daemon`)

## Usage

Use `push()`, `start_detached()`, `stop_server()`, and `find_server()` (or `localpane push`, `localpane serve --daemon`, `localpane status`, `localpane stop`) for fast stdlib-only calls that never import Starlette or Uvicorn, or define a `LocalPane` to serve custom routes (`start_detached()` returns a `StartResult` with `.to_dict()`, matching `PushResult`):

```python
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse
from localpane import LocalPane, push

# Producer (stdlib-only; registers pane instance and pushes live if running or saves to SQLite):
res = push("build-monitor", {"title": "Run 42", "passed": 42, "failed": 0}, key="./my-app", meta={"env": "ci"})
print(res.path, res.url)  # /p/<pane_id>/ http://127.0.0.1:<port>/p/<pane_id>/

# Optional custom routes (mounted under /p/<pane_id>/...; standard Starlette (request) -> Response handlers):
pane = LocalPane("build-monitor", static_dir="./ui", history_limit=10)

@pane.get("/api/summary")
async def summary(request: Request) -> JSONResponse:
    return JSONResponse({"pane_id": request.state.instance.pane_id, "meta": request.state.instance.meta})

@pane.get("/api/search")
def search(request: Request) -> JSONResponse:
    q = request.query_params.get("q", "")
    if not q:
        raise HTTPException(400, "Missing query parameter 'q'")
    return JSONResponse({"query": q, "matches": []})

pane.run(port=0, key="./my-app", open=True)
```

Or from the command line:

```bash
localpane push build-monitor --key ./my-app --static ./ui --open < status.json
localpane serve build-monitor --key ./my-app --static ./ui --daemon --open
localpane status build-monitor
localpane stop build-monitor
```

> **Security note:** Browser writes are restricted to exact same-origin (`http://<host>`), and `POST /p/<pane_id>/api/state` requires `Content-Type: application/json`. Any local process that can reach `127.0.0.1` can `POST` to `/p/<pane_id>/api/state`.
