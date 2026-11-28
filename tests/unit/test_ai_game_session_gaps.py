"""Unit tests covering AI providers, router, assistant, game detector/profiles/watcher, and session coaching/logging."""

from __future__ import annotations

import asyncio
import gc
import json
import sys
import threading
import types
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import psutil
import pytest
import requests

from omnix.ai_assistant import AIAssistant
from omnix.ai_router import AIRouter, reset_router
from omnix.config import Config
from omnix.game_detector import GameDetector
from omnix.game_profile import GameProfile, GameProfileStore
from omnix.game_watcher import GameWatcher
from omnix.provider_tester import ProviderTester
from omnix.providers import (
    OllamaProvider,
    OpenAIProvider,
    ProviderConnectionError,
    ProviderError,
    get_provider,
)
from omnix.session_coaching import SessionCoach
from omnix.session_logger import SessionLogger


@pytest.mark.unit
class TestProviderTesterGaps:
    def test_ollama_pydantic_models_and_truncation(self, monkeypatch):
        model_objs = [SimpleNamespace(model=f"m{i}:latest") for i in range(7)]
        fake_client = MagicMock()
        fake_client.list.return_value = SimpleNamespace(models=model_objs)
        fake_ollama = types.SimpleNamespace(Client=lambda host, timeout: fake_client)
        monkeypatch.setitem(sys.modules, "ollama", fake_ollama)

        ok, msg = ProviderTester.test_ollama("http://localhost:11434")
        assert ok is True
        assert "7 model" in msg
        assert "+2 more" in msg

        # models=None handled cleanly
        fake_client.list.return_value = SimpleNamespace(models=None)
        ok_empty, msg_empty = ProviderTester.test_ollama("http://localhost:11434")
        assert ok_empty is True
        assert "no models" in msg_empty.lower()

    def test_ollama_errors_connection_and_timeout(self, monkeypatch):
        def make_client(exc):
            c = MagicMock()
            c.list.side_effect = exc
            return c

        monkeypatch.setitem(
            sys.modules,
            "ollama",
            types.SimpleNamespace(
                Client=lambda host, timeout: make_client(TimeoutError("timed out"))
            ),
        )
        ok, msg = ProviderTester.test_ollama("http://localhost:11434")
        assert ok is False
        assert "timeout" in msg.lower()

        monkeypatch.setitem(
            sys.modules,
            "ollama",
            types.SimpleNamespace(
                Client=lambda host, timeout: make_client(ConnectionError("Connection refused"))
            ),
        )
        ok2, msg2 = ProviderTester.test_ollama("http://localhost:11434")
        assert ok2 is False
        assert "cannot connect" in msg2.lower()


@pytest.mark.unit
class TestProvidersAndRouterGaps:
    def test_ollama_chat_streaming_none_content_options_copy_and_timeout(self):
        provider = OllamaProvider.__new__(OllamaProvider)
        provider.base_url = "http://localhost:11434"
        provider.default_model = "llama3"
        provider.client = MagicMock()
        provider.is_configured = lambda: True

        # Streaming iterator response (both dict and object chunks) + caller options not mutated
        provider.client.chat.return_value = iter(
            [
                {"message": {"content": "Hello "}},
                SimpleNamespace(message=SimpleNamespace(content="world")),
            ]
        )
        caller_opts = {"num_ctx": 2048}
        out = provider.chat(
            [{"role": "user", "content": "hi"}],
            temperature=0.5,
            stream=True,
            options=caller_opts,
        )
        assert out["content"] == "Hello world"
        assert caller_opts == {"num_ctx": 2048}

        # None content becomes empty string
        provider.client.chat.return_value = {"message": {"content": None}}
        assert provider.chat([{"role": "user", "content": "hi"}])["content"] == ""

        # Timeout error mapped to ProviderConnectionError
        provider.client.chat.side_effect = RuntimeError("request timed out")
        with pytest.raises(ProviderConnectionError):
            provider.chat([{"role": "user", "content": "hi"}])

    def test_openai_provider_errors_and_response_parsing(self):
        provider = OpenAIProvider(api_key="sk-test", default_model="gpt-4o")

        with patch("requests.post", side_effect=requests.Timeout("slow")):
            with pytest.raises(ProviderConnectionError):
                provider.generate_response("sys", "hi")

        bad_resp = MagicMock()
        bad_resp.raise_for_status.return_value = None
        bad_resp.json.return_value = {"choices": []}
        with patch("requests.post", return_value=bad_resp):
            with pytest.raises(ProviderError):
                provider.generate_response("sys", "hi")

        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {"choices": [{"message": {"content": "answer"}}]}
        with patch("requests.post", return_value=ok_resp):
            assert provider.generate_response("sys", "hi") == "answer"

    def test_get_provider_handles_none_provider_value(self, monkeypatch):
        fake_provider = MagicMock()
        monkeypatch.setattr("omnix.providers.OllamaProvider", lambda **kw: fake_provider)
        assert get_provider({"AI_PROVIDER": None}) is fake_provider

    def test_ai_router_lifecycle_status_and_host_reset(self, tmp_path, monkeypatch):
        from omnix.providers import ProviderHealth

        reset_router()
        cfg = Config(require_keys=False, config_dir=str(tmp_path))

        fake_provider = MagicMock()
        fake_provider.chat.return_value = {"content": "reply"}
        fake_provider.list_models.return_value = ["llama3", "mistral"]
        fake_provider.test_connection.return_value = ProviderHealth(
            is_healthy=True, message="ok", details={"models": ["llama3"]}
        )
        fake_provider.default_model = "llama3"
        fake_provider.base_url = "http://localhost:11434"
        fake_provider.is_configured.return_value = True

        monkeypatch.setattr("omnix.providers.OllamaProvider", lambda **kw: fake_provider)

        router = AIRouter(config=cfg)
        result = router.chat([{"role": "user", "content": "hi"}])
        assert result["content"] == "reply"
        assert router.list_models() == ["llama3", "mistral"]

        status = router.get_provider_status()
        assert status["healthy"] is True
        assert status["error_type"] is None

        router.set_model("mistral")
        assert cfg.ollama_model == "mistral"

        # If set_host fails to initialize provider, stale _provider is cleared
        def fail_init(**kw):
            raise RuntimeError("bad host")

        monkeypatch.setattr("omnix.providers.OllamaProvider", fail_init)
        router.set_host("http://bad:11434")
        assert router._provider is None
        bad_status = router.get_provider_status()
        assert bad_status["healthy"] is False
        assert bad_status["error_type"] == "configuration"


@pytest.mark.unit
class TestAIAssistantFixes:
    def test_provider_arg_profile_prompt_history_and_errors(self, tmp_path):
        fake_provider = MagicMock()
        fake_provider.generate_response.return_value = "use frost"
        fake_provider.default_model = "llama3"

        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        with patch("omnix.ai_assistant.get_provider", return_value=fake_provider):
            assistant = AIAssistant(provider="ollama", config=cfg)

        profile = GameProfile(
            id="elden_ring",
            display_name="Elden Ring",
            exe_names=["eldenring.exe"],
            system_prompt="You are an Elden Ring specialist.",
            default_provider="ollama",
            default_model="mistral",
        )
        assistant.set_game_profile(profile)
        assert assistant.current_model == "mistral"
        assert assistant.current_game == {"name": "Elden Ring"}

        # Ask question with dict game_context
        ans = assistant.ask_question("Boss tips?", game_context={"name": "Elden Ring"})
        assert ans == "use frost"
        assert len(assistant.conversation_history) == 3

        # clear_history preserves active profile system prompt
        assistant.clear_history()
        assert len(assistant.conversation_history) == 1
        assert assistant.conversation_history[0]["role"] == "system"
        assert "Elden Ring specialist" in assistant.conversation_history[0]["content"]

        # Provider error must not pollute conversation history (only system message remains)
        fake_provider.generate_response.side_effect = RuntimeError("down")
        err_reply = assistant.ask_question("Still there?")
        assert "error" in err_reply.lower() or "down" in err_reply.lower()
        assert len(assistant.conversation_history) == 1

        # None response converts to ""
        fake_provider.generate_response.side_effect = None
        fake_provider.generate_response.return_value = None
        assert assistant.ask_question("Empty?") == ""
        summary = assistant.get_conversation_summary()
        assert len(summary) == 2


@pytest.mark.unit
class TestGameDetectorProfilesAndWatcherFixes:
    def test_game_detector_weakref_stop_cache_copy_and_validation(self, tmp_path):
        detector = GameDetector()
        assert detector.add_custom_game("Alpha", ["alpha_a.exe", "alpha_b.exe"]) is True
        detector._start_background_scan()
        # Stopping background scan must return promptly (not sleep 5s)
        t0 = datetime.now()
        detector.stop_background_scan()
        assert (datetime.now() - t0).total_seconds() < 1.5

        # Empty game name rejected
        assert detector.add_custom_game("   ", ["x.exe"]) is False

        # Cache returns defensive copy
        detector._cache_result([{"name": "Alpha", "pid": 1}])
        cached = detector._get_cached_result()
        assert cached is not None
        cached.append({"name": "Injected"})
        assert len(detector._get_cached_result()) == 1

        # Reset scan cache and simulate cached process list where first exe exited
        detector._scan_cache.clear()
        detector._last_process_scan = 0.0

        # Multi-exe game detected when second exe is running even if first isn't,
        # and _build_game_info survives NoSuchProcess from both as_dict() and name()
        p_mock = MagicMock()
        p_mock.info = {"pid": 99, "name": "ALPHA_B.EXE"}
        p_mock.pid = 99
        p_mock.as_dict.side_effect = psutil.NoSuchProcess(99)
        p_mock.name.side_effect = psutil.NoSuchProcess(99)

        with patch("psutil.process_iter", return_value=[p_mock]):
            detector._update_process_cache()
            detector._running_processes_cache.add("alpha_a.exe")  # stale first exe
            games = detector._optimized_scan_running_games()
        assert len(games) == 1
        assert games[0]["name"] == "Alpha"
        assert games[0]["pid"] == 99

        # Weakref allows GC without hanging background thread
        det2 = GameDetector()
        det2._start_background_scan()
        del det2
        gc.collect()

    def test_game_profile_store_isolation_precedence_and_rollback(self, tmp_path, monkeypatch):
        store1 = GameProfileStore(config_dir=str(tmp_path / "s1"))
        store2 = GameProfileStore(config_dir=str(tmp_path / "s2"))

        # Built-in isolation
        store1.profiles["elden_ring"].display_name = "Mutated"
        assert store2.profiles["elden_ring"].display_name == "Elden Ring"

        # Custom profile takes precedence over built-in for same executable
        custom = GameProfile(
            id="my_elden",
            display_name="My Elden Ring",
            exe_names=["eldenring.exe"],
            system_prompt="Custom prompt",
        )
        assert store2.create_profile(custom) is True
        matched = store2.get_profile_by_executable("eldenring.exe")
        assert matched is not None and matched.id == "my_elden"

        # matches_executable handles None safely
        assert custom.matches_executable(None) is False  # type: ignore[arg-type]

        # Unknown JSON fields ignored cleanly
        parsed = GameProfile.from_dict(
            {
                "id": "p",
                "display_name": "P",
                "exe_names": [],
                "system_prompt": "hi",
                "unknown_extra_field": 123,
            }
        )
        assert parsed.id == "p"

        # Failed disk save rolls back in-memory mutation
        monkeypatch.setattr(store2, "_save_to_disk", lambda: False)
        extra = GameProfile(id="fail_p", display_name="Fail", exe_names=[], system_prompt="x")
        assert store2.create_profile(extra) is False
        assert "fail_p" not in store2.profiles

    def test_game_watcher_pid_reuse_zombie_and_callbacks(self, tmp_path):
        store = GameProfileStore(config_dir=str(tmp_path))
        watcher = GameWatcher(profile_store=store, check_interval=10)

        # PID reuse: cached PID now belongs to a different process name
        watcher.last_known_pid = 1234
        watcher.active_game_exe = "eldenring.exe"

        reused_proc = MagicMock()
        reused_proc.is_running.return_value = True
        reused_proc.status.return_value = psutil.STATUS_RUNNING
        reused_proc.name.return_value = "notepad.exe"

        none_name_proc = MagicMock()
        none_name_proc.info = {"pid": 2, "name": None}
        real_game_proc = MagicMock()
        real_game_proc.info = {"pid": 3, "name": "eldenring.exe"}

        with (
            patch("platform.system", return_value="Linux"),
            patch("psutil.Process", return_value=reused_proc),
            patch("psutil.process_iter", return_value=[none_name_proc, real_game_proc]),
        ):
            exe = watcher._get_foreground_executable()
        assert exe == "eldenring.exe"
        assert watcher.last_known_pid == 3

        # Callback notification on game active -> game closed
        watcher.active_game_exe = None
        seen = []
        closed = []
        watcher.register_game_changed_callback(lambda name, profile: seen.append((name, profile)))
        watcher.game_closed.connect(lambda: closed.append(True))
        watcher._handle_game_active("eldenring.exe")
        assert watcher.get_active_game() == "Elden Ring"
        assert watcher.get_active_profile() is not None
        watcher._handle_no_game()
        assert watcher.get_active_game() is None
        assert len(seen) == 1
        assert closed == [True]


@pytest.mark.unit
class TestSessionLoggerAndCoachingFixes:
    def test_session_logger_traversal_limit_zero_clear_and_corrupt_event(self, tmp_path):
        slog = SessionLogger(config_dir=str(tmp_path))

        # Traversal/glob characters sanitized and kept inside logs_dir
        slog.log_event("../../evil*", "question", "hi")
        files = list(slog.logs_dir.glob("*.json"))
        assert len(files) == 1
        assert files[0].parent == slog.logs_dir

        # limit <= 0 returns empty list
        slog.log_event("elden_ring", "question", "q1")
        assert slog.get_recent_events("elden_ring", limit=0) == []
        assert slog.get_recent_events("elden_ring", limit=-5) == []

        # clear_session clears last_event_time and immediate log allocates distinct session file
        first_sid = slog.current_sessions["elden_ring"]
        slog.clear_session("elden_ring")
        assert "elden_ring" not in slog.last_event_time
        slog.log_event("elden_ring", "question", "q2")
        second_sid = slog.current_sessions["elden_ring"]
        assert second_sid != first_sid

        # Single malformed event in JSON does not drop valid events
        session_file = slog.logs_dir / f"elden_ring_{second_sid}.json"
        raw = json.loads(session_file.read_text(encoding="utf-8"))
        raw["events"].append({"bad": "event"})
        session_file.write_text(json.dumps(raw), encoding="utf-8")
        loaded = slog._load_session("elden_ring", second_sid)
        assert len(loaded) == 1
        assert loaded[0].content == "q2"

    def test_session_coaching_answers_question_filter_and_async_validation(self, tmp_path):
        slog = SessionLogger(config_dir=str(tmp_path))
        slog.log_event("g1", "question", "How do I beat Margit?")
        slog.log_event("g1", "answer", "Use Margit's Shackle and dodge delayed swings.")
        for i in range(12):
            slog.log_event("g1", "macro", f"heal_{i}")

        router = MagicMock()
        router.chat.return_value = {"content": "Great session!"}
        cfg = Config(require_keys=False, config_dir=str(tmp_path))
        coach = SessionCoach(session_logger=slog, config=cfg)
        coach.router = router

        events = slog.get_current_session_events("g1")
        formatted = coach._format_events_for_recap(events)
        assert "Margit's Shackle" in formatted
        assert "heal_11" in formatted

        # ask_coach must filter questions BEFORE slicing [-10:], so question is still included
        reply = coach.ask_coach("g1", "What should I work on?", game_name="ER")
        assert reply == "Great session!"
        msgs = router.chat.call_args.kwargs.get("messages") or router.chat.call_args.args[0]
        sent_prompt = msgs[1]["content"]
        assert "How do I beat Margit?" in sent_prompt

        # Progress summary
        progress = coach.get_progress_summary("g1", "ER", days=7)
        assert progress == "Great session!"

        # Async methods validate non-string content
        router.chat.return_value = {"content": None}
        recap_err = asyncio.run(coach.generate_recap("g1", events))
        assert "error" in recap_err.lower() or "unavailable" in recap_err.lower()

        router.chat.return_value = {"content": "Async recap OK"}
        assert asyncio.run(coach.generate_recap("g1", events)) == "Async recap OK"
        assert asyncio.run(coach.generate_insights("g1")) == "Async recap OK"
        assert asyncio.run(coach.get_coaching_tips("g1")) == "Async recap OK"
