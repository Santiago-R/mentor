"""Ephemeral companion server on localhost backed by Starlette and Uvicorn."""

from __future__ import annotations

import asyncio
import inspect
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

from localpane.client import find_server, push, spawn_detached
from localpane.store import (
    HistoryStore,
    PushResult,
    ServerInfo,
    cache_root,
    cleanup_server_state,
    server_lock,
    server_state_path,
    sweep_stale_servers,
    write_json_atomic,
)

STATE_PATH = "/api/state"
EVENTS_PATH = "/events"
EVENT_NAME = "state"
MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _is_async_callable(fn: Callable[..., Any]) -> bool:
    return inspect.iscoroutinefunction(fn) or (
        not inspect.isfunction(fn) and not inspect.ismethod(fn) and inspect.iscoroutinefunction(getattr(fn, "__call__", None))
    )


def _takes_request(fn: Callable[..., Any]) -> bool:
    return any(
        p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.VAR_POSITIONAL)
        for p in inspect.signature(fn).parameters.values()
    )


def _adapt_endpoint(fn: Callable[..., Any]):
    takes_request = _takes_request(fn)
    is_async = _is_async_callable(fn)

    async def endpoint(request: Request) -> Response:
        if is_async:
            result = await (fn(request) if takes_request else fn())
        else:
            result = await asyncio.to_thread(fn, request) if takes_request else await asyncio.to_thread(fn)
        if isinstance(result, Response):
            return result
        return JSONResponse(result)

    return endpoint


def _reset_runtime_state(state: Any) -> None:
    state.cond = asyncio.Condition()
    state.version = 0
    state.latest_payload = None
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
    """Decorator-driven ASGI companion server with live SSE and idle auto-exit."""

    def __init__(
        self,
        app: str,
        *,
        key: str = "default",
        store_key: str | None = None,
        static_dir: Path | str | None = None,
        history_limit: int = 1,
        dedup_key: Callable[[dict[str, Any]], str] | None = None,
        item_title: Callable[[dict[str, Any]], str] | None = None,
        idle_timeout: float = 1200.0,
        cache_dir: Path | str | None = None,
    ) -> None:
        self.app_name = app
        self.key = key
        self.store_key = store_key if store_key is not None else key
        self.static_dir = Path(static_dir) if static_dir is not None else None
        self.history_limit = max(1, history_limit)
        self.dedup_key = dedup_key
        self.item_title = item_title
        self.idle_timeout = idle_timeout
        self.cache_dir = cache_root(app, cache_dir=cache_dir)
        self._explicit_cache_dir = cache_dir
        self.server_file = server_state_path(self.cache_dir, key)
        self.history = HistoryStore(
            self.cache_dir / "state.db",
            limit=self.history_limit,
            dedup_key=dedup_key,
            item_title=item_title,
        )
        self._user_routes: list[BaseRoute] = []
        self._asgi_app: Starlette | None = None

    def find_server(self, *, timeout: float = 2.0) -> ServerInfo | None:
        return find_server(self.app_name, key=self.key, cache_dir=self._explicit_cache_dir, timeout=timeout)

    def start_detached(
        self,
        argv: list[str],
        *,
        port: int = 0,
        open: bool = False,
        emit_json: bool = True,
    ) -> dict[str, Any]:
        existing = self.find_server()
        if existing is not None and (port == 0 or existing.port == port):
            info: dict[str, Any] = {"port": existing.port, "url": existing.url, "reused": True}
        else:
            info = spawn_detached(argv)
        if open:
            webbrowser.open(info["url"])
        if emit_json:
            print(json.dumps(info), flush=True)
        return info

    def push(self, payload: dict[str, Any], *, start_argv: list[str] | None = None, timeout: float = 5.0) -> PushResult:
        return push(
            self.app_name,
            payload,
            key=self.key,
            store_key=self.store_key,
            dedup_key=self.dedup_key,
            item_title=self.item_title,
            history_limit=self.history_limit,
            cache_dir=self._explicit_cache_dir,
            start_argv=start_argv,
            timeout=timeout,
        )

    def route(self, path: str, *, methods: list[str] | None = None):
        def decorator(fn: Callable[..., Any]):
            self._user_routes.append(Route(path, _adapt_endpoint(fn), methods=methods or ["GET"]))
            self._asgi_app = None
            return fn

        return decorator

    def get(self, path: str):
        return self.route(path, methods=["GET"])

    def post(self, path: str):
        return self.route(path, methods=["POST"])

    def put(self, path: str):
        return self.route(path, methods=["PUT"])

    def delete(self, path: str):
        return self.route(path, methods=["DELETE"])

    def mount(self, path: str, asgi_app: Any) -> None:
        self._user_routes.append(Mount(path, app=asgi_app))
        self._asgi_app = None

    def _build_payload(self, payload: dict[str, Any], active_id: str, history: list[dict[str, str]]) -> dict[str, Any]:
        return {
            "state": payload,
            "active_id": active_id,
            "history": history,
            "instance_key": self.key,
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
                add_no_store = path.startswith("/api/") or path == EVENTS_PATH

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

        async def get_state(request: Request) -> JSONResponse:
            entry_id = request.query_params.get("id", "")
            try:
                payload, active_id, history = await asyncio.to_thread(pane.history.read, pane.store_key, entry_id)
            except (OSError, sqlite3.Error, ValueError) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to read state: {exc}") from exc
            if entry_id and payload is None:
                raise HTTPException(HTTPStatus.NOT_FOUND, "State not found")
            return JSONResponse(pane._build_payload(payload or {}, active_id, history))

        async def post_state(request: Request) -> JSONResponse:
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
                history, active_id = await asyncio.to_thread(pane.history.record, pane.store_key, body)
            except (OSError, sqlite3.Error, ValueError) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to save state: {exc}") from exc

            payload = pane._build_payload(body, active_id, history)
            state = request.app.state
            async with state.cond:
                state.latest_payload = payload
                state.version += 1
                state.cond.notify_all()
            return JSONResponse(payload)

        async def get_events(request: Request) -> EventSourceResponse:
            state = request.app.state

            async def event_generator():
                state.active_sse += 1
                state.no_clients_event.clear()
                seen = state.version
                try:
                    yield ServerSentEvent(comment="connected")
                    while True:
                        async with state.cond:
                            await state.cond.wait_for(lambda: state.version != seen)
                            seen = state.version
                            payload = state.latest_payload
                        if await request.is_disconnected():
                            return
                        yield JSONServerSentEvent(data=payload, event=EVENT_NAME)
                finally:
                    state.active_sse -= 1
                    state.last_activity = time.monotonic()
                    if state.active_sse == 0:
                        state.no_clients_event.set()

            return EventSourceResponse(event_generator(), ping=15, sep="\n")

        routes: list[BaseRoute] = [
            Route(STATE_PATH, get_state, methods=["GET"]),
            Route(STATE_PATH, post_state, methods=["POST"]),
            Route(EVENTS_PATH, get_events, methods=["GET"]),
            *self._user_routes,
        ]
        if self.static_dir is not None:
            routes.append(Mount("/", app=StaticFiles(directory=self.static_dir, html=True)))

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

    def run(self, *, port: int = 0, open: bool = False, emit_json: bool = True) -> ServerInfo | None:
        if self.static_dir is not None and not self.static_dir.is_dir():
            raise FileNotFoundError(f"static directory does not exist: {self.static_dir}")

        sock: socket.socket | None = None
        bound_port = 0
        url = ""
        with server_lock(self.cache_dir, self.key):
            existing = self.find_server()
            if existing is not None and (port == 0 or existing.port == port):
                if open:
                    webbrowser.open(existing.url)
                if emit_json:
                    print(json.dumps({"port": existing.port, "url": existing.url, "reused": True}), flush=True)
                return existing

            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                if os.name != "nt":
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.bind(("127.0.0.1", port))
                sock.listen(128)
                bound_port = sock.getsockname()[1]
                url = f"http://127.0.0.1:{bound_port}/"
                write_json_atomic(
                    self.server_file,
                    {"port": bound_port, "url": url, "key": self.key, "pid": os.getpid()},
                )
            except Exception:
                sock.close()
                raise

        sweep_stale_servers(self.cache_dir, exclude=self.server_file)

        detached = os.environ.get("_LOCALPANE_DETACHED") == "1"

        def on_ready() -> None:
            if emit_json:
                print(json.dumps({"port": bound_port, "url": url, "reused": False}), flush=True)
            if detached:
                _detach_stdio()
            if open:
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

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
