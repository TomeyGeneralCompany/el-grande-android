"""Authenticated private-network HTTP service for controller-owned Qwen tasks."""
from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import qwen_controller as controller

BIND = os.getenv("EL_GRANDE_CONTROLLER_BIND", "127.0.0.1")
PORT = int(os.getenv("EL_GRANDE_CONTROLLER_PORT", "8766"))
TOKEN = os.getenv("EL_GRANDE_CONTROLLER_TOKEN", "")
MAX_BODY = 8_000_000
log = logging.getLogger("el-grande.qwen-controller")


class Handler(BaseHTTPRequestHandler):
    server_version = "ElGrandeController/1"

    def _json(self, status: int, value: dict) -> None:
        body = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        if len(TOKEN) < 32 or not hmac.compare_digest(self.headers.get("Authorization", ""), "Bearer " + TOKEN):
            return False
        try:
            peer = ipaddress.ip_address(self.client_address[0].split("%", 1)[0])
        except ValueError:
            return False
        return peer.is_loopback or (peer.is_private and not peer.is_multicast and not peer.is_reserved)

    def do_GET(self) -> None:
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if self.path == "/health":
            try:
                self._json(200, {**controller.health(), "protocol_version": 1})
            except controller.ControllerError as exc:
                self._json(503, {"ok": False, "model": controller.MODEL, "error": str(exc)[:200]})
            return
        if self.path.startswith("/v1/tasks/"):
            task_id = self.path[len("/v1/tasks/"):]
            try:
                self._json(200, controller.QwenController().status(task_id))
            except controller.ControllerError as exc:
                self._json(404, {"error": str(exc)[:200]})
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if self.path != "/v1/tasks":
            self._json(404, {"error": "not found"})
            return
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or int(length) > MAX_BODY:
            self._json(413, {"error": "request body is missing or too large"})
            return
        try:
            payload = json.loads(self.rfile.read(int(length)))
            request = controller.request_from_json(payload)
            state = controller.QwenController().advance(request)
            if state.get("stage") == "READ":
                log.info("Qwen checkpoint: task=%s stage=READ read=%d/%d",
                         state.get("task_id", ""),
                         state.get("read_cursor", 0), state.get("read_total", 0))
            else:
                log.info("Qwen checkpoint: task=%s stage=%s unit=%d/%d",
                         state.get("task_id", ""), state.get("stage", ""),
                         state.get("unit_cursor", 0), state.get("unit_total", 0))
            self._json(200, state)
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._json(400, {"error": "invalid JSON request"})
        except controller.TransientControllerError as exc:
            # The client retries 503 with the same task ID, so any completed
            # READ/WRITE checkpoints remain intact across local Ollama hiccups.
            self._json(503, {"error": str(exc)[:500]})
        except (ValueError, TypeError, controller.ControllerError) as exc:
            log.info("Controller request rejected: %s", type(exc).__name__)
            self._json(422, {"error": str(exc)[:500]})
        except Exception:
            log.exception("Local Qwen task failed; checkpoint retained")
            self._json(502, {"error": "local Qwen task failed; controller checkpoint retained"})

    def log_message(self, format: str, *args) -> None:
        log.info("%s - %s", self.address_string(), format % args)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        address = ipaddress.ip_address(BIND)
    except ValueError as exc:
        raise SystemExit("EL_GRANDE_CONTROLLER_BIND must be a literal IP address") from exc
    if len(TOKEN) < 32:
        raise SystemExit("EL_GRANDE_CONTROLLER_TOKEN must contain at least 32 characters")
    if not address.is_loopback and not address.is_unspecified and not address.is_private:
        raise SystemExit("Controller may bind only to loopback, a private IP, or 0.0.0.0")
    controller.init_db()
    server = ThreadingHTTPServer((BIND, PORT), Handler)
    server.daemon_threads = True
    log.info("Controller listening on %s:%s (local model %s)", BIND, PORT, controller.MODEL)
    server.serve_forever()


if __name__ == "__main__":
    main()
