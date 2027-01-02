# localpane

Give any CLI tool or script a live localhost browser UI. Push JSON state per `key` to get a stable URL, live SSE updates, and recent history in one shared server per app.

```bash
localpane push build-monitor --key ./my-app --static ./ui --open < status.json
localpane status build-monitor
localpane stop build-monitor
```

From Python, push state without importing the web server:

```python
from localpane import push

res = push("build-monitor", {"title": "Run 42", "passed": 42}, key="./my-app")
print(res.url)
```

Add custom routes when your UI needs live backend endpoints:

```python
from starlette.requests import Request
from starlette.responses import JSONResponse
from localpane import LocalPane

pane = LocalPane("build-monitor", static_dir="./ui", history_limit=10)

@pane.get("/api/summary")
def summary(request: Request) -> JSONResponse:
    return JSONResponse({"meta": request.state.instance.meta})

pane.run(key="./my-app", open=True)
```

## Writing a UI

Static files live under `/p/<pane_id>/`. Use relative URLs in HTML and JS:

- `GET api/state` (optional `?id=<entry_id>`) returns current state and history.
- `POST api/state` saves JSON and broadcasts an SSE `"state"` event.
- `GET events` streams scoped `"state"` updates.
- Custom `@pane.get(...)` / `@pane.post(...)` handlers receive `request.state.instance` (`pane_id`, `key`, `meta`).

## Installation

Install from this repository with [`uv`](https://docs.astral.sh/uv/):

```bash
uv tool install --editable ./packages/localpane
uv add --editable ./packages/localpane
```

> **Security:** The server binds to `127.0.0.1` and blocks cross-site browser writes, though any local process can `POST` to `api/state`.
