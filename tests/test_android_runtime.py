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


    def test_android_maps_webview_scraper_end_to_end(self):
        from core import events
        from scraper import android_maps
        from storage import store

        class _FakeKotlinBridge:
            @staticmethod
            def isAvailable():
                return True

            @staticmethod
            def scrapeMapsQuery(query, limit):
                return json.dumps({
                    "ok": True,
                    "outcome": "ok",
                    "listings": [
                        {
                            "name": "North Coast Welding LLC",
                            "category": "Welder",
                            "address": "123 River St, Manistee, MI 49660",
                            "phone_text": "(231) 555-0142",
                            "phone_id": "phone:tel:+12315550142",
                            "website": "https://northcoastwelding.example",
                            "rating_blob": "4.8(37)",
                            "open_label": "Open now",
                            "maps_url": "https://www.google.com/maps/place/North+Coast+Welding/@44.24,-86.32",
                        },
                        {
                            "name": "Closed Garage",
                            "category": "Auto repair shop",
                            "address": "99 Old Rd, Manistee, MI",
                            "phone_text": "",
                            "website": "",
                            "rating_blob": "3.1(4)",
                            "open_label": "Permanently closed",
                            "maps_url": "https://www.google.com/maps/place/Closed+Garage/@44.24,-86.33",
                        },
                    ],
                })

            @staticmethod
            def scrapeMapsPlace(url):
                return json.dumps({
                    "ok": True,
                    "outcome": "ok",
                    "listing": {
                        "name": "Harbor Marine Service",
                        "category": "Marine repair",
                        "address": "450 Lake Blvd, Manistee, MI",
                        "phone_id": "phone:tel:+12315550199",
                        "website": "https://harbormarine.example",
                        "rating_blob": "4.9(112)",
                        "open_label": "Open",
                        "maps_url": url,
                    },
                })

        emitted = []
        old_home = os.environ.get("OUTLEAD_HOME")
        with tempfile.TemporaryDirectory() as td:
            os.environ["OUTLEAD_HOME"] = td
            import importlib
            import config as cfg
            old_db = cfg.DB_PATH
            cfg.DB_PATH = Path(td) / "leads.db"
            store.DB_PATH = cfg.DB_PATH
            try:
                android_maps.set_bridge_override(_FakeKotlinBridge)
                events.set_sink(lambda etype, payload: emitted.append((etype, json.loads(payload))))
                with store.connect() as conn:
                    leads = []
                    outcome = android_maps.scrape_query_android(
                        conn,
                        "welding in Manistee MI",
                        leads,
                        limit=10,
                        filters={"skip_closed": True, "require_website": True},
                    )
                    self.assertEqual(outcome, "ok")
                    self.assertEqual(len(leads), 1)
                    self.assertEqual(leads[0].name, "North Coast Welding LLC")
                    self.assertEqual(leads[0].website, "https://northcoastwelding.example")
                    self.assertEqual(leads[0].rating, 4.8)
                    self.assertEqual(leads[0].reviews, 37)
                    self.assertEqual(len(emitted), 1)
                    self.assertEqual(emitted[0][0], "lead")

                    single = []
                    o2 = android_maps.scrape_place_android(
                        conn,
                        "https://www.google.com/maps/place/Harbor+Marine/@44.25,-86.34",
                        single,
                    )
                    self.assertEqual(o2, "ok")
                    self.assertEqual(len(single), 1)
                    self.assertEqual(single[0].phone, "+12315550199")
            finally:
                android_maps.set_bridge_override(None)
                events.set_sink(None)
                cfg.DB_PATH = old_db
                store.DB_PATH = old_db
                if old_home is None:
                    os.environ.pop("OUTLEAD_HOME", None)
                else:
                    os.environ["OUTLEAD_HOME"] = old_home

    def test_desk_main_page_works_without_system_zoneinfo_and_sets_content_length(self):
        import desk
        import job_calendar
        import dashboard_overview

        orig_jc_zi = job_calendar.ZoneInfo
        orig_do_zi = dashboard_overview.ZoneInfo
        orig_db = desk.DB
        orig_android = os.environ.get("EL_GRANDE_ANDROID")

        def _broken_zoneinfo(key):
            raise KeyError(f"Simulated missing Android tzdata for {key}")

        with tempfile.TemporaryDirectory() as td:
            desk.DB = Path(td) / "tickets.sqlite3"
            os.environ["EL_GRANDE_ANDROID"] = "1"
            job_calendar.ZoneInfo = _broken_zoneinfo
            dashboard_overview.ZoneInfo = _broken_zoneinfo
            try:
                desk.init()
                srv = ThreadingHTTPServer(("127.0.0.1", 0), desk.Handler)
                port = srv.server_address[1]
                t = threading.Thread(target=srv.serve_forever, daemon=True)
                t.start()
                try:
                    for path in ("/", "/health", "/settings", "/settings/templates", "/pos"):
                        with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as r:
                            body = r.read()
                            self.assertEqual(r.status, 200, f"GET {path} failed")
                            self.assertIsNotNone(r.headers.get("Content-Length"), f"Missing Content-Length on {path}")
                            self.assertEqual(int(r.headers["Content-Length"]), len(body))
                finally:
                    srv.shutdown()
                    srv.server_close()
            finally:
                job_calendar.ZoneInfo = orig_jc_zi
                dashboard_overview.ZoneInfo = orig_do_zi
                desk.DB = orig_db
                if orig_android is None:
                    os.environ.pop("EL_GRANDE_ANDROID", None)
                else:
                    os.environ["EL_GRANDE_ANDROID"] = orig_android

if __name__ == "__main__":
    unittest.main()
