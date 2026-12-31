# localpane

Ephemeral companion server on localhost for CLI tools and scripts that open a live browser UI.

Each instance binds to `127.0.0.1:0` and is reused by key, recovering automatically from stale server records. The `push` function uses only the Python standard library (never importing Starlette or Uvicorn). It posts updates live to a running server or saves them to SQLite when no server is running.

Built-in behavior:
- FastAPI-style routing (`@pane.get`, `@pane.post`, auto-JSON dict/list returns, `{"detail": ...}` HTTP errors, direct ASGI callable)
- Live SSE updates (`asyncio.Condition` and `JSONServerSentEvent`) with event-driven idle auto-exit
- Safe local defaults: `TrustedHostMiddleware(["127.0.0.1", "localhost"])`, same-origin `Origin` checks on `POST`, and `Cache-Control: no-store`

## Usage

Start a server for a static UI directory and push JSON updates from any producer script:

```python
from localpane import LocalPane, push

# Producer CLI (stdlib-only, fast):
push("build-monitor", key="./my-app", payload={"passed": 42, "failed": 0})

# Companion UI server:
pane = LocalPane("build-monitor", key="./my-app", static_dir="./ui")
pane.run(open=True)
```

Add custom routes on the same pane using Starlette request objects and `HTTPException`:

```python
from starlette.exceptions import HTTPException
from starlette.requests import Request
from localpane import LocalPane

pane = LocalPane("log-viewer", key="/var/log/app", static_dir="./ui", history_limit=10)

@pane.get("/api/summary")
async def summary():
    return {"status": "ok", "lines": 120}

@pane.get("/api/search")
def search(request: Request):
    q = request.query_params.get("q", "")
    if not q:
        raise HTTPException(400, "Missing query parameter 'q'")
    return {"query": q, "matches": []}

pane.run()
```

You can also push payloads from a file or stdin, or start the static server from the command line:

```bash
localpane push --app build-monitor --key ./my-app < status.json
localpane serve --app build-monitor --key ./my-app --static ./ui --open
```

> **Security note:** `localpane` binds to `127.0.0.1` with `TrustedHostMiddleware` and rejects cross-origin `Origin` headers on `POST`. Any local process on the machine can still `POST` to the loopback port.
