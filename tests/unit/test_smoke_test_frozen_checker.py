"""Mocked unit tests for scripts/smoke_test_frozen.py (EDW-38).

No real process is started and no clock time passes: subprocess.Popen and the
script's time module are replaced, so these run on Windows, macOS and Linux.
The end-to-end checks with a real child process are in
tests/integration/test_smoke_test_frozen.py.
"""

import importlib.util
import os
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
MARKER_LINE = "INFO - Calling run_gui()...\n"


@pytest.fixture
def smoke():
    path = REPO_ROOT / "scripts" / "smoke_test_frozen.py"
    spec = importlib.util.spec_from_file_location("smoke_test_frozen_unit", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeClock:
    """Stands in for the script's ``time`` module; sleep() advances monotonic()."""

    def __init__(self):
        self.now = 1000.0
        self.slept = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.slept += seconds


class FakeProc:
    pid = 4242

    def __init__(self, exit_at=None, clock=None):
        # exit_at: clock time at which the "app" exits with code 3 (None = never).
        self._exit_at = exit_at
        self._clock = clock
        self.returncode = None
        self.killed = False

    def poll(self):
        if self.returncode is None and self._exit_at is not None:
            if self._clock.monotonic() >= self._exit_at:
                self.returncode = 3
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9

    def wait(self, timeout=None):
        return self.returncode


@pytest.fixture
def launch(smoke, monkeypatch):
    """Replace Popen and time; return a dict that records the launch."""
    clock = FakeClock()
    monkeypatch.setattr(smoke, "time", clock)
    state = {"clock": clock, "log_text": MARKER_LINE, "exit_after": None}

    def fake_popen(argv, cwd, env, stdout, stderr):
        state.update(argv=argv, cwd=cwd, env=env)
        if state["log_text"] is not None:
            logs = Path(env["OMNIX_CONFIG_DIR"]) / "logs"
            logs.mkdir(parents=True)
            (logs / "gaming_ai_assistant_20260101_000000.log").write_text(
                state["log_text"], encoding="utf-8"
            )
        exit_at = None if state["exit_after"] is None else clock.now + state["exit_after"]
        state["proc"] = FakeProc(exit_at=exit_at, clock=clock)
        return state["proc"]

    monkeypatch.setattr(smoke.subprocess, "Popen", fake_popen)
    return state


def test_passes_after_waiting_out_the_timeout(smoke, launch, tmp_path):
    exe = tmp_path / "Omnix.exe"

    failures = smoke.smoke_test(exe, timeout=15, work_dir=tmp_path)

    assert failures == []
    assert launch["clock"].slept >= 15
    assert launch["proc"].killed


def test_launches_headless_with_a_throwaway_profile(smoke, launch, tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIX_CONFIG_DIR", "/real/profile")
    exe = tmp_path / "Omnix.exe"

    smoke.smoke_test(exe, timeout=1, work_dir=tmp_path)

    assert launch["argv"] == [str(exe)]
    assert launch["cwd"] == tmp_path
    env = launch["env"]
    assert env["QT_QPA_PLATFORM"] == "offscreen"
    assert env["OMNIX_SKIP_SETUP_WIZARD"] == "1"
    assert env["OMNIX_CONFIG_DIR"] == str(tmp_path / "config")
    # The rest of the parent environment is passed through unchanged.
    assert env["PATH"] == os.environ["PATH"]


def test_fails_when_the_app_exits_early(smoke, launch, tmp_path, capsys):
    launch["exit_after"] = 2

    failures = smoke.smoke_test(tmp_path / "Omnix", timeout=15, work_dir=tmp_path)

    assert failures == ["process exited early with code 3"]
    # It stops polling once the process is gone instead of sleeping out the timeout.
    assert launch["clock"].slept < 15
    assert "last 80 lines" in capsys.readouterr().out


def test_fails_when_no_log_is_written(smoke, launch, tmp_path):
    launch["log_text"] = None

    failures = smoke.smoke_test(tmp_path / "Omnix", timeout=1, work_dir=tmp_path)

    assert len(failures) == 1
    assert failures[0].startswith("no gaming_ai_assistant_*.log written under")


def test_fails_when_the_log_lacks_the_marker(smoke, launch, tmp_path):
    launch["log_text"] = "INFO - starting\nERROR - Qt platform plugin could not be loaded\n"

    failures = smoke.smoke_test(tmp_path / "Omnix", timeout=1, work_dir=tmp_path)

    assert failures == ["log does not contain 'Calling run_gui()'"]


def test_main_fails_fast_when_the_executable_is_missing(smoke, capsys, tmp_path):
    assert smoke.main([str(tmp_path / "missing.exe")]) == 1
    assert "executable not found" in capsys.readouterr().err
