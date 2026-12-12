"""Console stream hardening for frozen builds (EDW-38).

The Windows release smoke test crashed at import: ``setup_logging`` printed
"✓" to a cp1252 console and raised ``UnicodeEncodeError``. Windowed
PyInstaller builds can also start with ``sys.stdout``/``sys.stderr`` = None.
"""

import io
import logging
import os
import sys

import pytest

from omnix.utils import cleanup_logging, configure_console_streams, setup_logging


def _cp1252_stream():
    raw = io.BytesIO()
    return raw, io.TextIOWrapper(raw, encoding="cp1252")


@pytest.mark.unit
def test_cp1252_stdout_can_print_non_ascii(monkeypatch):
    raw, stream = _cp1252_stream()
    monkeypatch.setattr(sys, "stdout", stream)

    configure_console_streams()
    print("✓ ⚠️ 🎮")
    sys.stdout.flush()

    assert sys.stdout is stream
    # TextIOWrapper(newline=None) writes "\n" as os.linesep, so "\r\n" on Windows.
    assert raw.getvalue().decode("utf-8") == "✓ ⚠️ 🎮" + os.linesep


@pytest.mark.unit
def test_none_streams_are_replaced_with_writable_sinks(monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)

    configure_console_streams()
    try:
        assert sys.stdout is not None and sys.stderr is not None
        print("✓ discarded")
        print("✓ discarded", file=sys.stderr)
    finally:
        sys.stdout.close()
        sys.stderr.close()


@pytest.mark.unit
def test_setup_logging_under_cp1252_stdout(monkeypatch, tmp_path):
    raw, stream = _cp1252_stream()
    monkeypatch.setattr(sys, "stdout", stream)
    monkeypatch.setenv("OMNIX_CONFIG_DIR", str(tmp_path))

    log_path = setup_logging()
    try:
        console = [
            h
            for h in logging.getLogger().handlers
            if type(h) is logging.StreamHandler  # FileHandler subclasses StreamHandler
        ]
        assert [h.stream for h in console] == [stream]
        logging.getLogger("test").info("✓ logged")
        stream.flush()
    finally:
        cleanup_logging(log_path)

    output = raw.getvalue().decode("utf-8")
    assert "✓ Log file will be created at" in output
    assert "✓ logged" in output
