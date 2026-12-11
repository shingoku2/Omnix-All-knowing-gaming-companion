"""Tests for scripts/smoke_test_frozen.py, the release workflow's frozen-build check (EDW-38)."""

import importlib.util
import os
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]

# These launch real child processes and write real files, so they live in the
# integration suite (AGENTS.md: unit tests mock processes and files).
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        sys.platform == "win32", reason="fake executables are POSIX shebang scripts"
    ),
]


@pytest.fixture(scope="module")
def smoke():
    path = REPO_ROOT / "scripts" / "smoke_test_frozen.py"
    spec = importlib.util.spec_from_file_location("smoke_test_frozen", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fake_app(tmp_path: Path, body: str) -> Path:
    """Write an executable Python script that mimics the frozen app."""
    exe = tmp_path / "fake_omnix"
    exe.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "logs = Path(os.environ['OMNIX_CONFIG_DIR']) / 'logs'\n"
        "logs.mkdir(parents=True, exist_ok=True)\n"
        "log = logs / 'gaming_ai_assistant_20260101_000000.log'\n" + body,
        encoding="utf-8",
    )
    exe.chmod(0o755)
    return exe


def test_passes_when_app_keeps_running_and_logs_marker(smoke, tmp_path, capsys):
    exe = _fake_app(
        tmp_path,
        "assert os.environ['QT_QPA_PLATFORM'] == 'offscreen'\n"
        "assert os.environ['OMNIX_SKIP_SETUP_WIZARD'] == '1'\n"
        "log.write_text('INFO - Calling run_gui()...\\n')\n"
        "time.sleep(60)\n",
    )
    start = time.monotonic()
    assert smoke.main([str(exe), "--timeout", "1.5"]) == 0
    # The checker must wait out the timeout, not pass on an immediate check.
    assert time.monotonic() - start >= 1.4
    assert "SMOKE TEST PASSED" in capsys.readouterr().out


def test_fails_when_app_exits_early(smoke, tmp_path, capsys):
    exe = _fake_app(
        tmp_path,
        "log.write_text('INFO - Calling run_gui()...\\nboom traceback\\n')\n"
        "print('stdout says bye')\n"
        "sys.exit(3)\n",
    )
    assert smoke.main([str(exe), "--timeout", "3"]) == 1
    captured = capsys.readouterr()
    assert "exited early with code 3" in captured.err
    assert "boom traceback" in captured.out  # log tail
    assert "stdout says bye" in captured.out


def test_fails_without_log_marker(smoke, tmp_path, capsys):
    exe = _fake_app(tmp_path, "log.write_text('INFO - Step 1\\n')\ntime.sleep(60)\n")
    assert smoke.main([str(exe), "--timeout", "1"]) == 1
    assert "does not contain 'Calling run_gui()'" in capsys.readouterr().err


def test_fails_for_missing_executable(smoke, tmp_path):
    assert smoke.main([str(tmp_path / "missing"), "--timeout", "1"]) == 1


def test_uses_fresh_config_dir_each_run(smoke, tmp_path, monkeypatch):
    real_home_dir = tmp_path / "home-config"
    monkeypatch.setenv("OMNIX_CONFIG_DIR", str(real_home_dir))
    seen = tmp_path / "seen_config_dirs.txt"
    exe = _fake_app(
        tmp_path,
        f"seen = open({str(seen)!r}, 'a', encoding='utf-8')\n"
        "seen.write(os.environ['OMNIX_CONFIG_DIR'] + '\\n')\n"
        "seen.close()\n"
        "log.write_text('Calling run_gui()')\n"
        "time.sleep(60)\n",
    )
    assert smoke.main([str(exe), "--timeout", "1"]) == 0
    assert smoke.main([str(exe), "--timeout", "1"]) == 0
    config_dirs = seen.read_text(encoding="utf-8").splitlines()
    assert len(config_dirs) == 2 and config_dirs[0] != config_dirs[1]
    assert str(real_home_dir) not in config_dirs
    assert not real_home_dir.exists()
    assert os.environ["OMNIX_CONFIG_DIR"] == str(real_home_dir)
