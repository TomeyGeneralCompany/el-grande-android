"""Authenticated client for El Grande's local Qwen controller."""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_URL = "http://127.0.0.1:8766"


class ControllerUnavailable(RuntimeError):
    pass


def _controller_url() -> str:
    value = os.getenv("EL_GRANDE_CONTROLLER_URL", DEFAULT_URL).strip()
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme != "http" or parsed.username or parsed.password or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ControllerUnavailable("Invalid El Grande controller URL")
    host = (parsed.hostname or "").lower()
    token = os.getenv("EL_GRANDE_CONTROLLER_TOKEN", "")
    docker_host = host == "host.docker.internal" and len(token) >= 32
    try:
        addresses = socket.getaddrinfo(parsed.hostname or "", parsed.port or 80)
        resolved = [ipaddress.ip_address(item[4][0]) for item in addresses]
    except (OSError, ValueError) as exc:
        raise ControllerUnavailable("El Grande controller is unavailable") from exc
    if not resolved or any(not addr.is_loopback for addr in resolved):
        if not docker_host or any(not (addr.is_private and not addr.is_multicast and not addr.is_reserved) for addr in resolved):
            raise ControllerUnavailable("Controller URL must resolve to loopback or the private Docker host gateway")
    if len(token) < 32:
        raise ControllerUnavailable("Configure the shared El Grande controller token")
    return value.rstrip("/")


def _headers() -> dict[str, str]:
    token = os.getenv("EL_GRANDE_CONTROLLER_TOKEN", "")
    if len(token) < 32:
        raise ControllerUnavailable("Configure the shared El Grande controller token")
    return {"Authorization": "Bearer " + token, "Accept": "application/json"}


# Match the Lotus local-Qwen gate: up to one hour in the shared inference queue,
# then ten minutes for this model call, with a small response/commit margin.
_STEP_TIMEOUT_SECONDS = max(
    660,
    int(os.getenv("EL_GRANDE_OLLAMA_QUEUE_TIMEOUT_SECONDS", "3600"))
    + int(os.getenv("EL_GRANDE_OLLAMA_INFERENCE_TIMEOUT_SECONDS", "600"))
    + 60,
)
_TRANSIENT_RETRY_DELAYS = (1, 2, 4, 8)
_MAX_CONTROLLER_ADVANCES = 130


def _advance_once(url: str, payload: dict, headers: dict[str, str],
                  deadline: float) -> dict:
    """Perform one persisted controller transition with one shared step budget."""
    step_deadline = min(deadline, time.monotonic() + _STEP_TIMEOUT_SECONDS)
    attempt = 0
    busy_attempt = 0
    waiting_for_same_task = False
    while True:
        request_deadline = deadline if waiting_for_same_task else step_deadline
        remaining = request_deadline - time.monotonic()
        if remaining <= 0:
            if waiting_for_same_task:
                raise ControllerUnavailable(
                    "Timed out waiting for the existing Qwen checkpoint transition; checkpoint retained")
            raise ControllerUnavailable(
                "Qwen advance time budget expired; controller checkpoint retained")
        request_headers = dict(headers)
        request_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            url, data=json.dumps(payload, ensure_ascii=False).encode(),
            headers=request_headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=remaining) as response:
                result = json.load(response)
            if not isinstance(result, dict):
                raise ControllerUnavailable("Qwen controller returned invalid progress")
            return result
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", "replace").strip()
            message = f"Qwen controller returned HTTP {exc.code}"
            if detail:
                message += f": {detail}"
            if exc.code == 422 and "task is already being advanced" in detail.casefold():
                # Identical concurrent calls share the durable task. Wait for
                # its current transition to commit, then continue from that
                # checkpoint instead of presenting a lease collision as failure.
                waiting_for_same_task = True
                delay = min(5.0, 0.5 * (2 ** min(busy_attempt, 4)))
                busy_attempt += 1
                if time.monotonic() + delay >= deadline:
                    raise ControllerUnavailable(
                        "Timed out waiting for the existing Qwen checkpoint transition; checkpoint retained") from exc
                time.sleep(delay)
                continue
            if exc.code == 422:
                terminal_422 = any(marker in detail.casefold() for marker in
                    ("after one constrained recovery",
                     "exceeds the configured qwen context budget"))
                if terminal_422 or attempt >= 2:
                    raise ControllerUnavailable(message) from exc
                delay = 0.5 * (2 ** attempt)
                attempt += 1
            else:
                detail_lower = detail.casefold()
                inference_timeout = any(marker in detail_lower for marker in
                                        ("timed out", "inference budget expired"))
                plain_text_timeout = (
                    exc.code == 503
                    and "plain-text request failed" in detail_lower
                    and "timed out" in detail_lower
                )
                if plain_text_timeout and attempt == 0:
                    # The server retains the current WRITE unit on inference
                    # timeout. Retry that same task ID once; it does not repeat
                    # READ or advance to another paragraph.
                    delay = 1
                    attempt += 1
                    print(
                        "Qwen paragraph inference timed out; retrying the same WRITE checkpoint once.",
                        flush=True,
                    )
                elif (exc.code in {502, 503, 504}
                        and not (exc.code == 503 and inference_timeout)
                        and attempt < len(_TRANSIENT_RETRY_DELAYS)):
                    delay = _TRANSIENT_RETRY_DELAYS[attempt]
                    attempt += 1
                else:
                    raise ControllerUnavailable(message) from exc
            if time.monotonic() + delay >= request_deadline:
                raise ControllerUnavailable(
                    message + "; advance budget exhausted, checkpoint retained") from exc
            time.sleep(delay)
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            if attempt >= len(_TRANSIENT_RETRY_DELAYS):
                detail = str(getattr(exc, "reason", exc)) or type(exc).__name__
                raise ControllerUnavailable(
                    f"Qwen controller advance failed: {detail}; checkpoint retained") from exc
            delay = _TRANSIENT_RETRY_DELAYS[attempt]
            attempt += 1
            if time.monotonic() + delay >= request_deadline:
                detail = str(getattr(exc, "reason", exc)) or type(exc).__name__
                raise ControllerUnavailable(
                    f"Qwen controller advance failed: {detail}; checkpoint retained") from exc
            time.sleep(delay)
        except json.JSONDecodeError as exc:
            raise ControllerUnavailable("Qwen controller returned invalid JSON") from exc
    raise ControllerUnavailable("Qwen controller advance failed; checkpoint retained")


def complete_json(*, service: str, operation: str, system_prompt: str,
                  source_text: str, output_schema: dict,
                  max_output_tokens: int = 1024, paragraph_plan: dict | None = None,
                  prefilled_facts: list[dict] | None = None,
                  task_id: str | None = None, timeout: int = 7200) -> dict:
    payload = {"service": service, "operation": operation, "system_prompt": system_prompt,
               "source_text": source_text, "output_schema": output_schema,
               "max_output_tokens": max_output_tokens}
    if paragraph_plan:
        payload["paragraph_plan"] = paragraph_plan
    if prefilled_facts is not None:
        payload["prefilled_facts"] = prefilled_facts
    payload["task_id"] = task_id or f"{service}:" + hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    url = _controller_url() + "/v1/tasks"
    headers = _headers()
    deadline = time.monotonic() + max(1, timeout)
    advances = 0
    while advances < _MAX_CONTROLLER_ADVANCES:
        state = _advance_once(url, payload, headers, deadline)
        advances += 1
        stage = state.get("stage")
        if stage == "COMPLETE":
            result = state.get("result")
            if not isinstance(result, dict):
                raise ControllerUnavailable("Controller completed without a result")
            return result
        if stage not in {"READ", "WRITE", "REVIEW"}:
            raise ControllerUnavailable(
                f"Controller returned invalid stage {stage!r}; checkpoint retained")
        if stage == "READ":
            progress = f"read {state.get('read_cursor', 0)}/{state.get('read_total', '?')}"
        elif stage == "WRITE":
            progress = f"write {state.get('unit_cursor', 0)}/{state.get('unit_total', '?')}"
        else:
            progress = f"review {state.get('unit_cursor', 0)}/{state.get('unit_total', '?')}"
        print(f"Qwen controller checkpoint: {stage} {progress}", flush=True)
        if time.monotonic() >= deadline:
            raise ControllerUnavailable(
                f"Qwen task time budget expired at {stage}; checkpoint retained")
    raise ControllerUnavailable(
        "Qwen task exceeded the controller advance budget; checkpoint retained")

def complete_json_text(*, service: str, operation: str, system_prompt: str,
                       source_text: str, max_output_tokens: int = 1024,
                       task_id: str | None = None, timeout: int = 7200) -> str:
    result = complete_json(service=service, operation=operation, system_prompt=system_prompt,
        source_text=source_text, max_output_tokens=max_output_tokens, task_id=task_id,
        timeout=timeout, output_schema={"type":"object","properties":{"response":{"type":"string","minLength":1}},
        "required":["response"],"additionalProperties":False})
    value = result.get("response")
    if not isinstance(value, str) or not value.strip():
        raise ControllerUnavailable("Controller returned no text")
    return value


def controller_health(timeout: int = 5) -> dict:
    request = urllib.request.Request(_controller_url() + "/health", headers=_headers(), method="GET")
    # Never route a local authenticated handshake through an HTTP proxy.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for attempt in range(len(_TRANSIENT_RETRY_DELAYS) + 1):
        try:
            with opener.open(request, timeout=timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise ControllerUnavailable("Controller health HTTP 401: running service rejected configured token") from exc
            detail = exc.read(500).decode("utf-8", "replace")
            detail = detail.replace(os.getenv("EL_GRANDE_CONTROLLER_TOKEN", ""), "[redacted]")
            message = f"Controller health HTTP {exc.code}: {detail}"
            if exc.code not in {502, 503, 504} or attempt == len(_TRANSIENT_RETRY_DELAYS):
                raise ControllerUnavailable(message) from exc
        except (OSError, urllib.error.URLError, TimeoutError) as exc:
            message = f"Controller health connection failed: {getattr(exc, 'reason', exc)}"
            if attempt == len(_TRANSIENT_RETRY_DELAYS):
                raise ControllerUnavailable(message) from exc
        except (ValueError, UnicodeError) as exc:
            raise ControllerUnavailable("Controller health returned invalid JSON") from exc
        else:
            if not isinstance(result, dict):
                raise ControllerUnavailable("Controller health returned invalid object")
            if result.get("protocol_version") != 1:
                raise ControllerUnavailable("Controller protocol mismatch: install the current El Grande package")
            expected_model = (os.getenv("EL_GRANDE_QWEN_MODEL", "qwen3:4b") or "qwen3:4b").strip()
            if result.get("ok") is not True or result.get("model") != expected_model:
                raise ControllerUnavailable("Required local Qwen model is not ready")
            return result
        time.sleep(_TRANSIENT_RETRY_DELAYS[attempt])
    raise ControllerUnavailable("Controller health retries exhausted")
