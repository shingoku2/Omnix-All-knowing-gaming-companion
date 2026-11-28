"""Unit tests covering knowledge packs/store/index/ingestion/integration, macros, AI macro generator, and keybinds."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from omnix.keybind_manager import Keybind, KeybindManager, MacroKeybind
from omnix.knowledge_index import KnowledgeIndex, SimpleTFIDFEmbedding
from omnix.knowledge_ingestion import (
    FileIngestor,
    IngestionError,
    IngestionPipeline,
    NoteIngestor,
    URLIngestor,
)
from omnix.knowledge_integration import KnowledgeIntegration
from omnix.knowledge_pack import KnowledgePack, KnowledgeSource, RetrievedChunk
from omnix.knowledge_store import KnowledgePackStore
from omnix.macro_ai_generator import MacroAIGenerator
from omnix.macro_manager import Macro, MacroManager, MacroStep, MacroStepType
from omnix.macro_runner import MacroExecutionState, MacroRunner
from omnix.macro_store import MacroStore
from omnix.session_logger import SessionLogger


@pytest.mark.unit
class TestKnowledgePackAndStores:
    def test_knowledge_source_validation_and_pack_timestamps(self):
        assert KnowledgeSource(id="s1", type="file", title="t", path="   ").validate() is False
        assert KnowledgeSource(id="s2", type="url", title="t", url="  ").validate() is False
        assert KnowledgeSource(id="s3", type="note", title="t", content="   ").validate() is False
        assert KnowledgeSource(id="s4", type="note", title="t", content="ok").validate() is True

        pack = KnowledgePack(
            id="p1",
            name="Guides",
            description="desc",
            game_profile_id="elden_ring",
            created_at="2026-01-01T00:00:00",  # type: ignore[arg-type]
            updated_at=None,  # type: ignore[arg-type]
            sources=[
                KnowledgeSource(id="n1", type="note", title="Note", content="Tip"),
            ],
        )
        assert pack.created_at.year == 2026
        assert pack.updated_at is not None
        assert len(pack.get_sources_by_type("note")) == 1

        chunk = RetrievedChunk(
            text="hello",
            source_id="n1",
            score=0.9,
            meta={"source_title": "Note"},
        )
        assert chunk.score == 0.9

    def test_knowledge_store_and_macro_store_traversal_and_roundtrip(self, tmp_path):
        kstore = KnowledgePackStore(config_dir=str(tmp_path / "k"))
        bad_pack = KnowledgePack(
            id="../escape", name="Bad", description="", game_profile_id="g", sources=[]
        )
        assert kstore.save_pack(bad_pack) is False
        assert kstore.load_pack("../escape") is None
        assert kstore.delete_pack("../escape") is False

        good_pack = KnowledgePack(
            id="pack1",
            name="Boss Guide",
            description="tips",
            game_profile_id="elden_ring",
            sources=[],
        )
        assert kstore.save_pack(good_pack) is True
        assert kstore.load_pack("pack1") is not None
        assert "pack1" in kstore.get_enabled_packs_for_game("elden_ring")

        mstore = MacroStore(config_dir=str(tmp_path / "m"))
        bad_macro = Macro(id="../evil", name="Evil", description="")
        assert mstore.save_macro(bad_macro) is False
        assert mstore.load_macro("../evil") is None
        assert mstore.delete_macro("../evil") is False

        good_macro = Macro(
            id="m1",
            name="Heal",
            description="Drink flask",
            game_profile_id="elden_ring",
            steps=[MacroStep(type=MacroStepType.KEY_PRESS.value, key="r")],
        )
        assert mstore.save_macro(good_macro) is True
        export_path = tmp_path / "exported_macro.json"
        assert mstore.export_macro("m1", str(export_path)) is True
        imported = mstore.import_macro(str(export_path))
        assert imported is not None
        assert imported.id == "m1"

        # Importing a file whose embedded macro id contains traversal is rejected
        bad_export = tmp_path / "bad_export.json"
        bad_export.write_text(
            json.dumps({"id": "../bad", "name": "Bad", "description": "", "steps": []}),
            encoding="utf-8",
        )
        assert mstore.import_macro(str(bad_export)) is None


@pytest.mark.unit
class TestKnowledgeIndexFixes:
    def test_multi_game_tfidf_indexing_preserves_both_games(self, tmp_path):
        kstore = KnowledgePackStore(config_dir=str(tmp_path))
        p1 = KnowledgePack(
            id="p_elden",
            name="Elden Guide",
            description="",
            game_profile_id="elden_ring",
            sources=[
                KnowledgeSource(
                    id="s1",
                    type="note",
                    title="Margit",
                    content="Margit is weak to bleed and frostbite attacks.",
                )
            ],
        )
        p2 = KnowledgePack(
            id="p_val",
            name="Valorant Guide",
            description="",
            game_profile_id="valorant",
            sources=[
                KnowledgeSource(
                    id="s2",
                    type="note",
                    title="Aim",
                    content="Crosshair placement at head level wins rifle duels.",
                )
            ],
        )
        kstore.save_pack(p1)
        kstore.save_pack(p2)

        idx = KnowledgeIndex(
            config_dir=str(tmp_path),
            embedding_provider=SimpleTFIDFEmbedding(),
            knowledge_store=kstore,
        )
        idx.add_pack(p1)
        idx.add_pack(p2)

        # Both games must still return non-zero relevance scores after indexing the second game
        r_elden = idx.query("elden_ring", "Margit frostbite", top_k=3)
        r_val = idx.query("valorant", "crosshair head level", top_k=3)
        assert r_elden and r_elden[0].score > 0
        assert r_val and r_val[0].score > 0

        # top_k <= 0 returns empty
        assert idx.query("elden_ring", "Margit", top_k=0) == []

        # Removing pack from specific game leaves other game intact
        idx.remove_pack("p_elden", game_profile_id="elden_ring")
        assert idx.query("elden_ring", "Margit", top_k=3) == []
        assert idx.query("valorant", "crosshair", top_k=3)

        # Stats report accurately
        stats = idx.get_stats()
        assert stats["total_chunks"] >= 1
        assert "valorant" in stats["game_profiles"]

    def test_sqlite_recovery_and_empty_rebuild_clear_stale_chunks(self, tmp_path):
        kstore = KnowledgePackStore(config_dir=str(tmp_path))
        pack = KnowledgePack(
            id="p1",
            name="Guide",
            description="",
            game_profile_id="g1",
            sources=[
                KnowledgeSource(
                    id="s1", type="note", title="T", content="Dragon weak to lightning bolts."
                )
            ],
        )
        kstore.save_pack(pack)
        idx = KnowledgeIndex(config_dir=str(tmp_path), knowledge_store=kstore)
        idx.add_pack(pack)

        # Corrupt JSON index so loader must recover from SQLite backup
        idx.index_file.write_text("{corrupt", encoding="utf-8")
        recovered = KnowledgeIndex(config_dir=str(tmp_path), knowledge_store=kstore)
        res = recovered.query("g1", "dragon lightning", top_k=3)
        assert res and res[0].score > 0

        # Empty rebuild clears stale game index
        kstore.delete_pack("p1")
        recovered.rebuild_index_for_game("g1")
        assert recovered.query("g1", "dragon", top_k=3) == []


@pytest.mark.unit
class TestKnowledgeIngestionAndIntegration:
    def test_markdown_images_before_links_and_snake_case_preserved(self, tmp_path, monkeypatch):
        from pathlib import Path

        monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
        md_file = tmp_path / "guide.md"
        md_file.write_text(
            "![alt](https://img.example/a.png) See [wiki](https://wiki.example) and my_var_name.",
            encoding="utf-8",
        )
        text = FileIngestor.ingest_markdown_file(str(md_file))
        assert "img.example" not in text
        assert "![alt]" not in text
        assert "wiki" in text
        assert "my_var_name" in text

    def test_url_ingestor_ssrf_cgnat_and_role_main(self):
        ingestor = URLIngestor()
        # CGNAT 100.64.0.1 is non-global and must be blocked
        with patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("100.64.0.1", 80))]):
            with pytest.raises(IngestionError, match="non-public"):
                ingestor._assert_public_url("https://cgnat.example/page")

        # Valid public IP + HTML parsing with div[role="main"]
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.is_redirect = False
        fake_resp.is_permanent_redirect = False
        fake_resp.url = "https://public.example/guide"
        fake_resp.headers = {"Content-Type": "text/html"}
        fake_resp.content = (
            b'<html><body><div role="main"><p>Main Boss Strategy</p></div></body></html>'
        )
        fake_resp.raise_for_status.return_value = None

        with (
            patch("socket.getaddrinfo", return_value=[(2, 1, 6, "", ("93.184.216.34", 443))]),
            patch("requests.get", return_value=fake_resp),
        ):
            content = ingestor.ingest_url("https://public.example/guide")
        assert "Main Boss Strategy" in content

    def test_note_whitespace_rejected_and_batch_does_not_mutate_input(self):
        with pytest.raises(IngestionError):
            NoteIngestor.ingest_note("   \n\t ")

        pipeline = IngestionPipeline()
        item = {"type": "note", "content": "Useful tip"}
        results = pipeline.ingest_batch([item])
        assert results == ["Useful tip"]
        assert "type" in item  # Input dict not mutated

    def test_knowledge_integration_disabled_short_circuit_and_privacy_truncation(self, tmp_path):
        slog = SessionLogger(config_dir=str(tmp_path))
        kstore = MagicMock()
        kindex = MagicMock()

        disabled = KnowledgeIntegration(
            knowledge_index=kindex,
            knowledge_store=kstore,
            session_logger=slog,
        )
        assert disabled.should_use_knowledge_packs("g1", {"use_knowledge_packs": False}) is False
        kstore.get_enabled_packs_for_game.assert_not_called()

        kstore.get_enabled_packs_for_game.return_value = {"p1": MagicMock()}
        kindex.query.return_value = [
            RetrievedChunk(
                text="Boss strategy",
                source_id="s1",
                score=0.8,
                meta={"source_title": "Boss"},
            )
        ]
        integration = KnowledgeIntegration(
            knowledge_index=kindex,
            knowledge_store=kstore,
            session_logger=slog,
        )
        long_q = "x" * 120
        ctx = integration.get_knowledge_context("g1", long_q, {"use_knowledge_packs": True})
        assert "Boss strategy" in ctx
        events = slog.get_current_session_events("g1")
        assert len(events) == 1
        assert len(events[0].content) <= 55


@pytest.mark.unit
class TestMacroGeneratorManagerRunnerAndKeybinds:
    def test_macro_ai_generator_handles_router_dict_and_refines_preserving_metadata(self):
        router = MagicMock()
        router.chat.return_value = {
            "content": "Here is your macro:\n```json\n"
            '{"name": "Quick Heal", "description": "Use potion", "steps": ['
            '{"type": "key_press", "key": "r", "duration_ms": 50},'
            '{"type": "delay", "duration_ms": 200}'
            "]}\n```"
        }
        gen = MacroAIGenerator(ai_router=router)
        macro, msg = gen.generate_macro("Drink a healing flask", game_name="Elden Ring")
        assert macro is not None
        assert "success" in msg.lower()
        assert macro.name == "Quick Heal"
        assert len(macro.steps) == 2

        # Refine preserves original metadata
        macro.game_profile_id = "elden_ring"
        macro.enabled = False
        macro.max_repeat = 2
        macro.execution_timeout = 12.0
        router.chat.return_value = {
            "content": json.dumps(
                {
                    "name": "Faster Heal",
                    "description": "Quick",
                    "steps": [{"type": "key_press", "key": "r", "duration_ms": 25}],
                }
            )
        }
        refined, msg2 = gen.refine_macro(macro, "Make it faster")
        assert refined is not None
        assert "success" in msg2.lower() or "refined" in msg2.lower()
        assert refined.game_profile_id == "elden_ring"
        assert refined.enabled is False
        assert refined.max_repeat == 2
        assert refined.execution_timeout == 12.0

        # Invalid non-dict JSON or null numerics handled safely
        assert gen._extract_json_from_response("[1, 2, 3]") is None
        ok_valid, _ = gen._validate_macro_data({"name": "X", "steps": "not-a-list"})
        assert ok_valid is False

    def test_macro_manager_migration_duplicate_and_validation(self):
        mgr = MacroManager()
        # Legacy migration: WAIT duration + SEND_MESSAGE action
        migrated = Macro.from_dict(
            {
                "id": "legacy",
                "name": "Legacy",
                "description": "",
                "actions": [
                    {"action_type": "wait", "delay_after": 500, "parameters": {"duration": 250}},
                    {"action_type": "send_message", "parameters": {"message": "hello"}},
                ],
            }
        )
        mgr._migrate_actions_to_steps(migrated)
        assert migrated.steps[0].type == MacroStepType.DELAY.value
        assert migrated.steps[0].duration_ms == 250
        assert migrated.steps[1].type == MacroStepType.DELAY.value
        assert migrated.steps[1].duration_ms == 500
        assert migrated.steps[2].type == MacroStepType.SEND_MESSAGE.value
        assert migrated.steps[2].key == "hello"

        # Duplicate copies max_repeat, execution_timeout, and isolates meta
        m = mgr.create_macro("Combo", "desc")
        m.max_repeat = 3
        m.execution_timeout = 15.0
        m.steps = [MacroStep(type=MacroStepType.KEY_PRESS.value, key="q", meta={"tag": "a"})]
        dup = mgr.duplicate_macro(m.id)
        assert dup is not None
        assert dup.max_repeat == 3
        assert dup.execution_timeout == 15.0
        dup.steps[0].meta["tag"] = "b"
        assert m.steps[0].meta["tag"] == "a"

        # Validation catches missing key on KEY_UP and zero scroll on MOUSE_SCROLL
        bad_m = Macro(
            id="b",
            name="Bad",
            description="",
            steps=[
                MacroStep(type=MacroStepType.KEY_UP.value, key=""),
                MacroStep(type=MacroStepType.MOUSE_SCROLL.value, scroll_amount=0),
            ],
        )
        mgr.macros[bad_m.id] = bad_m
        ok, errors = mgr.validate_macro(bad_m.id)
        assert ok is False
        assert len(errors) >= 2

    def test_macro_runner_paused_reject_single_error_and_key_release_on_failure(self):
        runner = MacroRunner(enabled=True, capabilities=SimpleNamespace(automation_available=True))
        runner.keyboard_controller = MagicMock()
        runner.mouse_controller = MagicMock()
        runner._parse_key_combo = lambda combo: combo.split("+")

        # Cannot start new macro while paused
        runner.state = MacroExecutionState.PAUSED
        m = Macro(
            id="m1",
            name="M",
            description="",
            steps=[MacroStep(type=MacroStepType.KEY_PRESS.value, key="a")],
        )
        assert runner.execute_macro(m) is False
        runner.state = MacroExecutionState.IDLE

        # Unknown step type fires on_error exactly ONCE (tiny macros run inline synchronously)
        errors = []
        runner.on_error = lambda msg: errors.append(msg)
        bad_step_macro = Macro(
            id="m2",
            name="Bad",
            description="",
            steps=[MacroStep(type="totally_unknown_step")],
        )
        assert runner.execute_macro(bad_step_macro) is True
        if runner.execution_thread is not None:
            runner.execution_thread.join(timeout=3)
        assert runner.state == MacroExecutionState.ERROR
        assert len(errors) == 1

        # Mid-combo failure releases already-pressed keys in finally
        runner.state = MacroExecutionState.IDLE

        def flaky_press(k):
            if k == "b":
                raise RuntimeError("key b failed")

        runner.keyboard_controller.press.side_effect = flaky_press
        with pytest.raises(RuntimeError, match="key b failed"):
            runner._press_key("a+b")
        runner.keyboard_controller.release.assert_any_call("a")

    def test_keybind_manager_cross_game_sharing_win_cmd_and_unregister(self):
        mgr = KeybindManager(capabilities=SimpleNamespace(global_hotkeys=False))
        mk1 = MacroKeybind(
            macro_id="m_elden", keys="ctrl+1", description="Heal", game_profile_id="elden_ring"
        )
        mk2 = MacroKeybind(
            macro_id="m_val", keys="ctrl+1", description="Buy", game_profile_id="valorant"
        )
        assert mgr.register_macro_keybind(mk1, lambda: None) is True
        assert mgr.register_macro_keybind(mk2, lambda: None) is True

        # get_keybinds_for_game returns global + matching profile only
        elden_binds = mgr.get_keybinds_for_game("elden_ring")
        assert any(k.action == "macro_m_elden" for k in elden_binds)
        assert not any(k.action == "macro_m_val" for k in elden_binds)

        # unregister_keybind removes from macro_keybinds too
        assert mgr.unregister_keybind("macro_m_elden") is True
        assert "m_elden" not in mgr.macro_keybinds

        # win/cmd/super normalize identically
        assert mgr._normalize_keys("win+g") == mgr._normalize_keys("cmd+g")
        assert mgr._normalize_keys("super+g") == mgr._normalize_keys("windows+g")
        valid, _ = mgr.validate_keys("cmd+shift+k")
        assert valid is True

    def test_registered_hotkeys_use_listener_canonicalization(self, monkeypatch):
        import omnix.keybind_manager as km_mod

        if not km_mod.PYNPUT_AVAILABLE:
            pytest.skip("pynput unavailable")
        Key, KeyCode = km_mod.Key, km_mod.KeyCode
        f1_code = KeyCode.from_vk(112)

        def win_like_canonical(key):
            # Mirrors pynput's Windows canonical(): ctrl_l -> generic ctrl and
            # non-modifier special keys -> KeyCode.
            if key in (Key.ctrl_l, Key.ctrl_r):
                return Key.ctrl
            if key == Key.f1:
                return f1_code
            return key

        mgr = KeybindManager(capabilities=SimpleNamespace(global_hotkeys=True))
        fired = []
        monkeypatch.setattr(mgr, "_trigger_action", lambda action: fired.append(action))
        kb = Keybind(action="open", keys="ctrl+f1", description="Open", system_wide=True)
        assert mgr.register_keybind(kb, lambda: None) is True
        assert mgr._hotkey_specs["open"] == "ctrl+f1"

        # Listener becomes available after registration (as in start_listening)
        mgr.listener = SimpleNamespace(canonical=win_like_canonical)
        mgr._rebuild_hotkeys()

        mgr._on_press(Key.ctrl_l)
        mgr._on_press(Key.f1)
        assert fired == ["open"]
        mgr._on_release(Key.f1)
        mgr._on_release(Key.ctrl_l)

        # Registration while a listener exists canonicalizes immediately
        kb2 = Keybind(action="other", keys="ctrl+f1", description="Other", system_wide=True)
        assert mgr.register_keybind(kb2, lambda: None, override=True) is True
        fired.clear()
        mgr._on_press(Key.ctrl_r)
        mgr._on_press(Key.f1)
        assert sorted(fired) == ["open", "other"]

        assert mgr.unregister_keybind("other") is True
        assert "other" not in mgr._hotkey_specs
        assert "other" not in mgr.active_hotkeys

    def test_reregistering_macro_keybind_preserves_macro_metadata(self):
        mgr = KeybindManager(capabilities=SimpleNamespace(global_hotkeys=False))
        original = MacroKeybind(
            macro_id="m_combo",
            keys="ctrl+1",
            description="Combo",
            game_profile_id="elden_ring",
        )
        assert mgr.register_macro_keybind(original, lambda: None) is True

        updated = MacroKeybind(
            macro_id="m_combo",
            keys="ctrl+2",
            description="Combo Updated",
            game_profile_id="elden_ring",
        )
        assert mgr.register_macro_keybind(updated, lambda: None) is True

        # Metadata must survive replacing the existing action
        assert "m_combo" in mgr.macro_keybinds
        assert mgr.macro_keybinds["m_combo"].keys == "ctrl+2"
        assert mgr.macro_keybinds["m_combo"].game_profile_id == "elden_ring"
        assert any(k.action == "macro_m_combo" for k in mgr.get_keybinds_for_game("elden_ring"))
        assert not any(k.action == "macro_m_combo" for k in mgr.get_keybinds_for_game("valorant"))

    def test_shared_macro_hotkey_dispatches_only_for_active_game(self):
        mgr = KeybindManager(capabilities=SimpleNamespace(global_hotkeys=False))
        fired = []
        mk_elden = MacroKeybind(
            macro_id="m_elden",
            keys="ctrl+1",
            description="Heal",
            system_wide=True,
            game_profile_id="elden_ring",
        )
        mk_val = MacroKeybind(
            macro_id="m_val",
            keys="ctrl+1",
            description="Buy",
            system_wide=True,
            game_profile_id="valorant",
        )
        mk_global = MacroKeybind(
            macro_id="m_global",
            keys="ctrl+2",
            description="Global",
            system_wide=True,
            game_profile_id=None,
        )
        assert mgr.register_macro_keybind(mk_elden, lambda: fired.append("elden")) is True
        assert mgr.register_macro_keybind(mk_val, lambda: fired.append("val")) is True
        assert mgr.register_macro_keybind(mk_global, lambda: fired.append("global")) is True

        # With no active game, game-scoped macros do not dispatch; global does
        mgr._dispatch_action("macro_m_elden")
        mgr._dispatch_action("macro_m_val")
        mgr._dispatch_action("macro_m_global")
        assert fired == ["global"]

        # With elden_ring active, only elden_ring dispatches
        fired.clear()
        mgr.set_active_game("elden_ring")
        mgr._dispatch_action("macro_m_elden")
        mgr._dispatch_action("macro_m_val")
        assert fired == ["elden"]

        # With valorant active, only valorant dispatches
        fired.clear()
        mgr.set_active_game("valorant")
        mgr._dispatch_action("macro_m_elden")
        mgr._dispatch_action("macro_m_val")
        assert fired == ["val"]
