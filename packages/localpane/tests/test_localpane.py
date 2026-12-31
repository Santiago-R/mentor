"""Unit and integration tests for localpane."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock
from urllib.request import urlopen

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from localpane import LocalPane, PushError, find_server, push, spawn_detached
from localpane.store import HistoryStore, read_server_state, server_state_path, sweep_stale_servers, write_json_atomic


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

    def test_push_import_stays_stdlib_only(self) -> None:
        code = (
            "import sys; "
            "from localpane import push, find_server, spawn_detached, PushError, PushResult, ServerInfo, cache_root; "
            "bad = [m for m in ('starlette', 'uvicorn', 'sse_starlette') if m in sys.modules]; "
            "assert not bad, f'unexpected heavy imports: {bad}'"
        )
        subprocess.run([sys.executable, "-c", code], check=True, text=True, capture_output=True)

    def test_routes_exact_origin_cache_and_reuse_across_lifespans(self) -> None:
        pane = LocalPane(
            "build-monitor",
            key="proj-a",
            static_dir=self.static_dir,
            cache_dir=self.cache_dir,
            idle_timeout=0,
        )

        @pane.get("/api/ping")
        async def ping():
            return {"ok": True}

        @pane.get("/api/echo")
        def echo(request: Request):
            q = request.query_params.get("q", "")
            if not q:
                raise HTTPException(400, "Missing q")
            return PlainTextResponse(f"echo:{q}")

        @pane.post("/api/items")
        async def items(request: Request):
            return [await request.json()]

        with TestClient(pane, base_url="http://127.0.0.1") as client:
            self.assertEqual(client.get("/api/ping").json(), {"ok": True})
            self.assertEqual(client.get("/api/echo?q=hi").text, "echo:hi")
            err = client.get("/api/echo")
            self.assertEqual((err.status_code, err.json()), (400, {"detail": "Missing q"}))
            self.assertEqual(client.post("/api/items", json={"n": 1}).json(), [{"n": 1}])

            # Static HTML and vendor assets let StaticFiles handle caching; /api/* and /events are no-store.
            self.assertEqual(client.get("/api/state").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get("/vendor/lib.js").headers.get("Cache-Control"), "no-store")

            # Exact same-origin checks cover custom mutating routes, cross-port localhost, and prefix spoofs.
            for bad_origin in ("https://evil.example", "http://localhost:9999", "http://localhost:.evil.com"):
                self.assertEqual(
                    client.post("/api/state", json={"passed": 1}, headers={"Origin": bad_origin}).status_code,
                    403,
                )
                self.assertEqual(
                    client.post("/api/items", json={"n": 1}, headers={"Origin": bad_origin}).status_code,
                    403,
                )
            # Same-origin browser request passes; non-JSON Content-Type is rejected.
            self.assertEqual(
                client.post("/api/state", json={"passed": 7}, headers={"Origin": "http://127.0.0.1"}).status_code,
                200,
            )
            self.assertEqual(
                client.post(
                    "/api/state",
                    content='{"passed": 9}',
                    headers={"Content-Type": "text/plain"},
                ).status_code,
                415,
            )
            self.assertEqual(client.post("/api/state", json={"passed": 10}).status_code, 200)
            self.assertEqual(client.get("/api/state", headers={"Host": "evil.example"}).status_code, 400)
            self.assertEqual(client.get("/api/state").json()["state"], {"passed": 10})

        # Second lifespan on the same LocalPane works cleanly with fresh event-loop primitives.
        with TestClient(pane, base_url="http://127.0.0.1") as client2:
            self.assertEqual(client2.post("/api/state", json={"passed": 11}).status_code, 200)
            self.assertEqual(client2.get("/api/state").json()["state"], {"passed": 11})

        # Lifespan-less ASGI usage (e.g. mounted sub-app or bare TestClient) works without AttributeError.
        bare = TestClient(pane, base_url="http://127.0.0.1")
        self.assertEqual(bare.post("/api/state", json={"passed": 12}).status_code, 200)
        self.assertEqual(bare.get("/api/state").json()["state"], {"passed": 12})

    def test_store_sharing_same_tick_ids_migrate_and_stale_recovery(self) -> None:
        pane_a = LocalPane(
            "log-viewer",
            key="checkout-a",
            store_key="shared-bucket",
            history_limit=2,
            dedup_key=lambda d: d["name"].lower(),
            item_title=lambda d: d["name"],
            cache_dir=self.cache_dir,
            idle_timeout=0,
        )
        pane_b = LocalPane(
            "log-viewer",
            key="checkout-b",
            store_key="shared-bucket",
            history_limit=2,
            dedup_key=lambda d: d["name"].lower(),
            item_title=lambda d: d["name"],
            cache_dir=self.cache_dir,
            idle_timeout=0,
        )
        with TestClient(pane_a, base_url="http://127.0.0.1") as ca, TestClient(pane_b, base_url="http://127.0.0.1") as cb:
            id1 = ca.post("/api/state", json={"name": "Build", "v": 1}).json()["active_id"]
            ca.post("/api/state", json={"name": "Test", "v": 1})
            id2 = ca.post("/api/state", json={"name": "Build", "v": 2}).json()["active_id"]
            self.assertEqual(id2, id1)
            ca.post("/api/state", json={"name": "Lint", "v": 1})
            state_b = cb.get("/api/state").json()
            self.assertEqual([h["title"] for h in state_b["history"]], ["Lint", "Build"])

        # Pure read / no-op migrate on a missing DB must not create the file.
        hs = HistoryStore(self.tmp / "same-tick.db", limit=5)
        self.assertEqual(hs.read("old-key"), (None, "", []))
        self.assertEqual(hs.migrate("old-key", "new-key"), 0)
        self.assertFalse((self.tmp / "same-tick.db").exists())

        # Same-tick clock values must not collide when dedup_key is omitted.
        with mock.patch("localpane.store.time.time_ns", return_value=123456789):
            hs.record("old-key", {"title": "First"})
            hs.record("old-key", {"title": "Second"})
        _, _, meta = hs.read("old-key")
        self.assertEqual(len(meta), 2)
        self.assertEqual(hs.migrate("old-key", "new-key"), 2)
        _, _, old_meta = hs.read("old-key")
        _, _, new_meta = hs.read("new-key")
        self.assertEqual((len(old_meta), len(new_meta)), (0, 2))

        # Corrupt non-dict and bool port server state files return None without deleting disk evidence.
        bad_sf = server_state_path(self.cache_dir, "bad-key")
        bad_sf.parent.mkdir(parents=True, exist_ok=True)
        bad_sf.write_text("[]\n", encoding="utf-8")
        self.assertIsNone(read_server_state(bad_sf))
        self.assertTrue(bad_sf.exists())
        write_json_atomic(bad_sf, {"port": True, "url": "http://127.0.0.1:1/", "key": "bad-key"})
        self.assertIsNone(read_server_state(bad_sf))
        self.assertTrue(bad_sf.exists())

        # Stale server.json recovery in push().
        sf = server_state_path(self.cache_dir, "dead-key")
        write_json_atomic(sf, {"port": 1, "url": "http://127.0.0.1:1/", "key": "dead-key"})
        res = push("log-viewer", {"name": "Recovered"}, key="dead-key", cache_dir=self.cache_dir)
        self.assertEqual((res.status, res.running), ("saved", False))
        self.assertFalse(sf.exists())

    def test_push_timeout_fails_fast_and_spawn_cleans_up_bad_stdout(self) -> None:
        sf = server_state_path(self.cache_dir, "slow-key")
        write_json_atomic(sf, {"port": 12345, "url": "http://127.0.0.1:12345/", "key": "slow-key"})
        fake_server = mock.Mock(port=12345, url="http://127.0.0.1:12345/", key="slow-key", pid=None)
        with (
            mock.patch("localpane.client.find_server", return_value=fake_server),
            mock.patch("localpane.client._loopback_json", side_effect=TimeoutError("timed out")),
        ):
            with self.assertRaises(PushError):
                push("log-viewer", {"title": "Too Slow"}, key="slow-key", cache_dir=self.cache_dir)
        self.assertFalse((self.cache_dir / "state.db").exists())

        pid_file = self.tmp / "bad-child.pid"
        bad_script = (
            "import os, pathlib, sys, time; "
            f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
            "print('not-json-warning', flush=True); "
            "time.sleep(30)"
        )
        with self.assertRaises(RuntimeError):
            spawn_detached([sys.executable, "-c", bad_script], timeout=5.0)
        child_pid = int(pid_file.read_text(encoding="utf-8"))
        self.addCleanup(lambda: self._kill_pid(child_pid))
        with self.assertRaises(ProcessLookupError):
            os.kill(child_pid, 0)

    def test_recycled_port_does_not_corrupt_other_server_and_ignores_proxy(self) -> None:
        env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "xdg-sec")}
        proc_b = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "localpane.cli",
                "serve",
                "build-monitor",
                "--key",
                "repo-B",
                "--static",
                str(self.static_dir),
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: self._stop_proc(proc_b))
        assert proc_b.stdout is not None
        info_b = json.loads(proc_b.stdout.readline().strip())
        port_b = info_b["port"]

        # Simulate stale server file for repo-A pointing at repo-B's recycled port.
        cache_dir = Path(env["XDG_CACHE_HOME"]) / "build-monitor"
        sf_a = server_state_path(cache_dir, "repo-A")
        write_json_atomic(sf_a, {"port": port_b, "url": f"http://127.0.0.1:{port_b}/", "key": "repo-A"})
        res_a = push("build-monitor", {"title": "From A"}, key="repo-A", cache_dir=cache_dir)
        self.assertEqual((res_a.status, res_a.running), ("saved", False))
        self.assertFalse(sf_a.exists())

        with urlopen(f"http://127.0.0.1:{port_b}/api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {})

        # HTTP_PROXY must not break loopback find_server() or push().
        with mock.patch.dict(os.environ, {"http_proxy": "http://127.0.0.1:1", "HTTP_PROXY": "http://127.0.0.1:1", "no_proxy": "", "NO_PROXY": ""}):
            found = find_server("build-monitor", key="repo-B", cache_dir=cache_dir)
            self.assertIsNotNone(found)
            pushed = push("build-monitor", {"title": "Direct"}, key="repo-B", cache_dir=cache_dir)
            self.assertEqual((pushed.status, pushed.running, pushed.port), ("pushed", True, port_b))
        self._stop_proc(proc_b)

    def test_cli_daemon_reuse_push_sse_and_idle_exit(self) -> None:
        xdg = self.tmp / "xdg-daemon"
        env = {**os.environ, "XDG_CACHE_HOME": str(xdg)}
        started = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "serve",
                    "build-monitor",
                    "--key",
                    "proj-cli",
                    "--static",
                    str(self.static_dir),
                "--daemon",
                ],
                env=env,
                text=True,
                timeout=10,
            ).strip()
        )
        port, base_url = started["port"], started["url"]
        sf = server_state_path(xdg / "build-monitor", "proj-cli")
        info = read_server_state(sf)
        assert info is not None
        self.addCleanup(lambda: self._kill_pid(info.pid))
        self.assertEqual(started["reused"], False)

        # Second --daemon call reuses the running instance.
        reuse = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "serve",
                    "build-monitor",
                    "--key",
                    "proj-cli",
                    "--static",
                    str(self.static_dir),
                    "--daemon",
                ],
                env=env,
                text=True,
            ).strip()
        )
        self.assertEqual((reuse["port"], reuse["reused"]), (port, True))

        # Subscribe to SSE and push live via CLI.
        connected = threading.Event()
        got = threading.Event()
        received: dict[str, str] = {}

        def reader() -> None:
            try:
                with urlopen(f"{base_url}events", timeout=5) as resp:
                    for raw in resp:
                        ln = raw.decode("utf-8").rstrip("\r\n")
                        if ln == ": connected":
                            connected.set()
                        elif ln.startswith("event: "):
                            received["event"] = ln[7:]
                        elif ln.startswith("data: "):
                            received["data"] = ln[6:]
                            got.set()
            except OSError:
                return

        threading.Thread(target=reader, daemon=True).start()
        self.assertTrue(connected.wait(timeout=3))

        pane = LocalPane("build-monitor", key="proj-cli", cache_dir=xdg / "build-monitor")
        pushed = pane.push({"passed": 99, "failed": 0})
        self.assertEqual((pushed.status, pushed.running, pushed.port), ("pushed", True, port))
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual(received["event"], "state")
        self.assertEqual(json.loads(received["data"])["state"], {"passed": 99, "failed": 0})

        # Offline CLI push saves without starting a server; --static auto-starts and reuses.
        offline = json.loads(
            subprocess.run(
                [sys.executable, "-m", "localpane.cli", "push", "build-monitor", "--key", "cli-offline"],
                input=json.dumps({"step": "offline"}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        self.assertEqual(offline, {"status": "saved", "running": False})
        self.assertFalse(server_state_path(xdg / "build-monitor", "cli-offline").exists())

        auto1 = json.loads(
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "push",
                    "build-monitor",
                    "--key",
                    "cli-auto",
                    "--static",
                    str(self.static_dir),
                ],
                input=json.dumps({"step": 1}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        auto_info = read_server_state(server_state_path(xdg / "build-monitor", "cli-auto"))
        assert auto_info is not None
        self.addCleanup(lambda: self._kill_pid(auto_info.pid))
        self.assertEqual((auto1["status"], auto1["running"], auto1["reused"]), ("pushed", True, False))
        with urlopen(f"{auto1['url']}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {"step": 1})

        auto2 = json.loads(
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "push",
                    "build-monitor",
                    "--key",
                    "cli-auto",
                    "--static",
                    str(self.static_dir),
                ],
                input=json.dumps({"step": 2}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
                timeout=10,
            ).stdout
        )
        self.assertEqual(
            (auto2["status"], auto2["running"], auto2["reused"], auto2["port"]),
            ("pushed", True, True, auto1["port"]),
        )
        with urlopen(f"{auto2['url']}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {"step": 2})

        # Idle auto-exit after SSE disconnect on a fresh foreground server.
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "localpane.cli",
                "serve",
                "build-monitor",
                "--key",
                "idle-proj",
                "--static",
                str(self.static_dir),
                "--idle-timeout",
                "0.4",
            ],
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

    def test_stale_server_sweep_preserves_live_locks_and_history(self) -> None:
        hs = HistoryStore(self.cache_dir / "state.db", limit=5)
        hs.record("proj-saved", {"title": "Saved Lesson"})

        dead_proc = subprocess.Popen([sys.executable, "-c", "pass"])
        dead_pid = dead_proc.pid
        dead_proc.wait(timeout=5)

        dead_sf = server_state_path(self.cache_dir, "dead-key")
        corrupt_sf = server_state_path(self.cache_dir, "corrupt-key")
        live_sf = server_state_path(self.cache_dir, "live-key")
        no_pid_sf = server_state_path(self.cache_dir, "no-pid-key")
        excluded_sf = server_state_path(self.cache_dir, "excluded-key")
        lock_file = self.cache_dir / "servers" / "keep.lock"

        write_json_atomic(dead_sf, {"port": 1, "url": "http://127.0.0.1:1/", "key": "dead-key", "pid": dead_pid})
        corrupt_sf.parent.mkdir(parents=True, exist_ok=True)
        corrupt_sf.write_text("{bad\n", encoding="utf-8")
        write_json_atomic(live_sf, {"port": 2, "url": "http://127.0.0.1:2/", "key": "live-key", "pid": os.getpid()})
        write_json_atomic(no_pid_sf, {"port": 3, "url": "http://127.0.0.1:3/", "key": "no-pid-key"})
        write_json_atomic(
            excluded_sf,
            {"port": 4, "url": "http://127.0.0.1:4/", "key": "excluded-key", "pid": dead_pid},
        )
        lock_file.write_bytes(b"")

        if os.name == "nt":
            with mock.patch("localpane.store.pid_alive", side_effect=lambda pid: pid != dead_pid):
                removed = sweep_stale_servers(self.cache_dir, exclude=excluded_sf)
        else:
            removed = sweep_stale_servers(self.cache_dir, exclude=excluded_sf)

        self.assertEqual(removed, 1)
        self.assertFalse(dead_sf.exists())
        self.assertTrue(corrupt_sf.exists())
        self.assertTrue(live_sf.exists())
        self.assertTrue(no_pid_sf.exists())
        self.assertTrue(excluded_sf.exists())
        self.assertTrue(lock_file.exists())
        payload, _, _ = hs.read("proj-saved")
        self.assertEqual(payload, {"title": "Saved Lesson"})

        # find_server() drops a dead-PID pointer without opening a loopback socket.
        if os.name != "nt":
            dead_find_sf = server_state_path(self.cache_dir, "dead-find")
            write_json_atomic(
                dead_find_sf,
                {"port": 6, "url": "http://127.0.0.1:6/", "key": "dead-find", "pid": dead_pid},
            )
            with mock.patch("localpane.client._loopback_json", side_effect=AssertionError("should not connect")):
                self.assertIsNone(find_server("build-monitor", key="dead-find", cache_dir=self.cache_dir))
            self.assertFalse(dead_find_sf.exists())

        # End-to-end resume & sibling preservation on daemon startup.
        xdg = self.tmp / "xdg-sweep"
        env = {**os.environ, "XDG_CACHE_HOME": str(xdg)}
        app_cache = xdg / "build-monitor"

        live_started = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "serve",
                    "build-monitor",
                    "--key",
                    "proj-live",
                    "--static",
                    str(self.static_dir),
                    "--daemon",
                ],
                env=env,
                text=True,
                timeout=10,
            ).strip()
        )
        live_server_file = server_state_path(app_cache, "proj-live")
        live_info = read_server_state(live_server_file)
        assert live_info is not None
        self.addCleanup(lambda: self._kill_pid(live_info.pid))

        resume_store = HistoryStore(app_cache / "state.db", limit=5)
        resume_store.record("proj-resume", {"title": "Cached Before Restart"})
        crashed_sf = server_state_path(app_cache, "proj-crashed")
        write_json_atomic(
            crashed_sf,
            {"port": 5, "url": "http://127.0.0.1:5/", "key": "proj-crashed", "pid": dead_pid},
        )

        resume_started = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "serve",
                    "build-monitor",
                    "--key",
                    "proj-resume",
                    "--static",
                    str(self.static_dir),
                    "--daemon",
                ],
                env=env,
                text=True,
                timeout=10,
            ).strip()
        )
        resume_server_file = server_state_path(app_cache, "proj-resume")
        resume_info = read_server_state(resume_server_file)
        assert resume_info is not None
        self.addCleanup(lambda: self._kill_pid(resume_info.pid))

        if os.name != "nt":
            self.assertFalse(crashed_sf.exists())
        self.assertTrue(live_server_file.exists())
        with urlopen(f"{live_started['url']}api/state", timeout=3) as resp:
            self.assertEqual(resp.status, 200)
        with urlopen(f"{resume_started['url']}api/state", timeout=3) as resp:
            self.assertEqual(json.loads(resp.read().decode("utf-8"))["state"], {"title": "Cached Before Restart"})


if __name__ == "__main__":
    unittest.main()
