"""Start the whole app with one command.

Runs three processes from the repo root:
  1. AI sidecar   — `bun server.js` in ai-service/ (127.0.0.1:8091)
  2. Robyn API    — `api.py` (127.0.0.1:8080)
  3. Vite frontend— `npm run dev` in frontend/ (http://localhost:5173)

A shared random token is generated/read at data/ai/token and passed to the
sidecar and the API via AI_SIDECAR_TOKEN. Press Ctrl+C to stop everything
(Windows child process trees are killed with taskkill /T /F).
"""

from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKEN_FILE = ROOT / "data" / "ai" / "token"


def ensure_token() -> str:
    """Create the shared sidecar token atomically if it does not exist."""
    if TOKEN_FILE.exists():
        token = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if token:
            return token
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_hex(32)
    try:
        fd = os.open(str(TOKEN_FILE), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        existing = TOKEN_FILE.read_text(encoding="utf-8").strip()
        if existing:
            return existing
        # Repair an empty/corrupt token file written by an interrupted run.
        TOKEN_FILE.write_text(token, encoding="utf-8")
        return token
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(token)
    return token


def die(message: str) -> None:
    print(f"\n✖ {message}", file=sys.stderr)
    raise SystemExit(1)


def terminate(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
            )
        else:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
    except Exception:  # noqa: BLE001
        pass


def main() -> int:
    bun = shutil.which("bun")
    if not bun:
        die("Bun is required for the AI sidecar: https://bun.sh")

    if not (ROOT / "ai-service" / "node_modules" / "@opencode" / "sdk").exists():
        die("AI sidecar dependencies are missing. Run: cd ai-service && bun install")

    frontend_dir = ROOT / "frontend"
    if not (frontend_dir / "node_modules").exists():
        die("Frontend dependencies are missing. Run: cd frontend && npm install")

    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm") or shutil.which("npm")
    if not npm:
        die("npm is required for the Vite frontend")

    token = ensure_token()
    env = os.environ.copy()
    env["AI_SIDECAR_TOKEN"] = token
    env["AI_TOKEN_FILE"] = str(TOKEN_FILE)

    commands = [
        ("AI sidecar", [bun, "server.js"], ROOT / "ai-service"),
        ("API", [sys.executable, "api.py"], ROOT),
        ("Frontend", [npm, "run", "dev"], frontend_dir),
    ]

    procs: list[tuple[str, subprocess.Popen]] = []
    try:
        for name, cmd, cwd in commands:
            print(f"• Starting {name}: {' '.join(cmd)} (cwd: {cwd})")
            procs.append((name, subprocess.Popen(cmd, cwd=str(cwd), env=env)))

        print("\nProcess Mining AI is starting:")
        print("  Frontend  http://localhost:5173")
        print("  API       http://127.0.0.1:8080")
        print("  Sidecar   http://127.0.0.1:8091 (internal, token-protected)")
        print("Press Ctrl+C to stop all three.\n")

        while True:
            time.sleep(0.5)
            for name, proc in procs:
                code = proc.poll()
                if code is not None:
                    print(f"\n{name} exited with code {code}. Stopping the others…")
                    return code if code else 1
    except KeyboardInterrupt:
        print("\nStopping all processes…")
        return 0
    finally:
        for _name, proc in reversed(procs):
            terminate(proc)


if __name__ == "__main__":
    raise SystemExit(main())
