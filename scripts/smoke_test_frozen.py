"""Smoke test a frozen (PyInstaller) Omnix build (EDW-38).

Usage:
    python scripts/smoke_test_frozen.py dist/Omnix/Omnix [--timeout 15]

Launches the executable headless (QT_QPA_PLATFORM=offscreen) with a fresh,
throwaway profile directory (OMNIX_CONFIG_DIR), waits ``--timeout`` seconds and
passes only if the process is still running and its log file contains
"Calling run_gui()". The Windows build is windowed and has no stdout, so the
log file under ``<OMNIX_CONFIG_DIR>/logs`` is the evidence on every OS.
Prints the tail of the log (and of any captured stdout/stderr) on failure.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

LOG_MARKER = "Calling run_gui()"
LOG_GLOB = "gaming_ai_assistant_*.log"
TAIL_LINES = 80


def _tail(path: Path, lines: int = TAIL_LINES) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"<could not read {path}: {exc}>"
    return "\n".join(text.splitlines()[-lines:])


def _stop(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=15)
    except subprocess.TimeoutExpired:
        print(f"warning: process {proc.pid} did not exit after kill", file=sys.stderr)


def smoke_test(executable: Path, timeout: float, work_dir: Path) -> list[str]:
    """Run the executable and return a list of failure messages (empty on success)."""
    config_dir = work_dir / "config"
    config_dir.mkdir()
    output_path = work_dir / "output.txt"

    env = dict(os.environ)
    env.update(
        QT_QPA_PLATFORM="offscreen",
        OMNIX_CONFIG_DIR=str(config_dir),
        OMNIX_SKIP_SETUP_WIZARD="1",
    )

    print(f"Launching {executable} (OMNIX_CONFIG_DIR={config_dir}) for {timeout:g}s")
    failures = []
    with output_path.open("wb") as output:
        # cwd is the scratch dir so a stray .env in the checkout is not loaded.
        # The argv is a list (no shell) holding only the executable path the
        # release workflow passes on the command line, so there is nothing to
        # inject into.
        # nosemgrep: python.lang.security.audit.dangerous-subprocess-use-audit
        proc = subprocess.Popen(
            [str(executable)], cwd=work_dir, env=env, stdout=output, stderr=subprocess.STDOUT
        )
        try:
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline and proc.poll() is None:
                time.sleep(0.5)
            if proc.poll() is None:
                print(f"OK: process {proc.pid} still running after {timeout:g}s")
            else:
                failures.append(f"process exited early with code {proc.returncode}")
        finally:
            _stop(proc)

    logs = sorted((config_dir / "logs").glob(LOG_GLOB))
    if not logs:
        failures.append(f"no {LOG_GLOB} written under {config_dir / 'logs'}")
    else:
        log_text = "".join(p.read_text(encoding="utf-8", errors="replace") for p in logs)
        if LOG_MARKER in log_text:
            print(f"OK: {logs[-1].name} contains {LOG_MARKER!r}")
        else:
            failures.append(f"log does not contain {LOG_MARKER!r}")

    if failures:
        for log in logs:
            print(f"\n----- last {TAIL_LINES} lines of {log} -----")
            print(_tail(log))
        print(f"\n----- last {TAIL_LINES} lines of stdout/stderr -----")
        print(_tail(output_path) or "<empty>")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Smoke test a frozen Omnix build.")
    parser.add_argument("executable", type=Path)
    parser.add_argument("--timeout", type=float, default=15.0, help="seconds to run (default 15)")
    args = parser.parse_args(argv)

    if not args.executable.is_file():
        print(f"FAIL: executable not found: {args.executable}", file=sys.stderr)
        return 1

    work_dir = Path(tempfile.mkdtemp(prefix="omnix-smoke-"))
    try:
        failures = smoke_test(args.executable.resolve(), args.timeout, work_dir)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

    if failures:
        print("\nSMOKE TEST FAILED:\n  " + "\n  ".join(failures), file=sys.stderr)
        return 1
    print("SMOKE TEST PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
