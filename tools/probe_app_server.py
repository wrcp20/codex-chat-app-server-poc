from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any


BASE_DIR = Path(__file__).resolve().parents[1]
CODEX_CMD = Path.home() / "AppData" / "Roaming" / "npm" / "codex.CMD"


class JsonRpcProbe:
    def __init__(self) -> None:
        self.proc: subprocess.Popen[str] | None = None
        self.next_id = 1

    def start(self) -> None:
        self.proc = subprocess.Popen(
            [str(CODEX_CMD), "app-server", "--listen", "stdio://"],
            cwd=BASE_DIR,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

    def stop(self) -> None:
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()

    def request(self, method: str, params: dict[str, Any], timeout: float = 30) -> dict[str, Any]:
        if not self.proc or not self.proc.stdin or not self.proc.stdout:
            raise RuntimeError("process not started")
        request_id = self.next_id
        self.next_id += 1
        payload = {"id": request_id, "method": method, "params": params}
        self.proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
        self.proc.stdin.flush()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                if self.proc.poll() is not None:
                    stderr = self.proc.stderr.read() if self.proc.stderr else ""
                    raise RuntimeError(f"app-server exited: {self.proc.returncode}\n{stderr}")
                time.sleep(0.05)
                continue
            message = json.loads(line)
            print("RECV", json.dumps(message, ensure_ascii=False)[:1200])
            if message.get("id") == request_id:
                return message
        raise TimeoutError(method)

    def read_until_turn_done(self, thread_id: str, turn_id: str, timeout: float = 120) -> dict[str, Any]:
        if not self.proc or not self.proc.stdout:
            raise RuntimeError("process not started")
        deadline = time.monotonic() + timeout
        text = []
        completed = None
        events = []
        while time.monotonic() < deadline:
            line = self.proc.stdout.readline()
            if not line:
                if self.proc.poll() is not None:
                    stderr = self.proc.stderr.read() if self.proc.stderr else ""
                    raise RuntimeError(f"app-server exited: {self.proc.returncode}\n{stderr}")
                time.sleep(0.05)
                continue
            message = json.loads(line)
            print("EVT", json.dumps(message, ensure_ascii=False)[:1600])
            events.append(message.get("method", "response"))
            params = message.get("params") or {}
            if message.get("method") == "item/agentMessage/delta":
                if params.get("threadId") == thread_id and params.get("turnId") == turn_id:
                    text.append(params.get("delta", ""))
            if message.get("method") == "item/completed":
                item = params.get("item") or {}
                if params.get("threadId") == thread_id and params.get("turnId") == turn_id:
                    if item.get("type") == "agentMessage" and item.get("text"):
                        text = [item["text"]]
            if message.get("method") == "turn/completed":
                turn = params.get("turn") or {}
                if params.get("threadId") == thread_id and turn.get("id") == turn_id:
                    completed = turn
                    break
        if completed is None:
            raise TimeoutError(f"turn {turn_id}")
        return {"text": "".join(text).strip(), "turn": completed, "events": events}


def main() -> int:
    print("codex_cmd", CODEX_CMD)
    probe = JsonRpcProbe()
    probe.start()
    try:
        init = probe.request(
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
            timeout=20,
        )
        print("INIT", json.dumps(init, ensure_ascii=False)[:1200])

        models = probe.request("model/list", {}, timeout=30)
        print("MODELS", json.dumps(models, ensure_ascii=False)[:4000])

        thread = probe.request(
            "thread/start",
            {
                "cwd": str(BASE_DIR),
                "model": os.environ.get("CODEX_CHAT_MODEL", "gpt-5.4-mini"),
                "approvalPolicy": "never",
                "sandbox": "workspace-write",
                "ephemeral": True,
                "baseInstructions": "Responde en espanol de forma breve.",
                "developerInstructions": "No ejecutes herramientas para esta prueba.",
            },
            timeout=60,
        )
        print("THREAD", json.dumps(thread, ensure_ascii=False)[:1600])
        thread_id = thread["result"]["thread"]["id"]

        turn = probe.request(
            "turn/start",
            {
                "threadId": thread_id,
                "input": [{"type": "text", "text": "Responde exactamente APP_SERVER_OK"}],
                "model": os.environ.get("CODEX_CHAT_MODEL", "gpt-5.4-mini"),
                "effort": "low",
                "summary": "none",
            },
            timeout=120,
        )
        print("TURN", json.dumps(turn, ensure_ascii=False)[:4000])
        turn_id = turn["result"]["turn"]["id"]
        done = probe.read_until_turn_done(thread_id, turn_id, timeout=120)
        print("DONE", json.dumps(done, ensure_ascii=False)[:4000])
        return 0
    finally:
        probe.stop()


if __name__ == "__main__":
    sys.exit(main())
