"""Self-contained Android Python runtime for El Grande.

Starts and supervises all local El Grande services inside the Android app's
Foreground Service with persistent storage under Android's ``context.filesDir``:
  1. Ollama-to-llama.cpp / LAN-Ollama loopback bridge (127.0.0.1:11434)
  2. Stage-Gated Local Qwen Controller (127.0.0.1:8766)
  3. El Grande Job Desk & Operations Server (127.0.0.1:8765)
  4. El Grande Prospects, Outreach & Power Dialer Flask Server (127.0.0.1:5050)
"""
from __future__ import annotations

import http.client
import json
import logging
import os
import secrets
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

log = logging.getLogger("el-grande.android")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(message)s")

_STARTED = False
_START_LOCK = threading.Lock()
_BACKEND_LOCK = threading.Lock()
_AI_BACKEND_URL = "http://127.0.0.1:11435"
_AI_BACKEND_MODE = "llama_cpp"  # "llama_cpp" or "ollama"
_LAST_ERRORS: dict[str, str] = {}


def set_ai_backend(url: str, mode: str = "auto") -> str:
    """Point the loopback AI bridge at on-device llama-server or a LAN Ollama host."""
    global _AI_BACKEND_URL, _AI_BACKEND_MODE
    clean = str(url or "").strip().rstrip("/")
    if not clean:
        clean = "http://127.0.0.1:11435"
    if not clean.startswith(("http://", "https://")):
        clean = "http://" + clean
    resolved_mode = mode
    if mode == "auto":
        parsed = urllib.parse.urlsplit(clean)
        resolved_mode = "ollama" if (parsed.port == 11434 or clean.endswith("/api/chat")) else "llama_cpp"
    if clean.endswith("/api/chat"):
        clean = clean[:-len("/api/chat")]
    with _BACKEND_LOCK:
        _AI_BACKEND_URL = clean
        _AI_BACKEND_MODE = resolved_mode
    log.info("AI backend configured: url=%s mode=%s", clean, resolved_mode)
    return json.dumps({"ok": True, "url": clean, "mode": resolved_mode})


def _get_ai_backend() -> tuple[str, str]:
    with _BACKEND_LOCK:
        return _AI_BACKEND_URL, _AI_BACKEND_MODE


def _check_tcp(port: int, path: str = "/", headers: dict[str, str] | None = None) -> bool:
    conn = None
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1.5)
        conn.request("GET", path, headers=headers or {})
        resp = conn.getresponse()
        resp.read(4096)
        return resp.status < 500
    except Exception:
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


class _OllamaBridgeHandler(BaseHTTPRequestHandler):
    """Translates Ollama /api/* calls to on-device llama-server or LAN Ollama."""

    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args) -> None:
        pass

    def _send_json(self, code: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def _proxy_ollama(self, method: str, base_url: str, body: bytes | None = None) -> None:
        target = base_url.rstrip("/") + self.path
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(target, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=600) as upstream:
                self.send_response(upstream.status)
                ct = upstream.headers.get("Content-Type", "application/json")
                self.send_header("Content-Type", ct)
                self.send_header("Connection", "close")
                self.end_headers()
                while True:
                    chunk = upstream.read(4096)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
        except urllib.error.HTTPError as exc:
            detail = exc.read(1024).decode("utf-8", "replace")
            self._send_json(exc.code, {"error": detail or f"Upstream Ollama HTTP {exc.code}"})
        except Exception as exc:
            self._send_json(503, {"error": f"LAN Ollama unreachable: {exc}"})

    def _llama_healthy(self, base_url: str) -> bool:
        try:
            with urllib.request.urlopen(base_url.rstrip("/") + "/health", timeout=2.0) as resp:
                data = json.loads(resp.read(4096).decode("utf-8", "replace"))
                return resp.status == 200 and str(data.get("status") or "").lower() == "ok"
        except Exception:
            return False

    def do_GET(self) -> None:
        base_url, mode = _get_ai_backend()
        if mode == "ollama":
            self._proxy_ollama("GET", base_url)
            return
        model_name = os.environ.get("EL_GRANDE_QWEN_MODEL", "qwen3:4b")
        if self.path.startswith("/api/tags"):
            if self._llama_healthy(base_url):
                self._send_json(200, {"models": [{"name": model_name, "model": model_name}]})
            else:
                self._send_json(503, {"models": [], "error": "On-device Qwen model is not loaded yet."})
            return
        if self.path.startswith("/api/ps"):
            if self._llama_healthy(base_url):
                self._send_json(200, {"models": [{"name": model_name, "model": model_name, "context_length": 4096}]})
            else:
                self._send_json(200, {"models": []})
            return
        if self.path == "/health":
            ok = self._llama_healthy(base_url)
            self._send_json(200 if ok else 503, {"ok": ok, "backend": base_url, "mode": mode})
            return
        self._send_json(404, {"error": "not found"})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        raw_body = self.rfile.read(min(length, 8_000_000)) if length > 0 else b"{}"
        base_url, mode = _get_ai_backend()
        if mode == "ollama":
            self._proxy_ollama("POST", base_url, raw_body)
            return

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception:
            self._send_json(400, {"error": "invalid json"})
            return

        opts = payload.get("options") if isinstance(payload.get("options"), dict) else {}
        n_predict = int(opts.get("num_predict") or 256)
        temperature = float(opts.get("temperature") if opts.get("temperature") is not None else 0.3)
        want_stream = bool(payload.get("stream", False))

        # 1. Raw ChatML prefill (/api/generate -> llama-server /completion)
        if self.path.startswith("/api/generate"):
            stop = opts.get("stop") or ["<|im_end|>", "<|endoftext|>", "\n\n"]
            llama_req = {
                "prompt": str(payload.get("prompt") or ""),
                "n_predict": n_predict,
                "temperature": temperature,
                "stop": stop,
                "stream": want_stream,
                "cache_prompt": True,
            }
            req = urllib.request.Request(
                base_url.rstrip("/") + "/completion",
                data=json.dumps(llama_req, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=600) as upstream:
                    if want_stream:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/x-ndjson")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        eval_count = 0
                        for raw_line in upstream:
                            line = raw_line.decode("utf-8", "replace").strip()
                            if not line.startswith("data:"):
                                continue
                            data_str = line[5:].strip()
                            if not data_str or data_str == "[DONE]":
                                continue
                            try:
                                evt = json.loads(data_str)
                            except Exception:
                                continue
                            piece = str(evt.get("content") or "")
                            if piece:
                                eval_count += 1
                                out = {"response": piece, "done": False}
                                self.wfile.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))
                                self.wfile.flush()
                            if evt.get("stop") is True:
                                stop_type = str(evt.get("stop_type") or "")
                                reason = "length" if stop_type == "limit" else "stop"
                                final = {"response": "", "done": True, "done_reason": reason, "eval_count": eval_count}
                                self.wfile.write((json.dumps(final, ensure_ascii=False) + "\n").encode("utf-8"))
                                self.wfile.flush()
                                return
                        final = {"response": "", "done": True, "done_reason": "stop", "eval_count": eval_count}
                        self.wfile.write((json.dumps(final, ensure_ascii=False) + "\n").encode("utf-8"))
                        self.wfile.flush()
                    else:
                        data = json.loads(upstream.read().decode("utf-8", "replace"))
                        stop_type = str(data.get("stop_type") or "")
                        reason = "length" if stop_type == "limit" else "stop"
                        self._send_json(200, {
                            "response": str(data.get("content") or ""),
                            "done": True,
                            "done_reason": reason,
                        })
            except Exception as exc:
                self._send_json(503, {"error": f"On-device Qwen error: {exc}"})
            return

        # 2. Chat / structured JSON (/api/chat -> llama-server /v1/chat/completions)
        if self.path.startswith("/api/chat"):
            messages = payload.get("messages") or []
            oai_req: dict = {
                "model": "qwen3",
                "messages": messages,
                "max_tokens": n_predict,
                "temperature": temperature,
                "stream": False,
            }
            fmt = payload.get("format")
            if isinstance(fmt, dict):
                oai_req["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "el_grande_stage", "schema": fmt, "strict": False},
                }
            elif fmt == "json":
                oai_req["response_format"] = {"type": "json_object"}
            req = urllib.request.Request(
                base_url.rstrip("/") + "/v1/chat/completions",
                data=json.dumps(oai_req, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=600) as upstream:
                    data = json.loads(upstream.read().decode("utf-8", "replace"))
                choice = (data.get("choices") or [{}])[0]
                content = str((choice.get("message") or {}).get("content") or "")
                finish = str(choice.get("finish_reason") or "stop")
                ollama_out = {
                    "message": {"role": "assistant", "content": content},
                    "done": True,
                    "done_reason": "length" if finish == "length" else "stop",
                }
                if want_stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/x-ndjson")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write((json.dumps(ollama_out, ensure_ascii=False) + "\n").encode("utf-8"))
                    self.wfile.flush()
                else:
                    self._send_json(200, ollama_out)
            except Exception as exc:
                self._send_json(503, {"error": f"On-device Qwen chat error: {exc}"})
            return

        self._send_json(404, {"error": "not found"})


def _supervise(name: str, fn) -> None:
    while True:
        try:
            _LAST_ERRORS.pop(name, None)
            log.info("Starting %s...", name)
            fn()
        except Exception as exc:
            _LAST_ERRORS[name] = str(exc)
            log.exception("Service %s exited unexpectedly; restarting in 3s", name)
            time.sleep(3)


class _ReuseThreadingHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def _port_open(port: int, timeout: float = 0.15) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


def _serve_ollama_bridge() -> None:
    server = _ReuseThreadingHTTPServer(("127.0.0.1", 11434), _OllamaBridgeHandler)
    server.serve_forever()


def _serve_qwen_controller() -> None:
    import qwen_controller_server as qcs
    server = _ReuseThreadingHTTPServer(("127.0.0.1", qcs.PORT), qcs.Handler)
    server.serve_forever()


def _serve_desk() -> None:
    import desk
    desk.init()
    server = _ReuseThreadingHTTPServer(("127.0.0.1", 8765), desk.Handler)
    server.serve_forever()


def _serve_outreach() -> None:
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    try:
        import seed_initial_contacts
        seed_initial_contacts.main()
    except Exception:
        log.exception("Initial prospect seeding skipped")
    from webui import app as outreach_app
    outreach_app.app.run(host="127.0.0.1", port=5050, debug=False, use_reloader=False, threaded=True)


def start_all(files_dir: str, ai_backend_url: str = "http://127.0.0.1:11435") -> str:
    """Initialize persistent Android directories and boot all El Grande local servers."""
    global _STARTED
    with _START_LOCK:
        set_ai_backend(ai_backend_url)
        if _STARTED:
            return health_json()

        base = Path(files_dir).resolve()
        home_dir = base / "home"
        cfg_dir = home_dir / ".config" / "el-grande"
        data_dir = home_dir / ".local" / "share" / "el-grande"
        outreach_dir = data_dir / "outreach"
        desk_dir = data_dir / "desk"
        for d in (home_dir, cfg_dir, data_dir, outreach_dir, desk_dir, data_dir / "data"):
            d.mkdir(parents=True, exist_ok=True)

        token_file = cfg_dir / "qwen-controller.token"
        if token_file.is_file() and len(token_file.read_text(encoding="utf-8").strip()) >= 32:
            token = token_file.read_text(encoding="utf-8").strip()
        else:
            token = secrets.token_hex(32)
            token_file.write_text(token + "\n", encoding="utf-8")

        py_root = Path(__file__).resolve().parent
        desk_pkg = py_root / "desk_pkg"
        outreach_pkg = py_root / "outreach_pkg"
        for p in (str(outreach_pkg), str(desk_pkg), str(py_root)):
            if p not in sys.path:
                sys.path.insert(0, p)

        os.environ["HOME"] = str(home_dir)
        os.environ["XDG_CONFIG_HOME"] = str(home_dir / ".config")
        os.environ["XDG_DATA_HOME"] = str(home_dir / ".local" / "share")
        os.environ["EL_GRANDE_ANDROID"] = "1"
        os.environ["ABD_DB"] = str(desk_dir / "tickets.sqlite3")
        os.environ["OUTLEAD_HOME"] = str(outreach_dir)
        os.environ["OUTLEAD_ENV_FILE"] = str(cfg_dir / "desk.env")
        seed_csv = outreach_pkg / "data" / "manistee-county-prospects.csv"
        if seed_csv.is_file():
            os.environ["OUTLEAD_SEED_CSV"] = str(seed_csv)
        os.environ["EL_GRANDE_CONTROLLER_DB"] = str(data_dir / "data" / "qwen-controller.sqlite3")
        os.environ["EL_GRANDE_CONTROLLER_BIND"] = "127.0.0.1"
        os.environ["EL_GRANDE_CONTROLLER_PORT"] = "8766"
        os.environ["EL_GRANDE_CONTROLLER_URL"] = "http://127.0.0.1:8766"
        os.environ["EL_GRANDE_CONTROLLER_TOKEN"] = token
        os.environ["EL_GRANDE_OLLAMA_URL"] = "http://127.0.0.1:11434/api/chat"
        os.environ["EL_GRANDE_QWEN_MODEL"] = os.environ.get("EL_GRANDE_QWEN_MODEL", "qwen3:4b")
        os.environ["EL_GRANDE_QWEN_NUM_CTX"] = "4096"

        # Load existing desk.env before importing servers
        env_path = cfg_dir / "desk.env"
        if env_path.is_file():
            try:
                from dotenv import load_dotenv
                load_dotenv(env_path, override=False)
            except Exception:
                pass

        for name, target in (
            ("ollama-bridge", _serve_ollama_bridge),
            ("qwen-controller", _serve_qwen_controller),
            ("desk", _serve_desk),
            ("outreach", _serve_outreach),
        ):
            threading.Thread(target=_supervise, args=(name, target), name=f"eg-{name}", daemon=True).start()

        _STARTED = True

    # Wait briefly for local TCP ports to bind (<2ms per check, zero GIL stalls)
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        if _port_open(8765) and _port_open(5050):
            break
        time.sleep(0.15)
    return fast_ready_json()


def fast_ready_json() -> str:
    """Instant (<2ms) TCP port readiness check used during splash screen boot."""
    return json.dumps({
        "started": _STARTED,
        "desk_ok": _port_open(8765),
        "outreach_ok": _port_open(5050),
        "controller_ok": _port_open(8766),
        "errors": dict(_LAST_ERRORS),
    })


def health_json() -> str:
    """Return live JSON health status for Android native UI."""
    token = os.environ.get("EL_GRANDE_CONTROLLER_TOKEN", "")
    desk_ok = _check_tcp(8765, "/health")
    outreach_ok = _check_tcp(5050, "/api/status")
    controller_ok = _check_tcp(8766, "/health", {"Authorization": f"Bearer {token}"}) if token else False
    ai_ok = _check_tcp(11434, "/api/tags")
    url, mode = _get_ai_backend()
    return json.dumps({
        "started": _STARTED,
        "desk_ok": desk_ok,
        "outreach_ok": outreach_ok,
        "controller_ok": controller_ok,
        "ai_ok": ai_ok,
        "ai_backend_url": url,
        "ai_backend_mode": mode,
        "autopilot_enabled": is_autopilot_enabled(),
        "errors": dict(_LAST_ERRORS),
    })


def is_autopilot_enabled() -> bool:
    try:
        import office_settings
        saved = office_settings.existing()
        if "OUTREACH_AUTOSEND_ENABLED" in saved:
            return str(saved.get("OUTREACH_AUTOSEND_ENABLED") or "0").strip() == "1"
    except Exception:
        pass
    return os.environ.get("OUTREACH_AUTOSEND_ENABLED", "0").strip() == "1"


def run_autopilot_tick() -> str:
    """Invoked by Android WorkManager every 15 minutes."""
    if not is_autopilot_enabled():
        return json.dumps({"ok": True, "ran": False, "reason": "autopilot paused"})
    try:
        import automatic_sender
        rc = int(automatic_sender.main() or 0)
        return json.dumps({"ok": rc == 0, "ran": True, "returncode": rc})
    except Exception as exc:
        log.exception("Autopilot WorkManager tick failed")
        return json.dumps({"ok": False, "ran": True, "error": str(exc)})
