# localpane

Ephemeral localhost companion server for CLI tools and scripts that open a live browser UI:

- **Single-instance server reuse** per key on `127.0.0.1:0` with automatic stale-server recovery
- **Stdlib-only `push`** (never imports Starlette or Uvicorn) that POSTs live to a running pane or saves to SQLite if closed
- **FastAPI-style routing** (`@pane.get`, `@pane.post`, auto-JSON dict/list returns, `{"detail": ...}` HTTP errors, direct ASGI callable)
- **Live SSE updates** (`asyncio.Condition` + `JSONServerSentEvent`) and **event-driven idle auto-exit**
- **Safe local defaults**: `TrustedHostMiddleware(["127.0.0.1", "localhost"])`, same-origin `Origin` check on `POST`, and `Cache-Control: no-store`

## Minimal live dashboard

```python
from localpane import LocalPane, push

# Producer CLI (stdlib-only, fast):
push("build-monitor", key="./my-app", payload={"passed": 42, "failed": 0})

# Companion UI server:
pane = LocalPane("build-monitor", key="./my-app", static_dir="./ui")
pane.run(open=True)
```

## Custom FastAPI-style endpoints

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

## CLI

```bash
localpane push --app build-monitor --key ./my-app < status.json
localpane serve --app build-monitor --key ./my-app --static ./ui --open
```

> **Security note:** `localpane` binds to `127.0.0.1` with `TrustedHostMiddleware` and rejects cross-origin `Origin` headers on `POST`, but any local process on the machine can `POST` to the loopback port.
