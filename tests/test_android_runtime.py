"""Tests for the Android embedded Python runtime, Ollama loopback bridge, and covenant integrity."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ANDROID_PY = REPO_ROOT / "android" / "app" / "src" / "main" / "python"
DESK_PKG = ANDROID_PY / "desk_pkg"
OUTREACH_PKG = ANDROID_PY / "outreach_pkg"


class _MockLlamaServer(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def do_GET(self):
        if self.path == "/health":
            body = json.dumps({"status": "ok"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        req = json.loads(raw.decode("utf-8"))
        if self.path == "/completion":
            assert "prompt" in req
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunks = [
                {"content": "Hello ", "stop": False},
                {"content": "world.", "stop": True, "stopped_eos": True},
            ]
            for c in chunks:
                self.wfile.write(f"data: {json.dumps(c)}\n\n".encode("utf-8"))
            self.wfile.flush()
            return
        if self.path == "/v1/chat/completions":
            body = json.dumps({
                "choices": [
                    {
                        "message": {"role": "assistant", "content": '{"ok": true}'},
                        "finish_reason": "stop",
                    }
                ]
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.end_headers()


class AndroidRuntimeTests(unittest.TestCase):
    def setUp(self):
        for p in (str(ANDROID_PY), str(DESK_PKG), str(OUTREACH_PKG)):
            if p not in sys.path:
                sys.path.insert(0, p)

    def test_covenant_integrity_in_synced_desk_pkg(self):
        import license_guard

        ok, digest, broken = license_guard.verify_covenant_integrity()
        self.assertTrue(ok, f"Covenant check failed in desk_pkg: broken={broken} digest={digest}")
        self.assertEqual(broken, [])

    def test_ollama_bridge_translates_llama_server(self):
        import android_runtime

        llama_srv = ThreadingHTTPServer(("127.0.0.1", 0), _MockLlamaServer)
        llama_port = llama_srv.server_address[1]
        t1 = threading.Thread(target=llama_srv.serve_forever, daemon=True)
        t1.start()

        bridge_srv = ThreadingHTTPServer(("127.0.0.1", 0), android_runtime._OllamaBridgeHandler)
        bridge_port = bridge_srv.server_address[1]
        t2 = threading.Thread(target=bridge_srv.serve_forever, daemon=True)
        t2.start()

        try:
            android_runtime.set_ai_backend(f"http://127.0.0.1:{llama_port}", mode="llama_cpp")

            # /api/tags
            with urllib.request.urlopen(f"http://127.0.0.1:{bridge_port}/api/tags", timeout=5) as r:
                tags = json.loads(r.read().decode("utf-8"))
            self.assertTrue(any(m["name"] == "qwen3:4b" for m in tags.get("models", [])))

            # /api/generate streaming NDJSON
            gen_req = urllib.request.Request(
                f"http://127.0.0.1:{bridge_port}/api/generate",
                data=json.dumps({
                    "model": "qwen3:4b",
                    "prompt": "<|im_start|>user\nhi<|im_end|>\n<|im_start|>assistant\n<think>\n</think>\n\n",
                    "raw": True,
                    "stream": True,
                    "options": {"num_predict": 64, "temperature": 0.2},
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(gen_req, timeout=5) as r:
                lines = [json.loads(line) for line in r.read().decode("utf-8").splitlines() if line.strip()]
            combined = "".join(item.get("response", "") for item in lines)
            self.assertEqual(combined, "Hello world.")
            self.assertTrue(lines[-1]["done"])

            # /api/chat -> /v1/chat/completions
            chat_req = urllib.request.Request(
                f"http://127.0.0.1:{bridge_port}/api/chat",
                data=json.dumps({
                    "model": "qwen3:4b",
                    "messages": [{"role": "user", "content": "test"}],
                    "stream": False,
                    "format": "json",
                }).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(chat_req, timeout=5) as r:
                chat_resp = json.loads(r.read().decode("utf-8"))
            self.assertEqual(chat_resp["message"]["content"], '{"ok": true}')
            self.assertTrue(chat_resp["done"])
        finally:
            bridge_srv.shutdown()
            bridge_srv.server_close()
            llama_srv.shutdown()
            llama_srv.server_close()

    def test_config_reload_runtime_settings(self):
        import config

        with tempfile.TemporaryDirectory() as td:
            env_file = Path(td) / "desk.env"
            env_file.write_text(
                "OUTREACH_WEBSITE=https://tomeygeneral.example\n"
                "OUTREACH_FROM_NAME=Isaiah Tomey\n"
                "OUTREACH_BUSINESS_NAME=Tomey General Company\n"
                "SMTP_HOST=smtp.gmail.com\n"
                "SMTP_EMAIL=owner@example.com\n",
                encoding="utf-8",
            )
            old_env_path = os.environ.get("OUTLEAD_ENV_FILE")
            try:
                os.environ["OUTLEAD_ENV_FILE"] = str(env_file)
                config.reload_runtime_settings()
                self.assertEqual(config.OUTREACH_IDENTITY["website"], "tomeygeneral.example")
                self.assertEqual(config.OUTREACH_IDENTITY["from_name"], "Isaiah Tomey")
                self.assertEqual(config.OUTREACH_IDENTITY["business_name"], "Tomey General Company")
                self.assertEqual(config.SMTP["host"], "smtp.gmail.com")
                self.assertEqual(config.SMTP["email"], "owner@example.com")
            finally:
                if old_env_path is None:
                    os.environ.pop("OUTLEAD_ENV_FILE", None)
                else:
                    os.environ["OUTLEAD_ENV_FILE"] = old_env_path


if __name__ == "__main__":
    unittest.main()
