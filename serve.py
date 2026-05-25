from __future__ import annotations

import argparse
import atexit
import itertools
from datetime import datetime
import json
import mimetypes
import os
from pathlib import Path
import shutil
import subprocess
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse


BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
CONFIG_PATH = BASE_DIR / "config" / "app.json"

DEFAULT_CONFIG = {
    "codex_mode": "app_server",
    "codex_command": ["codex", "exec", "--skip-git-repo-check"],
    "app_server_command": ["codex", "app-server", "--listen", "stdio://"],
    "app_server_config_overrides": ["mcp_servers={}"],
    "app_server_autostart": True,
    "app_server_turn_timeout_seconds": 180,
    "fallback_to_exec": False,
    "model": "gpt-5.4-mini",
    "reasoning_effort": "low",
    "service_tier": None,
    "codex_timeout_seconds": 180,
    "max_request_bytes": 1_000_000,
    "max_context_file_bytes": 64_000,
    "system_prompt": (
        "Eres un asistente local ejecutado mediante Codex CLI. "
        "Responde en espanol, usa el contexto JSON si se incluye y no inventes "
        "datos que no aparezcan en el contexto."
    ),
}


APP_SERVER_CLIENT: "CodexAppServerClient | None" = None
APP_SERVER_CLIENT_LOCK = threading.Lock()


def load_config() -> dict:
    config = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        with CONFIG_PATH.open("r", encoding="utf-8") as fh:
            user_config = json.load(fh)
        config.update(user_config)
    return config


def resolve_executable(command_name: str) -> str | None:
    executable = shutil.which(command_name)
    if executable:
        return executable
    if command_name.lower() == "codex":
        npm_cmd = Path.home() / "AppData" / "Roaming" / "npm" / "codex.CMD"
        if npm_cmd.exists():
            return str(npm_cmd)
    if Path(command_name).exists():
        return command_name
    return None


def json_response(handler: BaseHTTPRequestHandler, status: int, payload: dict) -> None:
    body = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def text_response(
    handler: BaseHTTPRequestHandler,
    status: int,
    body: bytes,
    content_type: str,
) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def safe_data_file(name: str) -> Path:
    decoded = unquote(name).replace("\\", "/").lstrip("/")
    candidate = (DATA_DIR / decoded).resolve()
    data_root = DATA_DIR.resolve()
    if candidate == data_root or data_root not in candidate.parents:
        raise ValueError("Archivo fuera de data/")
    if candidate.suffix.lower() != ".json":
        raise ValueError("Solo se permiten archivos .json")
    return candidate


def list_data_files() -> list[dict]:
    DATA_DIR.mkdir(exist_ok=True)
    files = []
    for path in sorted(DATA_DIR.rglob("*.json")):
        if path.is_file():
            stat = path.stat()
            files.append(
                {
                    "name": path.relative_to(DATA_DIR).as_posix(),
                    "bytes": stat.st_size,
                    "modified": int(stat.st_mtime),
                }
            )
    return files


def read_context_file(name: str, max_bytes: int) -> tuple[str, str]:
    path = safe_data_file(name)
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(name)
    if path.stat().st_size > max_bytes:
        raise ValueError(f"El archivo supera {max_bytes} bytes")
    return path.relative_to(DATA_DIR).as_posix(), path.read_text(encoding="utf-8")


def build_prompt(message: str, context_name: str | None, context_text: str | None) -> str:
    sections = []
    if context_text is not None:
        sections.append(
            "Contexto JSON disponible para esta consulta.\n"
            f"Archivo: {context_name}\n"
            "```json\n"
            f"{context_text}\n"
            "```"
        )
    sections.append("Solicitud del usuario:\n" + message.strip())
    return "\n\n".join(sections)


def local_fast_response(message: str) -> dict | None:
    normalized = message.strip().lower()
    if len(normalized) > 80:
        return None

    asks_time = "hora" in normalized or "time" in normalized
    asks_date = "fecha" in normalized or "date" in normalized or "dia es" in normalized or "día es" in normalized
    if not asks_time and not asks_date:
        return None

    now = datetime.now().astimezone()
    if asks_time and asks_date:
        answer = now.strftime("Son las %H:%M:%S del %Y-%m-%d, zona %z.")
    elif asks_time:
        answer = now.strftime("Son las %H:%M:%S, zona %z.")
    else:
        answer = now.strftime("Hoy es %Y-%m-%d.")

    return {
        "ok": True,
        "returncode": 0,
        "stdout": answer,
        "stderr": "",
        "warnings": ["Respuesta local: no se invoco Codex CLI."],
        "elapsed_seconds": 0.0,
        "command": ["local-fast-path"],
        "resolved_executable": None,
    }


def command_with_prompt(command: list[str], prompt: str) -> list[str]:
    if any("{prompt}" in part for part in command):
        return [part.replace("{prompt}", prompt) for part in command]
    return [*command, prompt]


def command_uses_prompt_placeholder(command: list[str]) -> bool:
    return any("{prompt}" in part for part in command)


def run_codex(prompt: str, config: dict) -> dict:
    command = config.get("codex_command") or DEFAULT_CONFIG["codex_command"]
    if not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
        return {
            "ok": False,
            "error": "config.codex_command debe ser una lista de strings",
        }

    executable = resolve_executable(command[0])
    if executable is None:
        return {
            "ok": False,
            "error": f"No se encontro '{command[0]}' en PATH",
            "hint": "Instala Codex CLI o ajusta config/app.json con la ruta correcta.",
            "command": command,
        }

    timeout = int(config.get("codex_timeout_seconds", DEFAULT_CONFIG["codex_timeout_seconds"]))
    started = time.monotonic()
    resolved_command = [executable, *command[1:]]
    use_prompt_argument = command_uses_prompt_placeholder(command)
    full_command = (
        command_with_prompt(resolved_command, prompt)
        if use_prompt_argument
        else resolved_command
    )
    try:
        proc = subprocess.run(
            full_command,
            cwd=BASE_DIR,
            input=None if use_prompt_argument else prompt,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return {
            "ok": False,
            "error": f"Codex supero el timeout de {timeout}s",
            "stdout": exc.stdout or "",
            "stderr": exc.stderr or "",
            "elapsed_seconds": round(time.monotonic() - started, 3),
        }
    except OSError as exc:
        return {"ok": False, "error": str(exc)}

    stderr = proc.stderr.strip()
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "stdout": proc.stdout.strip(),
        "stderr": stderr,
        "warnings": extract_warnings(stderr),
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "command": [command[0], *command[1:]],
        "resolved_executable": executable,
    }


class CodexAppServerClient:
    def __init__(self, config: dict):
        self.config = dict(config)
        self.proc: subprocess.Popen[str] | None = None
        self.next_id = itertools.count(1)
        self.response_cv = threading.Condition()
        self.responses: dict[int, dict] = {}
        self.notifications: list[dict] = []
        self.turn_cv = threading.Condition()
        self.turns: dict[str, dict] = {}
        self.stderr_lines: list[str] = []
        self.reader_thread: threading.Thread | None = None
        self.stderr_thread: threading.Thread | None = None
        self.thread_id: str | None = None
        self.thread_model: str | None = None
        self.ready = False
        self.turn_lock = threading.Lock()
        self.started_at = 0.0

    def start(self) -> None:
        if self.proc and self.proc.poll() is None and self.ready:
            return

        command = self._build_command()
        self.started_at = time.monotonic()
        self.proc = subprocess.Popen(
            command,
            cwd=BASE_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )
        self.reader_thread = threading.Thread(target=self._reader_loop, daemon=True)
        self.stderr_thread = threading.Thread(target=self._stderr_loop, daemon=True)
        self.reader_thread.start()
        self.stderr_thread.start()
        self.request(
            "initialize",
            {
                "clientInfo": {
                    "name": "codex-chat-poc",
                    "title": "Codex Chat POC",
                    "version": "0.1",
                },
                "capabilities": {
                    "experimentalApi": True,
                    "optOutNotificationMethods": [],
                },
            },
            timeout=30,
        )
        self.ready = True

    def stop(self) -> None:
        proc = self.proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.ready = False

    def status(self) -> dict:
        proc = self.proc
        running = proc is not None and proc.poll() is None and self.ready
        return {
            "running": running,
            "pid": proc.pid if proc else None,
            "ready": self.ready,
            "thread_id": self.thread_id,
            "model": self.config.get("model"),
            "reasoning_effort": self.config.get("reasoning_effort"),
            "service_tier": self.config.get("service_tier"),
            "command": self._public_command(),
            "uptime_seconds": round(time.monotonic() - self.started_at, 3) if running else 0,
        }

    def send_turn(self, prompt: str, config: dict) -> dict:
        with self.turn_lock:
            self.start()
            model = str(config.get("model") or self.config.get("model") or "gpt-5.4-mini")
            self._ensure_thread(config, model)
            started = time.monotonic()
            response = self.request(
                "turn/start",
                {
                    "threadId": self.thread_id,
                    "input": [{"type": "text", "text": prompt}],
                    "model": model,
                    "effort": config.get("reasoning_effort", self.config.get("reasoning_effort", "low")),
                    "summary": "none",
                    "serviceTier": config.get("service_tier", self.config.get("service_tier")),
                    "approvalPolicy": "never",
                },
                timeout=30,
            )
            turn = response["result"]["turn"]
            turn_id = turn["id"]
            final = self.wait_for_turn(turn_id, timeout=int(config.get("app_server_turn_timeout_seconds", 180)))
            elapsed = round(time.monotonic() - started, 3)
            stdout = final.get("text", "").strip()
            error = final.get("error")
            ok = final.get("status") == "completed" and not error
            return {
                "ok": ok,
                "returncode": 0 if ok else 1,
                "stdout": stdout,
                "stderr": "\n".join(self.stderr_lines[-20:]).strip(),
                "warnings": self._warnings(final),
                "elapsed_seconds": elapsed,
                "command": ["codex", "app-server"],
                "resolved_executable": self._resolved_executable(),
                "transport": "app_server",
                "model": model,
                "reasoning_effort": config.get("reasoning_effort", self.config.get("reasoning_effort")),
                "thread_id": self.thread_id,
                "turn_id": turn_id,
                "turn_status": final.get("status"),
                "error": error.get("message") if isinstance(error, dict) else None,
            }

    def request(self, method: str, params: dict, timeout: float) -> dict:
        proc = self.proc
        if not proc or not proc.stdin:
            raise RuntimeError("codex app-server no esta iniciado")
        request_id = next(self.next_id)
        payload = {"id": request_id, "method": method, "params": params}
        proc.stdin.write(json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n")
        proc.stdin.flush()
        deadline = time.monotonic() + timeout
        with self.response_cv:
            while request_id not in self.responses:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"Timeout esperando respuesta de {method}")
                self.response_cv.wait(timeout=remaining)
            message = self.responses.pop(request_id)
        if "error" in message:
            raise RuntimeError(json.dumps(message["error"], ensure_ascii=False))
        return message

    def wait_for_turn(self, turn_id: str, timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        with self.turn_cv:
            while True:
                state = self.turns.get(turn_id)
                if state and state.get("done"):
                    self.turns.pop(turn_id, None)
                    return state
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return {
                        "done": True,
                        "status": "failed",
                        "text": (state or {}).get("text", ""),
                        "error": {"message": f"Timeout esperando turn/completed ({timeout}s)"},
                        "events": (state or {}).get("events", []),
                    }
                self.turn_cv.wait(timeout=remaining)

    def _build_command(self) -> list[str]:
        configured = self.config.get("app_server_command") or DEFAULT_CONFIG["app_server_command"]
        if not isinstance(configured, list) or not configured:
            raise ValueError("config.app_server_command debe ser una lista")
        executable = self._resolved_executable(configured)
        if not executable:
            raise FileNotFoundError(f"No se encontro '{configured[0]}'")
        command = [executable, *configured[1:]]
        for override in self.config.get("app_server_config_overrides", []):
            command.extend(["-c", str(override)])
        return command

    def _public_command(self) -> list[str]:
        configured = self.config.get("app_server_command") or DEFAULT_CONFIG["app_server_command"]
        return [str(x) for x in configured]

    def _resolved_executable(self, configured: list[str] | None = None) -> str | None:
        command = configured or self.config.get("app_server_command") or DEFAULT_CONFIG["app_server_command"]
        return resolve_executable(str(command[0]))

    def _ensure_thread(self, config: dict, model: str) -> None:
        if self.thread_id and self.thread_model == model:
            return
        response = self.request(
            "thread/start",
            {
                "cwd": str(BASE_DIR),
                "model": model,
                "serviceTier": config.get("service_tier", self.config.get("service_tier")),
                "approvalPolicy": "never",
                "sandbox": "workspace-write",
                "ephemeral": True,
                "runtimeWorkspaceRoots": [str(BASE_DIR)],
                "baseInstructions": config.get("system_prompt", DEFAULT_CONFIG["system_prompt"]),
                "developerInstructions": (
                    "Responde de forma breve. No ejecutes herramientas salvo que el usuario pida "
                    "operar sobre archivos o el contexto no sea suficiente."
                ),
            },
            timeout=60,
        )
        self.thread_id = response["result"]["thread"]["id"]
        self.thread_model = model

    def _reader_loop(self) -> None:
        assert self.proc and self.proc.stdout
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "id" in message:
                with self.response_cv:
                    self.responses[message["id"]] = message
                    self.response_cv.notify_all()
            else:
                self._handle_notification(message)
        self.ready = False

    def _stderr_loop(self) -> None:
        assert self.proc and self.proc.stderr
        for line in self.proc.stderr:
            clean = line.rstrip()
            if clean:
                self.stderr_lines.append(clean)
                del self.stderr_lines[:-50]

    def _handle_notification(self, message: dict) -> None:
        method = message.get("method")
        params = message.get("params") or {}
        with self.turn_cv:
            turn_id = params.get("turnId")
            if method in {"turn/started", "turn/completed"}:
                turn = params.get("turn") or {}
                turn_id = turn.get("id")
            if turn_id:
                state = self.turns.setdefault(
                    turn_id,
                    {"text": "", "events": [], "status": "inProgress", "error": None, "done": False},
                )
                state["events"].append(method)
                if method == "item/agentMessage/delta":
                    state["text"] += params.get("delta", "")
                elif method == "item/completed":
                    item = params.get("item") or {}
                    if item.get("type") == "agentMessage" and item.get("text"):
                        state["text"] = item["text"]
                elif method == "error":
                    state["error"] = params.get("error") or {"message": "Error de Codex"}
                    state["status"] = "failed"
                elif method == "turn/completed":
                    turn = params.get("turn") or {}
                    state["status"] = turn.get("status", "completed")
                    state["error"] = turn.get("error") or state.get("error")
                    state["done"] = True
                    self.turn_cv.notify_all()
        self.notifications.append(message)
        del self.notifications[:-200]

    def _warnings(self, final: dict) -> list[str]:
        warnings = []
        failed_mcps = []
        for message in self.notifications[-80:]:
            if message.get("method") != "mcpServer/startupStatus/updated":
                continue
            params = message.get("params") or {}
            if params.get("status") == "failed":
                failed_mcps.append(f"{params.get('name')}: {params.get('error')}")
        if failed_mcps:
            warnings.append("MCPs con fallo en app-server: " + "; ".join(sorted(set(failed_mcps))))
        if final.get("events"):
            warnings.append("Eventos app-server: " + ", ".join(final["events"][-8:]))
        if self.config.get("app_server_config_overrides"):
            warnings.append(
                "App-server usa overrides: "
                + ", ".join(str(x) for x in self.config.get("app_server_config_overrides", []))
            )
        return warnings


def get_app_server_client(config: dict) -> CodexAppServerClient:
    global APP_SERVER_CLIENT
    with APP_SERVER_CLIENT_LOCK:
        if APP_SERVER_CLIENT is None:
            APP_SERVER_CLIENT = CodexAppServerClient(config)
        else:
            APP_SERVER_CLIENT.config.update(config)
        return APP_SERVER_CLIENT


def stop_app_server_client() -> None:
    global APP_SERVER_CLIENT
    with APP_SERVER_CLIENT_LOCK:
        if APP_SERVER_CLIENT is not None:
            APP_SERVER_CLIENT.stop()
            APP_SERVER_CLIENT = None


def extract_warnings(stderr: str) -> list[str]:
    warnings = []
    if "AuthRequired" in stderr and "linear.app" in stderr:
        warnings.append(
            "Codex reporto un MCP de Linear sin token OAuth valido. "
            "No bloqueo esta respuesta, pero puede ensuciar stderr o demorar la ejecucion."
        )
    elif "AuthRequired" in stderr or "invalid_token" in stderr:
        warnings.append(
            "Codex reporto un token OAuth invalido en una herramienta/MCP configurado."
        )
    if "Reading prompt from stdin" in stderr:
        warnings.append("Codex recibio el prompt por stdin correctamente.")
    return warnings


class AppHandler(BaseHTTPRequestHandler):
    server_version = "CodexChatPOC/0.1"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.serve_static("index.html")
            return
        if parsed.path.startswith("/static/"):
            self.serve_static(parsed.path.removeprefix("/static/"))
            return
        if parsed.path == "/api/health":
            self.handle_health()
            return
        if parsed.path == "/api/config":
            self.handle_config()
            return
        if parsed.path == "/api/files":
            json_response(self, 200, {"files": list_data_files()})
            return
        if parsed.path == "/api/file":
            query = parse_qs(parsed.query)
            self.handle_file(query.get("name", [""])[0])
            return
        json_response(self, 404, {"error": "Ruta no encontrada"})

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path == "/api/chat":
            self.handle_chat()
            return
        json_response(self, 404, {"error": "Ruta no encontrada"})

    def serve_static(self, relative: str) -> None:
        relative = relative.replace("\\", "/").lstrip("/") or "index.html"
        path = (STATIC_DIR / relative).resolve()
        static_root = STATIC_DIR.resolve()
        if path != static_root and static_root in path.parents and path.exists() and path.is_file():
            content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            text_response(self, 200, path.read_bytes(), content_type)
            return
        json_response(self, 404, {"error": "Archivo no encontrado"})

    def handle_health(self) -> None:
        config = load_config()
        command = config.get("codex_command") or []
        executable = resolve_executable(command[0]) if command else None
        app_status = None
        if config.get("codex_mode") == "app_server":
            client = get_app_server_client(config)
            if config.get("app_server_autostart", True):
                try:
                    client.start()
                except Exception as exc:
                    app_status = {"running": False, "error": str(exc)}
                else:
                    app_status = client.status()
            else:
                app_status = client.status()
        json_response(
            self,
            200,
            {
                "ok": True,
                "codex_available": executable is not None,
                "codex_path": executable,
                "codex_mode": config.get("codex_mode"),
                "model": config.get("model"),
                "reasoning_effort": config.get("reasoning_effort"),
                "app_server": app_status,
                "cwd": str(BASE_DIR),
                "data_files": len(list_data_files()),
            },
        )

    def handle_config(self) -> None:
        config = load_config()
        public_config = {
            "codex_mode": config.get("codex_mode"),
            "codex_command": config.get("codex_command"),
            "app_server_command": config.get("app_server_command"),
            "app_server_config_overrides": config.get("app_server_config_overrides"),
            "model": config.get("model"),
            "reasoning_effort": config.get("reasoning_effort"),
            "service_tier": config.get("service_tier"),
            "codex_timeout_seconds": config.get("codex_timeout_seconds"),
            "app_server_turn_timeout_seconds": config.get("app_server_turn_timeout_seconds"),
            "max_context_file_bytes": config.get("max_context_file_bytes"),
        }
        json_response(self, 200, {"config": public_config, "files": list_data_files()})

    def handle_file(self, name: str) -> None:
        try:
            config = load_config()
            safe_name, content = read_context_file(
                name,
                int(config.get("max_context_file_bytes", DEFAULT_CONFIG["max_context_file_bytes"])),
            )
        except (FileNotFoundError, ValueError) as exc:
            json_response(self, 400, {"error": str(exc)})
            return
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            parsed = None
        json_response(self, 200, {"name": safe_name, "raw": content, "json": parsed})

    def handle_chat(self) -> None:
        config = load_config()
        max_request_bytes = int(config.get("max_request_bytes", DEFAULT_CONFIG["max_request_bytes"]))
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > max_request_bytes:
            json_response(self, 413, {"error": "Request invalido o demasiado grande"})
            return

        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except json.JSONDecodeError as exc:
            json_response(self, 400, {"error": f"JSON invalido: {exc}"})
            return

        message = str(payload.get("message", "")).strip()
        context_file = str(payload.get("context_file", "")).strip()
        if not message:
            json_response(self, 400, {"error": "message es requerido"})
            return

        context_name = None
        context_text = None
        if context_file:
            try:
                context_name, context_text = read_context_file(
                    context_file,
                    int(config.get("max_context_file_bytes", DEFAULT_CONFIG["max_context_file_bytes"])),
                )
            except (FileNotFoundError, ValueError) as exc:
                json_response(self, 400, {"error": str(exc)})
                return

        prompt = (
            config.get("system_prompt", DEFAULT_CONFIG["system_prompt"])
            + "\n\n"
            + build_prompt(message, context_name, context_text)
        )
        started = time.monotonic()
        result = local_fast_response(message)
        if result is not None:
            result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        else:
            try:
                if config.get("codex_mode") == "app_server":
                    result = get_app_server_client(config).send_turn(
                        build_prompt(message, context_name, context_text),
                        config,
                    )
                else:
                    result = run_codex(prompt, config)
            except Exception as exc:
                if config.get("fallback_to_exec"):
                    result = run_codex(prompt, config)
                    result.setdefault("warnings", []).append(
                        f"App-server fallo y se uso fallback codex exec: {exc}"
                    )
                else:
                    result = {
                        "ok": False,
                        "error": str(exc),
                        "stdout": "",
                        "stderr": "",
                        "warnings": ["No se uso fallback a codex exec."],
                        "elapsed_seconds": round(time.monotonic() - started, 3),
                        "command": ["codex", "app-server"],
                        "model": config.get("model"),
                    }
        json_response(
            self,
            200 if result.get("ok") else 502,
            {
                "id": str(uuid.uuid4()),
                "ok": bool(result.get("ok")),
                "context_file": context_name,
                "result": result,
            },
        )

    def log_message(self, fmt: str, *args: object) -> None:
        print("%s - %s" % (self.address_string(), fmt % args))


def main() -> None:
    parser = argparse.ArgumentParser(description="POC local de chat via Codex CLI")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()

    STATIC_DIR.mkdir(exist_ok=True)
    DATA_DIR.mkdir(exist_ok=True)
    server = ThreadingHTTPServer((args.host, args.port), AppHandler)
    print(f"Servidor listo en http://{args.host}:{args.port}")
    config = load_config()
    if config.get("codex_mode") == "app_server" and config.get("app_server_autostart", True):
        try:
            get_app_server_client(config).start()
            print("Codex app-server listo")
        except Exception as exc:
            print(f"Codex app-server no inicio: {exc}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nCerrando servidor")
    finally:
        stop_app_server_client()
        server.server_close()


if __name__ == "__main__":
    atexit.register(stop_app_server_client)
    main()
