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
from typing import Any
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
from localpane.store import HistoryStore, SCHEMA_VERSION, read_server_state, server_state_path, write_json_atomic


class LocalPaneTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.cache_dir = self.tmp / "cache"
        self.static_dir = self.tmp / "ui"
        self.static_dir.mkdir()
        (self.static_dir / "index.html").write_text("<h1>Build Monitor</h1>\n", encoding="utf-8")
        vendor = self.static_dir / "vendor"
        vendor.mkdir()
        (vendor / "lib.js").write_text("console.log('ok');\n", encoding="utf-8")

    def _stop_proc(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
                if proc.stdout:
                    proc.stdout.close()
                if proc.stderr:
                    proc.stderr.close()
                self.fail("Server did not exit cleanly within 2s after SIGTERM")
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()

    def _kill_pid(self, pid: int | None) -> None:
        if pid is None or pid <= 0:
            return
        try:
            os.kill(pid, 15)
        except OSError:
            pass

    def _start_thread_server(self, pane: LocalPane) -> tuple[int, str]:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.listen(128)
        server = uvicorn.Server(
            uvicorn.Config(pane.build_app(), host="127.0.0.1", port=port, log_level="warning", access_log=False)
        )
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

    def _cli(
        self,
        *args: str,
        env: dict[str, str],
        stdin: str | None = None,
        check: bool = True,
        timeout: float = 10.0,
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "localpane.cli", *args],
            input=stdin,
            env=env,
            text=True,
            capture_output=True,
            check=check,
            timeout=timeout,
        )

    def _open_sse(self, url: str) -> tuple[threading.Event, threading.Event, list[dict[str, str]]]:
        connected = threading.Event()
        got = threading.Event()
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
            "from localpane import ("
            "  push, find_server, start_detached, stop_server, PushError, PushResult, StartResult, "
            "  ServerInfo, PaneInstance, cache_root, pane_id_for_key, pane_path"
            "); "
            "assert 'spawn_detached' not in localpane.__all__; "
            "bad = [m for m in ('starlette', 'uvicorn', 'sse_starlette') if m in sys.modules]; "
            "assert not bad, f'unexpected heavy imports: {bad}'"
        )
        subprocess.run([sys.executable, "-c", code], check=True, text=True, capture_output=True)

    def test_routes_mount_security_and_cache(self) -> None:
        pane = LocalPane("build-monitor", static_dir=self.static_dir, cache_dir=self.cache_dir, idle_timeout=0)
        inst = pane.register("proj-a", meta={"tag": "v1"})
        pp = pane_path(inst.pane_id)

        @pane.get("/api/ping")
        async def ping(request: Request) -> JSONResponse:
            return JSONResponse({"ok": True, "pane_id": request.state.instance.pane_id, "meta": request.state.instance.meta})

        @pane.get("/api/echo")
        def echo(request: Request) -> PlainTextResponse:
            q = request.query_params.get("q", "")
            if not q:
                raise HTTPException(400, "Missing q")
            return PlainTextResponse(f"echo:{q}")

        @pane.post("/api/items")
        async def items(request: Request) -> JSONResponse:
            return JSONResponse([await request.json()])

        with TestClient(pane, base_url="http://127.0.0.1") as client:
            for missing in ("/", "/index.html", "/p/unknown/", "/p/unknown/api/state", "/p/unknown/api/ping"):
                self.assertEqual(client.get(missing).status_code, 404)

            health = client.get("/api/health")
            self.assertEqual((health.status_code, health.json()), (200, {"app": "build-monitor"}))
            self.assertEqual(health.headers.get("Cache-Control"), "no-store")

            redir = client.get(f"/p/{inst.pane_id}", follow_redirects=False)
            self.assertEqual(redir.status_code, 307)
            self.assertTrue(redir.headers["location"].endswith(pp))
            self.assertIn("Build Monitor", client.get(pp).text)

            self.assertEqual(client.get(f"{pp}api/ping").json(), {"ok": True, "pane_id": inst.pane_id, "meta": {"tag": "v1"}})
            self.assertEqual(client.get(f"{pp}api/echo?q=hi").text, "echo:hi")
            err = client.get(f"{pp}api/echo")
            self.assertEqual((err.status_code, err.json()), (400, {"detail": "Missing q"}))
            self.assertEqual(client.post(f"{pp}api/items", json={"n": 1}).json(), [{"n": 1}])

            self.assertEqual(client.get(f"{pp}api/state").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get(f"{pp}vendor/lib.js").headers.get("Cache-Control"), "no-store")

            for bad_origin in ("https://evil.example", "http://localhost:9999", "http://localhost:.evil.com"):
                self.assertEqual(client.post(f"{pp}api/state", json={"passed": 1}, headers={"Origin": bad_origin}).status_code, 403)
                self.assertEqual(client.post(f"{pp}api/items", json={"n": 1}, headers={"Origin": bad_origin}).status_code, 403)
            self.assertEqual(client.post(f"{pp}api/state", json={"passed": 7}, headers={"Origin": "http://127.0.0.1"}).status_code, 200)
            self.assertEqual(client.post(f"{pp}api/state", content='{"passed": 9}', headers={"Content-Type": "text/plain"}).status_code, 415)
            self.assertEqual(client.get(f"{pp}api/state", headers={"Host": "evil.example"}).status_code, 400)
            self.assertEqual(client.get(f"{pp}api/state").json()["state"], {"passed": 7})

    def test_history_dedup_trim_and_stale_recovery(self) -> None:
        pane = LocalPane(
            "log-viewer",
            history_limit=2,
            dedup_key=lambda d: d["name"].lower(),
            item_title=lambda d: d["name"],
            cache_dir=self.cache_dir,
            idle_timeout=0,
        )
        inst = pane.register("checkout-a")

        with TestClient(pane, base_url="http://127.0.0.1") as client:
            pa = pane_path(inst.pane_id)
            id1 = client.post(f"{pa}api/state", json={"name": "Build", "v": 1}).json()["active_id"]
            client.post(f"{pa}api/state", json={"name": "Test", "v": 1})
            id2 = client.post(f"{pa}api/state", json={"name": "Build", "v": 2}).json()["active_id"]
            self.assertEqual(id2, id1)
            client.post(f"{pa}api/state", json={"name": "Lint", "v": 1})
            self.assertEqual([h["title"] for h in client.get(f"{pa}api/state").json()["history"]], ["Lint", "Build"])

        # Pure reads on a missing DB must not create the file.
        hs = HistoryStore(self.tmp / "same-tick.db", limit=5)
        self.assertIsNone(hs.get_instance("missing"))
        self.assertEqual(hs.read("missing-pane"), (None, "", []))
        self.assertFalse((self.tmp / "same-tick.db").exists())

        # Same-tick records must not collide.
        inst_same = hs.register_instance("same-pane")
        with mock.patch("localpane.store.time.time_ns", return_value=123456789):
            hs.record(inst_same.pane_id, {"title": "First"})
            hs.record(inst_same.pane_id, {"title": "Second"})
        self.assertEqual(len(hs.read(inst_same.pane_id)[2]), 2)

        # Corrupt server.json entries return None without deleting evidence.
        bad_sf = server_state_path(self.cache_dir)
        bad_sf.write_text("[]\n", encoding="utf-8")
        self.assertIsNone(read_server_state(bad_sf))
        write_json_atomic(bad_sf, {"port": True, "app": "log-viewer"})
        self.assertIsNone(read_server_state(bad_sf))
        self.assertTrue(bad_sf.exists())

        # Dead-port server.json is cleaned up and push() saves offline.
        write_json_atomic(bad_sf, {"port": 1, "app": "log-viewer"})
        res = push("log-viewer", {"name": "Recovered"}, key="dead-key", cache_dir=self.cache_dir)
        self.assertEqual((res.status, res.running, res.path), ("saved", False, pane_path(pane_id_for_key("dead-key"))))
        self.assertFalse(bad_sf.exists())

    def test_push_timeout_and_spawn_cleanup(self) -> None:
        sf = server_state_path(self.cache_dir)
        write_json_atomic(sf, {"port": 12345, "app": "log-viewer"})
        fake_server = mock.Mock(port=12345, app="log-viewer", pid=None)
        with (
            mock.patch("localpane.client.find_server", return_value=fake_server),
            mock.patch("localpane.client._loopback_json", side_effect=TimeoutError("timed out")),
        ):
            with self.assertRaises(PushError):
                push("log-viewer", {"title": "Too Slow"}, key="slow-key", cache_dir=self.cache_dir)
        self.assertEqual(HistoryStore(self.cache_dir / "state.db").read(pane_id_for_key("slow-key")), (None, "", []))

        pid_file = self.tmp / "bad-child.pid"
        bad_script = (
            "import os, pathlib, time; "
            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
            "print('not-json-warning', flush=True); time.sleep(30)"
        )
        with self.assertRaises(RuntimeError):
            _spawn_detached([sys.executable, "-c", bad_script], timeout=5.0)
        child_pid = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(lambda: self._kill_pid(child_pid))
        with self.assertRaises(ProcessLookupError):
            os.kill(child_pid, 0)

    def test_recycled_port_isolation_and_proxy_immunity(self) -> None:
        cache_a = self.tmp / "app-a"
        cache_b = self.tmp / "app-b"
        pane_b = LocalPane("app-b", static_dir=self.static_dir, cache_dir=cache_b, idle_timeout=0)
        inst_b = pane_b.register("repo-B")
        port_b, base_b = self._start_thread_server(pane_b)
        write_json_atomic(server_state_path(cache_b), {"port": port_b, "app": "app-b"})
        path_b = pane_path(inst_b.pane_id)

        sf_a = server_state_path(cache_a)
        write_json_atomic(sf_a, {"port": port_b, "app": "app-a"})
        res_a = push("app-a", {"title": "From A"}, key="repo-A", cache_dir=cache_a)
        self.assertEqual((res_a.status, res_a.running), ("saved", False))
        self.assertFalse(sf_a.exists())
        with urlopen(f"{base_b}{path_b.lstrip('/')}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {})

        with mock.patch.dict(
            os.environ,
            {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1", "no_proxy": "", "NO_PROXY": ""},
        ):
            self.assertIsNotNone(find_server("app-b", cache_dir=cache_b))
            pushed = push("app-b", {"title": "Direct"}, key="repo-B", cache_dir=cache_b)
            self.assertEqual((pushed.status, pushed.running, pushed.port, pushed.path), ("pushed", True, port_b, path_b))

    def test_cli_daemon_push_idle_and_bare_hub(self) -> None:
        xdg = self.tmp / "xdg-daemon"
        env = {**os.environ, "XDG_CACHE_HOME": str(xdg)}
        app_cache = xdg / "build-monitor"

        started = json.loads(
            self._cli("serve", "build-monitor", "--key", "proj-cli", "--static", str(self.static_dir), "--daemon", env=env).stdout
        )
        port, url, ppath = started["port"], started["url"], started["path"]
        info = read_server_state(server_state_path(app_cache))
        assert info is not None
        self.addCleanup(lambda: self._kill_pid(info.pid))
        self.assertFalse(started["reused"])

        reuse = json.loads(
            self._cli("serve", "build-monitor", "--key", "proj-cli", "--static", str(self.static_dir), "--daemon", env=env).stdout
        )
        self.assertEqual((reuse["port"], reuse["path"], reuse["reused"]), (port, ppath, True))

        st_running = json.loads(self._cli("status", "build-monitor", env=env).stdout)
        self.assertEqual((st_running["app"], st_running["running"], st_running["port"], st_running["pid"]), ("build-monitor", True, port, info.pid))

        connected, got, events = self._open_sse(f"{url}events")
        self.assertTrue(connected.wait(timeout=3))
        pushed = push("build-monitor", {"passed": 99}, key="proj-cli", cache_dir=app_cache)
        self.assertEqual((pushed.status, pushed.running, pushed.port, pushed.path), ("pushed", True, port, ppath))
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual((events[0]["event"], json.loads(events[0]["data"])["state"]), ("state", {"passed": 99}))

        stopped1 = json.loads(self._cli("stop", "build-monitor", env=env).stdout)
        self.assertEqual(stopped1, {"app": "build-monitor", "stopped": True})
        st_stopped = json.loads(self._cli("status", "build-monitor", env=env).stdout)
        self.assertEqual(st_stopped, {"app": "build-monitor", "running": False})
        stopped2 = json.loads(self._cli("stop", "build-monitor", env=env).stdout)
        self.assertEqual(stopped2, {"app": "build-monitor", "stopped": False})

        bad_open = self._cli("push", "offline-app", "--key", "cli-open", "--open", env=env, stdin='{"step":"no"}', check=False)
        self.assertNotEqual(bad_open.returncode, 0)
        self.assertIn("--open requires", bad_open.stderr)
        self.assertFalse((xdg / "offline-app" / "state.db").exists())

        offline = json.loads(self._cli("push", "offline-app", "--key", "cli-offline", env=env, stdin='{"step":"offline"}').stdout)
        self.assertEqual(offline, {"status": "saved", "running": False, "path": pane_path(pane_id_for_key("cli-offline"))})
        self.assertFalse(server_state_path(xdg / "offline-app").exists())

        auto1 = json.loads(
            self._cli("push", "auto-app", "--key", "cli-auto", "--static", str(self.static_dir), env=env, stdin='{"step":1}').stdout
        )
        auto_info = read_server_state(server_state_path(xdg / "auto-app"))
        assert auto_info is not None
        self.addCleanup(lambda: self._kill_pid(auto_info.pid))
        auto2 = json.loads(
            self._cli("push", "auto-app", "--key", "cli-auto", "--static", str(self.static_dir), env=env, stdin='{"step":2}').stdout
        )
        self.assertEqual((auto1["reused"], auto2["reused"], auto2["port"], auto2["path"]), (False, True, auto1["port"], auto1["path"]))
        with urlopen(f"{auto2['url']}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {"step": 2})

        proc = subprocess.Popen(
            [sys.executable, "-m", "localpane.cli", "serve", "idle-app", "--key", "idle-proj", "--static", str(self.static_dir), "--idle-timeout", "0.4"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: self._stop_proc(proc))
        assert proc.stdout is not None
        idle_url = json.loads(proc.stdout.readline().strip())["url"]
        with urlopen(f"{idle_url}events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")
        self.assertEqual(proc.wait(timeout=3), 0)

        self.assertEqual(self._cli("serve", "build-monitor", "--daemon", env=env, check=False).returncode, 2)

        bare = subprocess.Popen(
            [sys.executable, "-m", "localpane.cli", "serve", "bare-hub-app", "--static", str(self.static_dir)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: self._stop_proc(bare))
        assert bare.stdout is not None
        bare_info = json.loads(bare.stdout.readline().strip())
        self.assertEqual(("port" in bare_info, bare_info["reused"], "url" in bare_info), (True, False, False))
        self._stop_proc(bare)

    def test_scoped_sse_and_port_mismatch(self) -> None:
        pane = LocalPane("scoped-app", cache_dir=self.cache_dir, idle_timeout=0)
        port, base_url = self._start_thread_server(pane)
        write_json_atomic(server_state_path(self.cache_dir), {"port": port, "app": "scoped-app"})

        inst_a = pane.register("pane-a")
        inst_b = pane.register("pane-b")
        pa, pb = pane_path(inst_a.pane_id), pane_path(inst_b.pane_id)

        with self.assertRaises(HTTPError) as ctx:
            urlopen(f"{base_url}p/missing/events", timeout=3)
        self.assertEqual(ctx.exception.code, 404)

        conn_a, got_a, events_a = self._open_sse(f"{base_url}{pa.lstrip('/')}events")
        conn_b, got_b, events_b = self._open_sse(f"{base_url}{pb.lstrip('/')}events")
        self.assertTrue(conn_a.wait(timeout=3) and conn_b.wait(timeout=3))

        res_b = push("scoped-app", {"title": "B1"}, key="pane-b", cache_dir=self.cache_dir)
        self.assertEqual((res_b.status, res_b.port, res_b.path), ("pushed", port, pb))
        self.assertTrue(got_b.wait(timeout=3))
        self.assertFalse(got_a.wait(timeout=0.25))
        msg_b = json.loads(events_b[0]["data"])
        self.assertEqual(msg_b["state"], {"title": "B1"})
        self.assertNotIn("store_key", msg_b)

        res_a = push("scoped-app", {"title": "A1"}, key="pane-a", cache_dir=self.cache_dir)
        self.assertEqual((res_a.status, res_a.port, res_a.path), ("pushed", port, pa))
        self.assertTrue(got_a.wait(timeout=3))
        msg_a = json.loads(events_a[0]["data"])
        self.assertEqual(msg_a["state"], {"title": "A1"})
        self.assertNotIn("store_key", msg_a)

        other_port = port + 1 if port < 65535 else port - 1
        with self.assertRaises(RuntimeError):
            pane.run(port=other_port, emit_json=False)
        with self.assertRaises(RuntimeError):
            start_detached("scoped-app", [sys.executable, "-c", "pass"], port=other_port, cache_dir=self.cache_dir)
        with self.assertRaises(RuntimeError):
            push("scoped-app", {"title": "X"}, key="pane-a", port=other_port, cache_dir=self.cache_dir)

    def test_schema_reset_app_validation_and_cold_start_race(self) -> None:
        # Invalid app names are rejected up front.
        for bad_app in ("", ".", "..", "../oops", "a/b", "a\\b", "a\x00b"):
            with self.assertRaises(ValueError):
                cache_root(bad_app)

        # Legacy user_version=0 DB with old store_key schema is reset cleanly.
        legacy_db = self.tmp / "legacy.db"
        conn = sqlite3.connect(legacy_db)
        conn.execute("CREATE TABLE items (store_key TEXT NOT NULL, payload_json TEXT NOT NULL)")
        conn.execute("CREATE TABLE instances (pane_id TEXT PRIMARY KEY, store_key TEXT NOT NULL)")
        conn.execute("INSERT INTO items VALUES ('old', '{}')")
        conn.commit()
        conn.close()

        hs = HistoryStore(legacy_db, limit=2)
        inst = hs.register_instance("fresh-key")
        hs.record(inst.pane_id, {"title": "New"})
        self.assertEqual(hs.read(inst.pane_id)[0], {"title": "New"})
        conn = sqlite3.connect(legacy_db)
        try:
            ver = conn.execute("PRAGMA user_version").fetchone()[0]
            cols = [r[1] for r in conn.execute("PRAGMA table_info(items)").fetchall()]
        finally:
            conn.close()
        self.assertEqual(ver, SCHEMA_VERSION)
        self.assertIn("pane_id", cols)
        self.assertNotIn("store_key", cols)

        # Cold-start push routes through the hub (hub's history_limit/dedup_key apply, and reused=True still broadcasts).
        race_cache = self.tmp / "race-cache"
        pane = LocalPane(
            "race-app",
            history_limit=2,
            dedup_key=lambda d: d["title"].lower(),
            item_title=lambda d: d["title"],
            cache_dir=race_cache,
            idle_timeout=0,
        )
        race_inst = pane.register("race-key")
        port, base_url = self._start_thread_server(pane)
        rp = pane_path(race_inst.pane_id)

        conn_sse, got_sse, events_sse = self._open_sse(f"{base_url}{rp.lstrip('/')}events")
        self.assertTrue(conn_sse.wait(timeout=3))

        with (
            mock.patch("localpane.client._find_matching_server", return_value=None),
            mock.patch("localpane.client._spawn_detached", return_value={"port": port, "reused": True}) as spawn_mock,
        ):
            r1 = push("race-app", {"title": "One", "v": 1}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
            r2 = push("race-app", {"title": "Two", "v": 1}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
            r3 = push("race-app", {"title": "One", "v": 2}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
            r4 = push("race-app", {"title": "Three", "v": 1}, key="race-key", cache_dir=race_cache, start_argv=["dummy"])
        self.assertEqual(spawn_mock.call_count, 4)
        self.assertEqual((r1.status, r1.port, r1.reused, r4.reused), ("pushed", port, True, True))
        self.assertTrue(got_sse.wait(timeout=3))
        self.assertEqual(json.loads(events_sse[0]["data"])["state"], {"title": "One", "v": 1})
        with urlopen(f"{base_url}{rp.lstrip('/')}api/state", timeout=3) as resp:
            self.assertEqual([h["title"] for h in json.loads(resp.read().decode("utf-8"))["history"]], ["Three", "One"])

        # start_detached returns a StartResult dataclass.
        started = start_detached(
            "start-res-app",
            [sys.executable, "-m", "localpane.cli", "serve", "start-res-app", "--port", "0", "--cache-dir", str(self.tmp / "sr-cache")],
            key="sr-key",
            cache_dir=self.tmp / "sr-cache",
        )
        self.assertIsInstance(started, StartResult)
        self.assertEqual((started.reused, started.path), (False, pane_path(pane_id_for_key("sr-key"))))
        self.assertTrue(stop_server("start-res-app", cache_dir=self.tmp / "sr-cache"))
        self.assertFalse(stop_server("start-res-app", cache_dir=self.tmp / "sr-cache"))


if __name__ == "__main__":
    unittest.main()
