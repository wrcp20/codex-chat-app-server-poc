from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request


def request_json(base_url: str, path: str, payload: dict | None = None, timeout: int = 20) -> tuple[int, dict]:
    data = None
    headers = {}
    method = "GET"
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
        method = "POST"
    request = urllib.request.Request(
        base_url.rstrip("/") + path,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(body)
        except json.JSONDecodeError:
            parsed = {"raw": body}
        return exc.code, parsed


def check(name: str, ok: bool, detail: str) -> bool:
    status = "OK" if ok else "FAIL"
    print(f"[{status}] {name}: {detail}")
    return ok


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke tests del Codex Chat POC")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--skip-chat", action="store_true", help="No prueba /api/chat")
    parser.add_argument(
        "--include-model-chat",
        action="store_true",
        help="Invoca el modelo por Codex app-server; puede tardar o fallar por limites de uso.",
    )
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()

    failures = 0

    started = time.time()
    status, health = request_json(args.base_url, "/api/health", timeout=10)
    failures += not check("health", status == 200 and health.get("ok"), f"status={status}")
    failures += not check(
        "codex disponible",
        bool(health.get("codex_available")),
        str(health.get("codex_path") or health),
    )

    status, files = request_json(args.base_url, "/api/files", timeout=10)
    names = [item.get("name") for item in files.get("files", [])]
    failures += not check("files", status == 200 and "cliente-demo.json" in names, ", ".join(names))

    status, file_payload = request_json(args.base_url, "/api/file?name=cliente-demo.json", timeout=10)
    failures += not check(
        "file demo",
        status == 200 and file_payload.get("json", {}).get("cliente", {}).get("id") == "demo-001",
        f"status={status}",
    )

    if not args.skip_chat:
        status, fast = request_json(
            args.base_url,
            "/api/chat",
            payload={"message": "que hora es?", "context_file": ""},
            timeout=20,
        )
        fast_result = fast.get("result", {})
        failures += not check(
            "chat local rapido",
            status == 200 and fast.get("ok") and fast_result.get("command") == ["local-fast-path"],
            f"status={status}, stdout={fast_result.get('stdout', '')!r}",
        )

    if args.include_model_chat:
        status, chat = request_json(
            args.base_url,
            "/api/chat",
            payload={"message": "Responde exactamente TEST_OK", "context_file": "cliente-demo.json"},
            timeout=args.timeout,
        )
        result = chat.get("result", {})
        stdout = result.get("stdout", "")
        failures += not check(
            "chat codex",
            status == 200 and chat.get("ok") and "TEST_OK" in stdout,
            f"status={status}, stdout={stdout!r}",
        )
        for warning in result.get("warnings", []):
            print(f"[WARN] {warning}")

    elapsed = round(time.time() - started, 2)
    print(f"Tiempo total: {elapsed}s")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
