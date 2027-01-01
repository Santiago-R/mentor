"""Single-hub-per-app companion server on localhost backed by Starlette and Uvicorn."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sqlite3
import sys
import threading
import time
import webbrowser
from collections.abc import Callable
from contextlib import asynccontextmanager
from http import HTTPStatus
from pathlib import Path
from typing import Any

import uvicorn
from sse_starlette import EventSourceResponse, JSONServerSentEvent, ServerSentEvent
from starlette.applications import Starlette
from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from localpane.client import HEALTH_PATH, _find_matching_server
from localpane.store import (
    HistoryStore,
    PaneInstance,
    ServerInfo,
    cache_root,
    cleanup_server_state,
    pane_path,
    server_lock,
    server_state_path,
    write_json_atomic,
)

EVENT_NAME = "state"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _reset_runtime_state(state: Any) -> None:
    state.cond = asyncio.Condition()
    state.version = 0
    state.latest_by_key: dict[str, tuple[int, dict[str, Any]]] = {}
    state.active_sse = 0
    state.no_clients_event = asyncio.Event()
    state.no_clients_event.set()
    state.last_activity = time.monotonic()


def _detach_stdio() -> None:
    sys.stdout.flush()
    sys.stderr.flush()
    devnull_fd = os.open(os.devnull, os.O_RDWR)
    try:
        os.dup2(devnull_fd, 1)
        os.dup2(devnull_fd, 2)
    finally:
        os.close(devnull_fd)


class LocalPane:
    """Single-hub-per-app companion server hosting pane instances at /p/{pane_id}/."""

    def __init__(
        self,
        app: str,
        *,
        static_dir: Path | str | None = None,
        history_limit: int = 1,
        dedup_key: Callable[[dict[str, Any]], str] | None = None,
        item_title: Callable[[dict[str, Any]], str] | None = None,
        idle_timeout: float = 1200.0,
        cache_dir: Path | str | None = None,
    ) -> None:
        self.app_name = app
        self.static_dir = Path(static_dir) if static_dir is not None else None
        self.history_limit = max(1, history_limit)
        self.dedup_key = dedup_key
        self.item_title = item_title
        self.idle_timeout = idle_timeout
        self.cache_dir = cache_root(app, cache_dir=cache_dir)
        self._explicit_cache_dir = cache_dir
        self.server_file = server_state_path(self.cache_dir)
        self.history = HistoryStore(
            self.cache_dir / "state.db",
            limit=self.history_limit,
            dedup_key=dedup_key,
            item_title=item_title,
        )
        self._user_routes: list[BaseRoute] = []
        self._asgi_app: Starlette | None = None

    def register(
        self,
        key: str = "default",
        *,
        store_key: str | None = None,
        meta: dict[str, Any] | None = None,
        migrate_from: str | None = None,
    ) -> PaneInstance:
        return self.history.register_instance(key, store_key=store_key, meta=meta, migrate_from=migrate_from)

    def route(self, path: str, *, methods: list[str] | None = None):
        sub = path if path.startswith("/") else f"/{path}"

        def decorator(fn: Callable[..., Any]):
            self._user_routes.append(Route(sub, fn, methods=methods or ["GET"]))
            self._asgi_app = None
            return fn

        return decorator

    def get(self, path: str):
        return self.route(path, methods=["GET"])

    def post(self, path: str):
        return self.route(path, methods=["POST"])

    def _build_payload(
        self,
        inst: PaneInstance,
        payload: dict[str, Any],
        active_id: str,
        history: list[dict[str, str]],
    ) -> dict[str, Any]:
        return {
            "state": payload,
            "active_id": active_id,
            "history": history,
            "pane_id": inst.pane_id,
            "key": inst.key,
            "store_key": inst.store_key,
        }

    def build_app(self, *, _on_ready: Callable[[], None] | None = None) -> Starlette:
        pane = self

        class LocalPaneMiddleware:
            def __init__(self, asgi_app: Any) -> None:
                self.asgi_app = asgi_app

            async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
                if scope["type"] != "http":
                    await self.asgi_app(scope, receive, send)
                    return

                state = scope["app"].state
                state.last_activity = time.monotonic()
                method = scope.get("method", "GET")
                if method in MUTATING_METHODS:
                    headers = Headers(scope=scope)
                    origin = headers.get("origin", "")
                    host = headers.get("host", "")
                    if origin and origin.lower() != f"http://{host}".lower():
                        resp = JSONResponse({"detail": "Cross-origin requests are forbidden"}, status_code=HTTPStatus.FORBIDDEN)
                        await resp(scope, receive, send)
                        return

                path = scope.get("path", "")
                add_no_store = path == HEALTH_PATH or (path.startswith("/p/") and ("/api/" in path or path.endswith("/events")))

                async def send_wrapper(message: Any) -> None:
                    if add_no_store and message["type"] == "http.response.start":
                        MutableHeaders(raw=message.setdefault("headers", []))["Cache-Control"] = "no-store"
                    await send(message)

                await self.asgi_app(scope, receive, send_wrapper)

        async def watch_idle(state: Any) -> None:
            while True:
                await state.no_clients_event.wait()
                remaining = pane.idle_timeout - (time.monotonic() - state.last_activity)
                if remaining <= 0:
                    if state.active_sse == 0:
                        on_idle = getattr(state, "on_idle", None)
                        if on_idle is not None:
                            on_idle()
                        return
                    continue
                try:
                    await asyncio.sleep(remaining)
                except asyncio.CancelledError:
                    return

        @asynccontextmanager
        async def lifespan(app: Starlette):
            _reset_runtime_state(app.state)
            idle_task = asyncio.create_task(watch_idle(app.state)) if pane.idle_timeout > 0 else None
            if _on_ready is not None:
                _on_ready()
            try:
                yield
            finally:
                if idle_task is not None:
                    idle_task.cancel()
                    try:
                        await idle_task
                    except asyncio.CancelledError:
                        pass

        class PaneInstanceMiddleware:
            def __init__(self, asgi_app: Any) -> None:
                self.asgi_app = asgi_app

            async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
                if scope["type"] == "http":
                    pane_id = str(scope.get("path_params", {}).get("pane_id", ""))
                    inst = await asyncio.to_thread(pane.history.get_instance, pane_id)
                    if inst is None:
                        await JSONResponse({"detail": "Unknown pane"}, status_code=HTTPStatus.NOT_FOUND)(
                            scope, receive, send
                        )
                        return
                    scope.setdefault("state", {})["instance"] = inst
                await self.asgi_app(scope, receive, send)

        async def get_health(_request: Request) -> JSONResponse:
            return JSONResponse({"app": pane.app_name})

        async def get_state(request: Request) -> JSONResponse:
            inst: PaneInstance = request.state.instance
            entry_id = request.query_params.get("id", "")
            try:
                payload, active_id, history = await asyncio.to_thread(pane.history.read, inst.store_key, entry_id)
            except (OSError, sqlite3.Error, ValueError) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to read state: {exc}") from exc
            if entry_id and payload is None:
                raise HTTPException(HTTPStatus.NOT_FOUND, "State not found")
            return JSONResponse(pane._build_payload(inst, payload or {}, active_id, history))

        async def post_state(request: Request) -> JSONResponse:
            inst: PaneInstance = request.state.instance
            content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            if content_type != "application/json":
                raise HTTPException(HTTPStatus.UNSUPPORTED_MEDIA_TYPE, "Content-Type must be application/json")

            try:
                body = await request.json()
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(HTTPStatus.BAD_REQUEST, "Invalid JSON body") from exc
            if not isinstance(body, dict):
                raise HTTPException(HTTPStatus.BAD_REQUEST, "JSON root must be an object")

            try:
                history, active_id = await asyncio.to_thread(pane.history.record, inst.store_key, body)
            except (OSError, sqlite3.Error, ValueError) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to save state: {exc}") from exc

            payload = pane._build_payload(inst, body, active_id, history)
            state = request.app.state
            async with state.cond:
                state.version += 1
                state.latest_by_key[inst.store_key] = (state.version, payload)
                state.cond.notify_all()
            return JSONResponse(payload)

        async def get_events(request: Request) -> EventSourceResponse:
            initial: PaneInstance = request.state.instance
            pane_id = initial.pane_id
            state = request.app.state

            async def event_generator():
                state.active_sse += 1
                state.no_clients_event.clear()
                seen = state.version
                sent_version = state.version
                try:
                    yield ServerSentEvent(comment="connected")
                    while True:
                        async with state.cond:
                            await state.cond.wait_for(lambda: state.version != seen)
                            seen = state.version
                        inst = await asyncio.to_thread(pane.history.get_instance, pane_id)
                        if inst is None:
                            return
                        entry = state.latest_by_key.get(inst.store_key)
                        if entry is not None and entry[0] > sent_version:
                            sent_version = entry[0]
                            if await request.is_disconnected():
                                return
                            data = {**entry[1], "pane_id": inst.pane_id, "key": inst.key, "store_key": inst.store_key}
                            yield JSONServerSentEvent(data=data, event=EVENT_NAME)
                finally:
                    state.active_sse -= 1
                    state.last_activity = time.monotonic()
                    if state.active_sse == 0:
                        state.no_clients_event.set()

            return EventSourceResponse(event_generator(), ping=15, sep="\n")

        pane_routes: list[BaseRoute] = [
            Route("/api/state", get_state, methods=["GET"]),
            Route("/api/state", post_state, methods=["POST"]),
            Route("/events", get_events, methods=["GET"]),
            *self._user_routes,
        ]
        if self.static_dir is not None:
            pane_routes.append(Mount("/", app=StaticFiles(directory=self.static_dir, html=True)))

        routes: list[BaseRoute] = [
            Route(HEALTH_PATH, get_health, methods=["GET"]),
            Mount("/p/{pane_id:str}", routes=pane_routes, middleware=[Middleware(PaneInstanceMiddleware)]),
        ]

        middleware = [
            Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"]),
            Middleware(LocalPaneMiddleware),
        ]
        starlette_app = Starlette(
            routes=routes,
            middleware=middleware,
            exception_handlers={
                HTTPException: lambda _req, exc: JSONResponse({"detail": exc.detail}, status_code=exc.status_code),
            },
            lifespan=lifespan,
        )
        _reset_runtime_state(starlette_app.state)
        return starlette_app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if self._asgi_app is None:
            self._asgi_app = self.build_app()
        await self._asgi_app(scope, receive, send)

    def run(
        self,
        *,
        port: int = 0,
        key: str | None = None,
        store_key: str | None = None,
        meta: dict[str, Any] | None = None,
        migrate_from: str | None = None,
        open: bool = False,
        emit_json: bool = True,
    ) -> ServerInfo | None:
        if self.static_dir is not None and not self.static_dir.is_dir():
            raise FileNotFoundError(f"static directory does not exist: {self.static_dir}")

        display_path = ""
        if key is not None:
            inst = self.register(key, store_key=store_key, meta=meta, migrate_from=migrate_from)
            display_path = pane_path(inst.pane_id)

        def _startup_info(p: int, *, reused: bool) -> dict[str, Any]:
            if key is not None:
                return {"port": p, "path": display_path, "url": f"http://127.0.0.1:{p}{display_path}", "reused": reused}
            return {"port": p, "reused": reused}

        sock: socket.socket | None = None
        bound_port = 0
        with server_lock(self.cache_dir):
            existing = _find_matching_server(self.app_name, port=port, cache_dir=self._explicit_cache_dir)
            if existing is not None:
                info = _startup_info(existing.port, reused=True)
                if open and key is not None:
                    webbrowser.open(info["url"])
                if emit_json:
                    print(json.dumps(info), flush=True)
                return existing

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if os.name != "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
                sock.listen(128)
                bound_port = sock.getsockname()[1]
                write_json_atomic(
                    self.server_file,
                    {"port": bound_port, "app": self.app_name, "pid": os.getpid()},
                )
            except Exception:
                sock.close()
                raise

        detached = os.environ.get("_LOCALPANE_DETACHED") == "1"
        ready_info = _startup_info(bound_port, reused=False)

        def on_ready() -> None:
            if emit_json:
                print(json.dumps(ready_info), flush=True)
            if detached:
                _detach_stdio()
            if open and key is not None:
                threading.Thread(target=webbrowser.open, args=(ready_info["url"],), daemon=True).start()

        try:
            asgi_app = self.build_app(_on_ready=on_ready)
            server = uvicorn.Server(
                uvicorn.Config(asgi_app, host="127.0.0.1", port=bound_port, log_level="warning", access_log=False)
            )
            asgi_app.state.on_idle = lambda: setattr(server, "should_exit", True)
            server.run(sockets=[sock])
        finally:
            cleanup_server_state(self.server_file, bound_port, pid=os.getpid())
            sock.close()
        return None
