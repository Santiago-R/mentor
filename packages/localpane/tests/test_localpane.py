"""Unit and integration tests for localpane single-hub-per-app architecture."""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError
from urllib.request import urlopen

import uvicorn
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.testclient import TestClient

from localpane import (
    LocalPane,
    PushError,
    StartResult,
    cache_root,
    find_server,
    pane_id_for_key,
    pane_path,
    push,
    start_detached,
    stop_server,
)
from localpane.client import _spawn_detached
from localpane.store import SCHEMA_VERSION, HistoryStore, read_server_state, server_state_path, write_json_atomic


class LocalPaneTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.cache_dir = self.tmp / "cache"
        self.static_dir = self.tmp / "ui"
        self.static_dir.mkdir()
        (self.static_dir / "index.html").write_text("<h1>Build Monitor</h1>\n", encoding="utf-8")
        (self.static_dir / "vendor").mkdir()
        (self.static_dir / "vendor" / "lib.js").write_text("console.log('ok');\n", encoding="utf-8")

    def _start_thread_server(self, pane: LocalPane) -> tuple[int, str]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(pane.build_app(), host="127.0.0.1", port=port, log_level="warning", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()

        def stop() -> None:
            server.should_exit = True
            thread.join(timeout=3)
            sock.close()

        self.addCleanup(stop)
        deadline = time.monotonic() + 3.0
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(server.started)
        return port, f"http://127.0.0.1:{port}/"

    def _cli(self, *args: str, env: dict[str, str], stdin: str | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "localpane.cli", *args],
            input=stdin,
            env=env,
            text=True,
            capture_output=True,
            check=check,
            timeout=10,
        )

    def _open_sse(self, url: str) -> tuple[threading.Event, threading.Event, list[dict[str, str]]]:
        connected, got = threading.Event(), threading.Event()
        events: list[dict[str, str]] = []

        def reader() -> None:
            cur_event = ""
            try:
                with urlopen(url, timeout=5) as resp:
                    for raw in resp:
                        ln = raw.decode("utf-8").rstrip("\r\n")
                        if ln == ": connected":
                            connected.set()
                        elif ln.startswith("event: "):
                            cur_event = ln[7:]
                        elif ln.startswith("data: "):
                            events.append({"event": cur_event, "data": ln[6:]})
                            got.set()
            except OSError:
                return

        threading.Thread(target=reader, daemon=True).start()
        return connected, got, events

    def test_push_import_stays_stdlib_only(self) -> None:
        code = (
            "import sys, localpane; "
            "from localpane import push, find_server, start_detached, stop_server, PushError, PushResult, StartResult, "
            "ServerInfo, PaneInstance, cache_root, pane_id_for_key, pane_path; "
            "assert 'spawn_detached' not in localpane.__all__; "
            "assert not [m for m in ('starlette', 'uvicorn', 'sse_starlette') if m in sys.modules]"
        )
        subprocess.run([sys.executable, "-c", code], check=True, text=True, capture_output=True)

    def test_routes_security_and_store(self) -> None:
        for bad_app in ("", ".", "..", "../oops", "a/b", "a\\b", "a\x00b"):
            with self.assertRaises(ValueError):
                cache_root(bad_app)

        pane = LocalPane(
            "build-monitor",
            static_dir=self.static_dir,
            history_limit=2,
            dedup_key=lambda d: d["name"].lower(),
            item_title=lambda d: d["name"],
            cache_dir=self.cache_dir,
            idle_timeout=0,
        )
        inst = pane.register("proj-a", meta={"tag": "v1"})
        pp = pane_path(inst.pane_id)

        @pane.get("/api/ping")
        async def ping(request: Request) -> JSONResponse:
            return JSONResponse({"pane_id": request.state.instance.pane_id, "meta": request.state.instance.meta})

        @pane.get("/api/echo")
        def echo(request: Request) -> PlainTextResponse:
            q = request.query_params.get("q", "")
            if not q:
                raise HTTPException(400, "Missing q")
            return PlainTextResponse(f"echo:{q}")

        with TestClient(pane, base_url="http://127.0.0.1") as client:
            for missing in ("/", "/index.html", "/p/unknown/", "/p/unknown/api/state", "/p/unknown/api/ping"):
                self.assertEqual(client.get(missing).status_code, 404)
            health = client.get("/api/health")
            self.assertEqual((health.status_code, health.json(), health.headers.get("Cache-Control")), (200, {"app": "build-monitor"}, "no-store"))
            self.assertEqual(client.get(f"/p/{inst.pane_id}", follow_redirects=False).status_code, 307)
            self.assertIn("Build Monitor", client.get(pp).text)
            self.assertEqual(client.get(f"{pp}api/ping").json(), {"pane_id": inst.pane_id, "meta": {"tag": "v1"}})
            self.assertEqual(client.get(f"{pp}api/echo?q=hi").text, "echo:hi")
            self.assertEqual(client.get(f"{pp}api/echo").status_code, 400)
            self.assertEqual(client.get(f"{pp}api/state").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get(f"{pp}vendor/lib.js").headers.get("Cache-Control"), "no-store")

            for bad_origin in ("https://evil.example", "http://localhost:9999", "http://localhost:.evil.com"):
                self.assertEqual(client.post(f"{pp}api/state", json={"name": "X"}, headers={"Origin": bad_origin}).status_code, 403)
            self.assertEqual(client.post(f"{pp}api/state", content='{"name":"X"}', headers={"Content-Type": "text/plain"}).status_code, 415)
            self.assertEqual(client.get(f"{pp}api/state", headers={"Host": "evil.example"}).status_code, 400)

            id1 = client.post(f"{pp}api/state", json={"name": "Build", "v": 1}, headers={"Origin": "http://127.0.0.1"}).json()["active_id"]
            client.post(f"{pp}api/state", json={"name": "Test", "v": 1})
            self.assertEqual(client.post(f"{pp}api/state", json={"name": "Build", "v": 2}).json()["active_id"], id1)
            client.post(f"{pp}api/state", json={"name": "Lint", "v": 1})
            self.assertEqual([h["title"] for h in client.get(f"{pp}api/state").json()["history"]], ["Lint", "Build"])

        # Pure reads never create a DB; same-tick records do not collide.
        hs = HistoryStore(self.tmp / "same-tick.db", limit=5)
        self.assertIsNone(hs.get_instance("missing"))
        self.assertEqual(hs.read("missing-pane"), (None, "", []))
        self.assertFalse((self.tmp / "same-tick.db").exists())
        inst_same = hs.register_instance("same-pane")
        with mock.patch("localpane.store.time.time_ns", return_value=123456789):
            hs.record(inst_same.pane_id, {"title": "First"})
            hs.record(inst_same.pane_id, {"title": "Second"})
        self.assertEqual(len(hs.read(inst_same.pane_id)[2]), 2)

        # Legacy user_version=0 DB resets cleanly to SCHEMA_VERSION.
        legacy_db = self.tmp / "legacy.db"
        conn = sqlite3.connect(legacy_db)
        conn.execute("CREATE TABLE items (store_key TEXT NOT NULL, payload_json TEXT NOT NULL)")
        conn.execute("CREATE TABLE instances (pane_id TEXT PRIMARY KEY, store_key TEXT NOT NULL)")
        conn.commit()
        conn.close()
        lhs = HistoryStore(legacy_db, limit=2)
        li = lhs.register_instance("fresh")
        lhs.record(li.pane_id, {"title": "New"})
        self.assertEqual(lhs.read(li.pane_id)[0], {"title": "New"})
        with sqlite3.connect(legacy_db) as check_conn:
            self.assertEqual(check_conn.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertNotIn("store_key", [r[1] for r in check_conn.execute("PRAGMA table_info(items)").fetchall()])

    def test_recovery_timeout_proxy_and_race(self) -> None:
        # Corrupt server.json is ignored without deleting evidence; dead port cleans up and saves offline.
        bad_sf = server_state_path(self.cache_dir)
        bad_sf.parent.mkdir(parents=True, exist_ok=True)
        bad_sf.write_text("[]\n", encoding="utf-8")
        self.assertIsNone(read_server_state(bad_sf))
        write_json_atomic(bad_sf, {"port": True, "app": "log-viewer"})
        self.assertIsNone(read_server_state(bad_sf))
        self.assertTrue(bad_sf.exists())
        write_json_atomic(bad_sf, {"port": 1, "app": "log-viewer"})
        res = push("log-viewer", {"name": "Recovered"}, key="dead-key", cache_dir=self.cache_dir)
        self.assertEqual((res.status, res.running, res.path), ("saved", False, pane_path(pane_id_for_key("dead-key"))))
        self.assertFalse(bad_sf.exists())

        # Recycled-port isolation and proxy immunity.
        cache_a, cache_b = self.tmp / "app-a", self.tmp / "app-b"
        pane_b = LocalPane("app-b", static_dir=self.static_dir, cache_dir=cache_b, idle_timeout=0)
        path_b = pane_path(pane_b.register("repo-B").pane_id)
        port_b, base_b = self._start_thread_server(pane_b)
        write_json_atomic(server_state_path(cache_b), {"port": port_b, "app": "app-b"})
        sf_a = server_state_path(cache_a)
        write_json_atomic(sf_a, {"port": port_b, "app": "app-a"})
        self.assertEqual(push("app-a", {"title": "From A"}, key="repo-A", cache_dir=cache_a).status, "saved")
        self.assertFalse(sf_a.exists())
        with urlopen(f"{base_b}{path_b.lstrip('/')}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {})
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1", "no_proxy": "", "NO_PROXY": ""}):
            self.assertIsNotNone(find_server("app-b", cache_dir=cache_b))
            self.assertEqual(push("app-b", {"title": "Direct"}, key="repo-B", cache_dir=cache_b).status, "pushed")

        # Push timeout never writes offline; invalid startup output terminates spawned child.
        fake_server = mock.Mock(port=12345, app="log-viewer", pid=None)
        with mock.patch("localpane.client.find_server", return_value=fake_server), mock.patch("localpane.client._loopback_json", side_effect=TimeoutError):
            with self.assertRaises(PushError):
                push("log-viewer", {"title": "Slow"}, key="slow-key", cache_dir=self.cache_dir)
        self.assertEqual(HistoryStore(self.cache_dir / "state.db").read(pane_id_for_key("slow-key")), (None, "", []))

        pid_file = self.tmp / "bad-child.pid"
        bad_script = f"import os, pathlib, time; pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid())); print('not-json', flush=True); time.sleep(30)"
        with self.assertRaises(RuntimeError):
            _spawn_detached([sys.executable, "-c", bad_script], timeout=5.0)
        with self.assertRaises(ProcessLookupError):
            os.kill(int(pid_file.read_text(encoding="utf-8")), 0)

        # Cold-start push routes through hub (single write path; reused=True still broadcasts over SSE).
        race_cache = self.tmp / "race-cache"
        rpane = LocalPane("race-app", history_limit=2, dedup_key=lambda d: d["title"].lower(), item_title=lambda d: d["title"], cache_dir=race_cache, idle_timeout=0)
        rp = pane_path(rpane.register("race-key").pane_id)
        rport, rbase = self._start_thread_server(rpane)
        conn_sse, got_sse, events_sse = self._open_sse(f"{rbase}{rp.lstrip('/')}events")
        self.assertTrue(conn_sse.wait(timeout=3))
        with mock.patch("localpane.client._find_matching_server", return_value=None), mock.patch("localpane.client._spawn_detached", return_value={"port": rport, "reused": True}):
            r1 = push("race-app", {"title": "One", "v": 1}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
            push("race-app", {"title": "Two", "v": 1}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
            push("race-app", {"title": "One", "v": 2}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
            push("race-app", {"title": "Three", "v": 1}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
        self.assertEqual((r1.status, r1.reused), ("pushed", True))
        self.assertTrue(got_sse.wait(timeout=3))
        self.assertEqual(json.loads(events_sse[0]["data"])["state"], {"title": "One", "v": 1})
        with urlopen(f"{rbase}{rp.lstrip('/')}api/state", timeout=3) as resp:
            self.assertEqual([h["title"] for h in json.loads(resp.read().decode("utf-8"))["history"]], ["Three", "One"])

    def test_scoped_sse_and_port_mismatch(self) -> None:
        pane = LocalPane("scoped-app", cache_dir=self.cache_dir, idle_timeout=0)
        port, base_url = self._start_thread_server(pane)
        write_json_atomic(server_state_path(self.cache_dir), {"port": port, "app": "scoped-app"})
        pa, pb = pane_path(pane.register("pane-a").pane_id), pane_path(pane.register("pane-b").pane_id)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{base_url}p/missing/events", timeout=3)
        self.assertEqual(ctx.exception.code, 404)

        conn_a, got_a, events_a = self._open_sse(f"{base_url}{pa.lstrip('/')}events")
        conn_b, got_b, events_b = self._open_sse(f"{base_url}{pb.lstrip('/')}events")
        self.assertTrue(conn_a.wait(timeout=3) and conn_b.wait(timeout=3))

        push("scoped-app", {"title": "B1"}, key="pane-b", cache_dir=self.cache_dir)
        self.assertTrue(got_b.wait(timeout=3))
        self.assertFalse(got_a.wait(timeout=0.25))
        self.assertNotIn("store_key", json.loads(events_b[0]["data"]))
        push("scoped-app", {"title": "A1"}, key="pane-a", cache_dir=self.cache_dir)
        self.assertTrue(got_a.wait(timeout=3))
        self.assertEqual(json.loads(events_a[0]["data"])["state"], {"title": "A1"})

        other = port + 1 if port < 65535 else port - 1
        with self.assertRaises(RuntimeError):
            pane.run(port=other, emit_json=False)
        with self.assertRaises(RuntimeError):
            start_detached("scoped-app", [sys.executable, "-c", "pass"], port=other, cache_dir=self.cache_dir)
        with self.assertRaises(RuntimeError):
            push("scoped-app", {"title": "X"}, key="pane-a", port=other, cache_dir=self.cache_dir)

    def test_cli_lifecycle_and_idle_exit(self) -> None:
        xdg = self.tmp / "xdg"
        env = {**os.environ, "XDG_CACHE_HOME": str(xdg)}
        app_cache = xdg / "build-monitor"
        self.addCleanup(stop_server, "build-monitor", cache_dir=app_cache)

        started = start_detached(
            "build-monitor",
            [sys.executable, "-m", "localpane.cli", "serve", "build-monitor", "--static", str(self.static_dir), "--cache-dir", str(app_cache)],
            key="proj-cli",
            cache_dir=app_cache,
        )
        self.assertIsInstance(started, StartResult)
        self.assertFalse(started.reused)
        self.assertTrue(json.loads(self._cli("serve", "build-monitor", "--key", "proj-cli", "--static", str(self.static_dir), "--daemon", env=env).stdout)["reused"])
        self.assertEqual(json.loads(self._cli("status", "build-monitor", env=env).stdout)["port"], started.port)

        connected, got, events = self._open_sse(f"{started.url}events")
        self.assertTrue(connected.wait(timeout=3))
        push("build-monitor", {"passed": 99}, key="proj-cli", cache_dir=app_cache)
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual(json.loads(events[0]["data"])["state"], {"passed": 99})

        self.assertEqual(json.loads(self._cli("stop", "build-monitor", env=env).stdout), {"app": "build-monitor", "stopped": True})
        self.assertEqual(json.loads(self._cli("status", "build-monitor", env=env).stdout), {"app": "build-monitor", "running": False})
        self.assertEqual(json.loads(self._cli("stop", "build-monitor", env=env).stdout), {"app": "build-monitor", "stopped": False})

        bad_open = self._cli("push", "offline-app", "--key", "cli-open", "--open", env=env, stdin='{"step":"no"}', check=False)
        self.assertNotEqual(bad_open.returncode, 0)
        self.assertFalse((xdg / "offline-app" / "state.db").exists())
        offline = json.loads(self._cli("push", "offline-app", "--key", "cli-offline", env=env, stdin='{"step":"offline"}').stdout)
        self.assertEqual((offline["status"], offline["running"]), ("saved", False))

        self.addCleanup(stop_server, "auto-app", cache_dir=xdg / "auto-app")
        a1 = json.loads(self._cli("push", "auto-app", "--key", "k", "--static", str(self.static_dir), env=env, stdin='{"step":1}').stdout)
        a2 = json.loads(self._cli("push", "auto-app", "--key", "k", "--static", str(self.static_dir), env=env, stdin='{"step":2}').stdout)
        self.assertEqual((a1["reused"], a2["reused"], a2["port"]), (False, True, a1["port"]))
        with urlopen(f"{a2['url']}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {"step": 2})

        proc = subprocess.Popen(
            [sys.executable, "-m", "localpane.cli", "serve", "idle-app", "--key", "idle", "--static", str(self.static_dir), "--idle-timeout", "0.3"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: (proc.stdout and proc.stdout.close(), proc.stderr and proc.stderr.close()))
        assert proc.stdout is not None
        idle_url = json.loads(proc.stdout.readline().strip())["url"]
        with urlopen(f"{idle_url}events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")
        self.assertEqual(proc.wait(timeout=3), 0)


if __name__ == "__main__":
    unittest.main()
