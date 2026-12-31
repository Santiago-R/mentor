"""Unit and integration tests for localpane (generic dashboard examples)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import urlopen

from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.testclient import TestClient

from localpane import LocalPane, push
from localpane.store import server_state_path, write_json_atomic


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

    def test_push_import_stays_stdlib_only(self) -> None:
        out = subprocess.check_output(
            [
                sys.executable,
                "-c",
                "import sys; from localpane import push; print(any(m in sys.modules for m in ('starlette', 'uvicorn', 'sse_starlette')))",
            ],
            text=True,
        ).strip()
        self.assertEqual(out, "False")

    def test_fastapi_style_routes_security_cache_and_errors(self) -> None:
        pane = LocalPane(
            "build-monitor",
            key="proj-a",
            static_dir=self.static_dir,
            cached_prefixes=("/vendor/",),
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

            # Static HTML + cached_prefixes behavior.
            self.assertEqual(client.get("/").headers.get("Cache-Control"), "no-store")
            self.assertNotEqual(client.get("/vendor/lib.js").headers.get("Cache-Control"), "no-store")

            # Origin and TrustedHost protections.
            self.assertEqual(
                client.post("/api/state", json={"passed": 1}, headers={"Origin": "https://evil.example"}).status_code,
                403,
            )
            self.assertEqual(client.get("/api/state", headers={"Host": "evil.example"}).status_code, 400)
            self.assertEqual(client.post("/api/state", json={"passed": 10}).status_code, 200)
            self.assertEqual(client.get("/api/state").json()["state"], {"passed": 10})

    def test_store_key_sharing_history_dedup_and_stale_recovery(self) -> None:
        # Shared store_key with distinct instance keys.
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
            ca.post("/api/state", json={"name": "Build", "v": 1})
            ca.post("/api/state", json={"name": "Test", "v": 1})
            ca.post("/api/state", json={"name": "Build", "v": 2})  # dedup updates Build
            ca.post("/api/state", json={"name": "Lint", "v": 1})   # evicts Test (limit=2)
            state_b = cb.get("/api/state").json()
            self.assertEqual([h["title"] for h in state_b["history"]], ["Lint", "Build"])

        # Stale server.json recovery in push().
        sf = server_state_path(self.cache_dir, "dead-key")
        write_json_atomic(sf, {"port": 1, "url": "http://127.0.0.1:1/", "key": "dead-key"})
        res = push("log-viewer", {"name": "Recovered"}, key="dead-key", cache_dir=self.cache_dir)
        self.assertEqual((res.status, res.running), ("saved", False))
        self.assertFalse(sf.exists())

    def test_cli_serve_reuse_push_sse_reconnect_and_sigterm(self) -> None:
        env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "xdg")}
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "localpane.cli",
                "serve",
                "--app",
                "build-monitor",
                "--key",
                "proj-cli",
                "--static",
                str(self.static_dir),
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(lambda: self._stop_proc(proc))
        assert proc.stdout is not None
        info = json.loads(proc.stdout.readline().strip())
        port, base_url = info["port"], info["url"]

        # Reuse running instance.
        reuse = json.loads(
            subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "localpane.cli",
                    "serve",
                    "--app",
                    "build-monitor",
                    "--key",
                    "proj-cli",
                    "--static",
                    str(self.static_dir),
                ],
                env=env,
                text=True,
            ).strip()
        )
        self.assertEqual((reuse["port"], reuse["reused"]), (port, True))

        # Disconnect first SSE client, then verify second still gets pushed state and SIGTERM exits < 2s.
        with urlopen(f"{base_url}events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")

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
                        elif ln.startswith("data: "):
                            received["data"] = ln[6:]
                            got.set()
            except OSError:
                return

        threading.Thread(target=reader, daemon=True).start()
        self.assertTrue(connected.wait(timeout=3))

        pushed = json.loads(
            subprocess.run(
                [sys.executable, "-m", "localpane.cli", "push", "--app", "build-monitor", "--key", "proj-cli"],
                input=json.dumps({"passed": 99, "failed": 0}),
                env=env,
                text=True,
                capture_output=True,
                check=True,
            ).stdout
        )
        self.assertEqual((pushed["status"], pushed["running"], pushed["port"]), ("pushed", True, port))
        self.assertTrue(got.wait(timeout=3))
        self.assertEqual(json.loads(received["data"])["state"], {"passed": 99, "failed": 0})
        self._stop_proc(proc)

    def test_idle_auto_exit_after_sse_disconnect(self) -> None:
        env = {**os.environ, "XDG_CACHE_HOME": str(self.tmp / "xdg-idle")}
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "localpane.cli",
                "serve",
                "--app",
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
        base_url = json.loads(proc.stdout.readline().strip())["url"]
        with urlopen(f"{base_url}events", timeout=3) as resp:
            self.assertEqual(resp.readline().decode("utf-8").strip(), ": connected")
        self.assertEqual(proc.wait(timeout=3), 0)


if __name__ == "__main__":
    unittest.main()
