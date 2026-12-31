"""FastAPI-style ephemeral companion server on localhost backed by Starlette and Uvicorn."""

from __future__ import annotations

import asyncio
import inspect
import json
import sqlite3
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
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Mount, Route
from starlette.staticfiles import StaticFiles

from localpane.client import find_server
from localpane.store import (
    HistoryStore,
    ServerInfo,
    cache_root,
    cleanup_server_state,
    server_state_path,
    write_json_atomic,
)

LOCAL_ORIGINS = ("http://127.0.0.1:", "http://localhost:")


def _adapt_endpoint(fn: Callable[..., Any]):
    takes_request = len(inspect.signature(fn).parameters) > 0
    is_async = inspect.iscoroutinefunction(fn)

    async def endpoint(request: Request) -> Response:
        if is_async:
            result = await (fn(request) if takes_request else fn())
        else:
            result = await asyncio.to_thread(fn, request) if takes_request else await asyncio.to_thread(fn)
        if isinstance(result, Response):
            return result
        return JSONResponse(result)

    return endpoint


class LocalPane:
    """Decorator-driven ASGI companion server with live SSE and idle auto-exit."""

    def __init__(
        self,
        app: str,
        *,
        key: str = "default",
        store_key: str | Callable[[], str] | None = None,
        static_dir: Path | str | None = None,
        state_path: str = "/api/state",
        events_path: str = "/events",
        event_name: str = "state",
        payload_key: str = "state",
        cached_prefixes: tuple[str, ...] = (),
        extra_meta: dict[str, Any] | Callable[[], dict[str, Any]] | None = None,
        dedup_key: Callable[[dict[str, Any]], str] | None = None,
        item_title: Callable[[dict[str, Any]], str] | None = None,
        history_limit: int = 1,
        idle_timeout: float = 1200.0,
        cache_dir: Path | str | None = None,
        cache_env_var: str | None = None,
        db_name: str = "state.db",
    ) -> None:
        self.app_name = app
        self.key = key
        self._store_key = store_key
        self.static_dir = Path(static_dir) if static_dir is not None else None
        self.state_path = state_path
        self.events_path = events_path
        self.event_name = event_name
        self.payload_key = payload_key
        self.cached_prefixes = cached_prefixes
        self._extra_meta = extra_meta
        self.idle_timeout = idle_timeout
        self.cache_dir = cache_root(app, cache_dir=cache_dir, env_var=cache_env_var)
        self._cache_env_var = cache_env_var
        self._explicit_cache_dir = cache_dir
        self.server_file = server_state_path(self.cache_dir, key)
        self.history = HistoryStore(
            self.cache_dir / db_name,
            limit=history_limit,
            dedup_key=dedup_key,
            item_title=item_title,
        )
        self._user_routes: list[BaseRoute] = []
        self._asgi_app: Starlette | None = None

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

    async def _resolve_store_key(self) -> str:
        if self._store_key is None:
            return self.key
        if callable(self._store_key):
            return await asyncio.to_thread(self._store_key)
        return self._store_key

    def _build_payload(self, payload: dict[str, Any], active_id: str, history: list[dict[str, str]]) -> dict[str, Any]:
        meta = self._extra_meta() if callable(self._extra_meta) else (self._extra_meta or {})
        return {
            self.payload_key: payload,
            "activeHistoryId": active_id,
            "history": history,
            "instanceKey": self.key,
            **meta,
        }

    def build_app(self) -> Starlette:
        if self._asgi_app is not None:
            return self._asgi_app

        cond = asyncio.Condition()
        version = 0
        latest_payload: dict[str, Any] | None = None
        active_sse = 0
        no_clients_event = asyncio.Event()
        no_clients_event.set()
        last_activity = time.monotonic()
        pane = self
        app_ref: dict[str, Starlette] = {}

        def touch_activity() -> None:
            nonlocal last_activity
            last_activity = time.monotonic()

        class ActivityAndNoStoreMiddleware:
            def __init__(self, asgi_app: Any) -> None:
                self.asgi_app = asgi_app

            async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
                if scope["type"] != "http":
                    await self.asgi_app(scope, receive, send)
                    return
                touch_activity()
                path = scope.get("path", "")
                add_no_store = not (pane.cached_prefixes and path.startswith(pane.cached_prefixes))

                async def send_wrapper(message: Any) -> None:
                    if add_no_store and message["type"] == "http.response.start":
                        MutableHeaders(raw=message.setdefault("headers", []))["Cache-Control"] = "no-store"
                    await send(message)

                await self.asgi_app(scope, receive, send_wrapper)

        async def watch_idle() -> None:
            while True:
                await no_clients_event.wait()
                remaining = pane.idle_timeout - (time.monotonic() - last_activity)
                if remaining <= 0:
                    if active_sse == 0:
                        on_idle = getattr(app_ref["app"].state, "on_idle", None)
                        if on_idle is not None:
                            on_idle()
                    return
                try:
                    await asyncio.sleep(remaining)
                except asyncio.CancelledError:
                    return

        @asynccontextmanager
        async def lifespan(_app: Starlette):
            idle_task = asyncio.create_task(watch_idle()) if pane.idle_timeout > 0 else None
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
            skey = await pane._resolve_store_key()
            try:
                payload, active_id, history = await asyncio.to_thread(pane.history.read, skey, entry_id)
            except (OSError, sqlite3.Error) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to read state: {exc}") from exc
            if entry_id and payload is None:
                raise HTTPException(HTTPStatus.NOT_FOUND, "State not found")
            return JSONResponse(pane._build_payload(payload or {}, active_id, history))

        async def post_state(request: Request) -> JSONResponse:
            nonlocal version, latest_payload
            origin = request.headers.get("origin", "")
            if origin and not origin.startswith(LOCAL_ORIGINS):
                raise HTTPException(HTTPStatus.FORBIDDEN, "Cross-origin requests are forbidden")
            try:
                body = await request.json()
            except (json.JSONDecodeError, ValueError) as exc:
                raise HTTPException(HTTPStatus.BAD_REQUEST, "Invalid JSON body") from exc
            if not isinstance(body, dict):
                raise HTTPException(HTTPStatus.BAD_REQUEST, "JSON root must be an object")

            skey = await pane._resolve_store_key()
            try:
                history, active_id = await asyncio.to_thread(pane.history.record, skey, body)
            except (OSError, sqlite3.Error) as exc:
                raise HTTPException(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unable to save state: {exc}") from exc

            payload = pane._build_payload(body, active_id, history)
            async with cond:
                latest_payload = payload
                version += 1
                cond.notify_all()
            return JSONResponse(payload)

        async def get_events(request: Request) -> EventSourceResponse:
            async def event_generator():
                nonlocal active_sse
                active_sse += 1
                no_clients_event.clear()
                seen = version
                try:
                    yield ServerSentEvent(comment="connected")
                    while True:
                        async with cond:
                            await cond.wait_for(lambda: version != seen)
                            seen = version
                            payload = latest_payload
                        if await request.is_disconnected():
                            return
                        yield JSONServerSentEvent(data=payload, event=pane.event_name)
                finally:
                    active_sse -= 1
                    touch_activity()
                    if active_sse == 0:
                        no_clients_event.set()

            return EventSourceResponse(event_generator(), ping=15, sep="\n")

        routes: list[BaseRoute] = [
            Route(self.state_path, get_state, methods=["GET"]),
            Route(self.state_path, post_state, methods=["POST"]),
            Route(self.events_path, get_events, methods=["GET"]),
            *self._user_routes,
        ]
        if self.static_dir is not None:
            routes.append(Mount("/", app=StaticFiles(directory=self.static_dir, html=True)))

        middleware = [
            Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"]),
            Middleware(ActivityAndNoStoreMiddleware),
        ]
        starlette_app = Starlette(
            routes=routes,
            middleware=middleware,
            exception_handlers={
                HTTPException: lambda _req, exc: JSONResponse({"detail": exc.detail}, status_code=exc.status_code),
            },
            lifespan=lifespan,
        )
        app_ref["app"] = starlette_app
        self._asgi_app = starlette_app
        return starlette_app

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        await self.build_app()(scope, receive, send)

    def run(self, *, port: int = 0, open: bool = False, emit_json: bool = True) -> ServerInfo | None:
        if port == 0:
            existing = find_server(
                self.app_name,
                key=self.key,
                state_path=self.state_path,
                cache_dir=self._explicit_cache_dir,
                cache_env_var=self._cache_env_var,
            )
            if existing is not None:
                if open:
                    webbrowser.open(existing.url)
                if emit_json:
                    print(json.dumps({"port": existing.port, "url": existing.url, "reused": True}), flush=True)
                return existing

        asgi_app = self.build_app()
        bound_holder: list[int] = []
        pane = self

        def on_started(bound_port: int) -> None:
            bound_holder.append(bound_port)
            url = f"http://127.0.0.1:{bound_port}/"
            write_json_atomic(pane.server_file, {"port": bound_port, "url": url, "key": pane.key})
            if emit_json:
                print(json.dumps({"port": bound_port, "url": url}), flush=True)
            if open:
                threading.Thread(target=webbrowser.open, args=(url,), daemon=True).start()

        class _LocalPaneServer(uvicorn.Server):
            async def startup(self, sockets: Any = None) -> None:
                await super().startup(sockets=sockets)
                on_started(self.servers[0].sockets[0].getsockname()[1])

        server = _LocalPaneServer(uvicorn.Config(asgi_app, host="127.0.0.1", port=port, log_level="warning", access_log=False))
        asgi_app.state.on_idle = lambda: setattr(server, "should_exit", True)
        try:
            server.run()
        finally:
            if bound_holder:
                cleanup_server_state(self.server_file, bound_holder[0])
        return None
