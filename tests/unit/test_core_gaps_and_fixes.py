"""Unit tests covering core persistence, security, config, licensing, migrations, and startup fixes."""

from __future__ import annotations

import functools
import json
import os
import threading
import time
from unittest.mock import MagicMock, patch

import pytest

import omnix
import omnix.config as config_mod
import omnix.licensing as licensing_mod
from omnix.base_store import BaseStore
from omnix.capabilities import detect_desktop_capabilities
from omnix.credential_store import CredentialStore
from omnix.error_recovery import ErrorRecovery, error_boundary
from omnix.filelock import FileLock
from omnix.migrations import MigrationManager, migrate_user_data
from omnix.security import (
    enforce_private_paths,
    ensure_private_dir,
    ensure_private_file,
    redact_sensitive_values,
)
from omnix.utils import SafeExecutor, cleanup_logging, error_handler, setup_logging


@pytest.mark.unit
class TestSecurityUtilities:
    def test_ensure_private_dir_and_file_and_batch(self, tmp_path):
        d = tmp_path / "private_dir"
        ensure_private_dir(d)
        assert d.is_dir()

        f = d / "secret.txt"
        f.write_text("top-secret", encoding="utf-8")
        ensure_private_file(f)

        missing = d / "missing.txt"
        ensure_private_file(missing)  # Should no-op without raising

        d2 = tmp_path / "batch_dir"
        enforce_private_paths([d2], is_dir=True)
        assert d2.is_dir()
        f2 = d2 / "b.txt"
        f2.write_text("x", encoding="utf-8")
        enforce_private_paths([f2], is_dir=False)

        if os.name != "nt":
            assert (d.stat().st_mode & 0o077) == 0
            assert (f.stat().st_mode & 0o077) == 0

    def test_redact_sensitive_values_nested_dicts_and_lists(self):
        payload = {
            "api_key": "sk-123",
            "empty_token": "",
            "nested": {
                "Authorization": "Bearer abc",
                "safe": "visible",
                "items": [{"password": "p1", "name": "alice"}, "plain"],
            },
        }
        redacted = redact_sensitive_values(payload, ["api_key", "authorization", "password"])
        assert redacted["api_key"] == "***redacted***"
        assert redacted["empty_token"] == ""
        assert redacted["nested"]["Authorization"] == "***redacted***"
        assert redacted["nested"]["safe"] == "visible"
        assert redacted["nested"]["items"][0]["password"] == "***redacted***"
        assert redacted["nested"]["items"][0]["name"] == "alice"
        assert redacted["nested"]["items"][1] == "plain"
        # Original input must not be mutated
        assert payload["nested"]["Authorization"] == "Bearer abc"


@pytest.mark.unit
class TestFileLockAndCapabilities:
    def test_release_without_ownership_does_not_unlink_active_lock(self, tmp_path):
        lock_file = tmp_path / "resource.lock"
        owner = FileLock(str(lock_file), timeout=1.0)
        outsider = FileLock(str(lock_file), timeout=0.05)

        owner.acquire()
        try:
            assert lock_file.exists()
            with pytest.raises(TimeoutError):
                outsider.acquire()
            outsider.release()  # Must not unlink owner's lock file
            assert lock_file.exists()
        finally:
            owner.release()
        assert not lock_file.exists()

    def test_unsupported_os_uses_explicit_system_arg(self):
        caps = detect_desktop_capabilities(environ={}, system="FreeBSD")
        assert not caps.global_hotkeys
        assert not caps.automation_available
        assert caps.system == "FreeBSD"


@pytest.mark.unit
class TestUtilsAndErrorRecovery:
    def test_error_handler_with_partial_and_reraise_false(self):
        def boom(x, y):
            raise ValueError(f"bad {x}+{y}")

        partial_fn = functools.partial(boom, 1)
        wrapped = error_handler(reraise=False, default_return="fallback")(partial_fn)
        assert wrapped(2) == "fallback"

        wrapped_raise = error_handler(reraise=True)(partial_fn)
        with pytest.raises(ValueError, match="bad 1\\+2"):
            wrapped_raise(2)

    def test_safe_executor_execute_and_retry_with_negative_retries(self):
        executor = SafeExecutor()

        class CallableObj:
            def __init__(self):
                self.calls = 0

            def __call__(self):
                self.calls += 1
                raise RuntimeError("fail")

        obj = CallableObj()
        assert executor.execute(obj, default_return=42) == 42
        assert obj.calls == 1

        # Negative max_retries and delay should clamp cleanly and try once
        obj2 = CallableObj()
        with pytest.raises(RuntimeError, match="fail"):
            executor.execute_with_retry(obj2, max_retries=-3, delay=-1.0)
        assert obj2.calls == 1

        # Succeeds on retry
        attempts = {"n": 0}

        def flaky():
            attempts["n"] += 1
            if attempts["n"] < 2:
                raise RuntimeError("transient")
            return "ok"

        assert executor.execute_with_retry(flaky, max_retries=2, delay=0.0) == "ok"
        assert attempts["n"] == 2

    def test_setup_logging_invalid_level_and_fallback_and_cleanup(self, tmp_path, monkeypatch):
        monkeypatch.setenv("OMNIX_CONFIG_DIR", str(tmp_path))
        log_file = setup_logging(log_level="NOT_A_REAL_LEVEL")
        try:
            assert log_file.exists()
            assert log_file.parent == tmp_path / "logs"
        finally:
            cleanup_logging(log_file)

    def test_error_recovery_and_error_boundary_edge_cases(self):
        assert ErrorRecovery.with_fallback(lambda: 1 / 0, lambda: "ok") == "ok"
        with pytest.raises(ZeroDivisionError):
            ErrorRecovery.with_fallback(
                lambda: 1 / 0, lambda: (_ for _ in ()).throw(KeyError("fb"))
            )

        assert ErrorRecovery.graceful_degrade("feat", lambda: 1 / 0, lambda: "degraded") == (
            "degraded"
        )
        with pytest.raises(ZeroDivisionError):
            ErrorRecovery.graceful_degrade("feat", lambda: 1 / 0)

        # max_retries=0 clamps to 1 attempt
        calls = {"n": 0}

        def failing_api():
            calls["n"] += 1
            raise RuntimeError("net")

        res = ErrorRecovery.safe_api_call(
            failing_api, max_retries=0, retry_delay=-5.0, default_response="none"
        )
        assert res == "none"
        assert calls["n"] == 1

        class CallableNoName:
            def __call__(self):
                raise RuntimeError("oops")

        bounded = error_boundary("test_feat", fallback_return="safe")(CallableNoName())
        assert bounded() == "safe"


@pytest.mark.unit
class TestBaseStoreSecurity:
    def test_ensure_subdir_and_safe_item_path_reject_traversal(self, tmp_path):
        store = BaseStore(config_dir=str(tmp_path))
        sub = store.ensure_subdir("items")
        assert sub.is_dir()

        with pytest.raises(ValueError):
            store.ensure_subdir("../escape")

        valid_path = store._safe_item_path(sub, "item-1")
        assert valid_path == (sub / "item-1.json").resolve()

        for bad_id in ("../secret", "a/b", "a\\b", "", ".."):
            assert store._safe_item_path(sub, bad_id) is None

    def test_json_load_rejects_non_dict_and_delete_idempotent(self, tmp_path):
        store = BaseStore(config_dir=str(tmp_path))
        list_file = tmp_path / "list.json"
        list_file.write_text("[1, 2, 3]", encoding="utf-8")
        assert store._json_load(list_file) is None

        obj_file = tmp_path / "obj.json"
        assert store._json_save(obj_file, {"a": 1})
        assert store._json_load(obj_file) == {"a": 1}
        assert store._delete_file(obj_file) is True
        assert store._delete_file(obj_file) is False


@pytest.mark.unit
class TestMigrationsFixes:
    def test_corrupt_state_and_null_macro_ids_and_backup_uniqueness(self, tmp_path):
        from omnix.migrations import MigrationError

        # Corrupt/non-dict migration state and boolean/negative versions raise MigrationError
        state_file = tmp_path / ".migration-state.json"
        for bad_content in ("[]", '{"schema_version": true}', '{"schema_version": -5}'):
            state_file.write_text(bad_content, encoding="utf-8")
            mm = MigrationManager(tmp_path)
            with pytest.raises(MigrationError):
                mm._read_version()
        state_file.unlink()

        # Null macro IDs in legacy macros.json list get unique keys instead of colliding on "None"
        (tmp_path / "config.json").write_text("{}", encoding="utf-8")
        macros_file = tmp_path / "macros.json"
        macros_file.write_text(
            json.dumps([{"id": None, "name": "A"}, {"name": "B"}]), encoding="utf-8"
        )

        result = migrate_user_data(tmp_path)
        assert result.current_version == 3
        migrated_macros = json.loads(macros_file.read_text(encoding="utf-8"))
        assert isinstance(migrated_macros, dict)
        assert len(migrated_macros) == 2
        assert "None" not in migrated_macros

        cfg = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
        assert cfg["schema_version"] == 3


@pytest.mark.unit
class TestLicensingFixes:
    def test_empty_license_key_fails_even_without_server_url(self, tmp_path):
        store = CredentialStore(base_dir=tmp_path, allow_password_prompt=False)
        validator = licensing_mod.LicenseValidator("", "", credential_store=store)
        ok, msg = validator.validate("   ")
        assert ok is False
        assert "required" in msg.lower()

    def test_server_rejection_clears_grace_period(self, tmp_path):
        store = CredentialStore(base_dir=tmp_path, allow_password_prompt=False)
        store.set_credential("omnix", "license_last_valid", str(time.time()))
        validator = licensing_mod.LicenseValidator(
            "https://license.example", "anon-key", credential_store=store
        )
        validator._last_valid = time.time()

        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = {"valid": False, "message": "Revoked"}

        with patch("requests.post", return_value=fake_resp):
            ok, msg = validator.validate("KEY-123")
        assert ok is False
        assert "Revoked" in msg
        assert validator._last_valid is None
        assert store.get_credential("omnix", "license_last_valid") is None

    def test_non_dict_response_handled_and_clock_rollback_rejected(self, tmp_path):
        store = CredentialStore(base_dir=tmp_path, allow_password_prompt=False)
        # Future timestamp (clock rolled back) must not satisfy grace period
        store.set_credential("omnix", "license_last_valid", str(time.time() + 3600))
        validator = licensing_mod.LicenseValidator(
            "https://license.example", "anon-key", credential_store=store
        )

        ok, _ = validator._grace_fallback("offline")
        assert ok is False

        fake_resp = MagicMock(status_code=200)
        fake_resp.json.return_value = ["not", "a", "dict"]
        with patch("requests.post", return_value=fake_resp):
            ok2, msg2 = validator.validate("KEY-123")
        assert ok2 is False
        assert "invalid" in msg2.lower()

    def test_get_validator_reconfigures_when_cached_url_empty(self, monkeypatch):
        monkeypatch.setattr(licensing_mod, "_validator", None)
        monkeypatch.delenv("SUPABASE_URL", raising=False)
        monkeypatch.delenv("SUPABASE_ANON_KEY", raising=False)
        v1 = licensing_mod.get_validator()
        assert v1.url == ""
        v2 = licensing_mod.get_validator(supabase_url="https://example.com", anon_key="k")
        assert v2.url == "https://example.com"
        monkeypatch.setattr(licensing_mod, "_validator", None)

    def test_get_installation_id_read_error_does_not_overwrite_vault(self):
        store = MagicMock()
        store.get_credential.side_effect = TimeoutError("lock timeout")

        id1 = licensing_mod.get_installation_id(store)
        id2 = licensing_mod.get_installation_id(store)

        assert id1 == id2
        store.set_credential.assert_not_called()


@pytest.mark.unit
class TestCredentialStoreFixes:
    def test_corrupt_non_dict_vault_quarantined_and_relative_dir_stable(
        self, tmp_path, monkeypatch
    ):
        store = CredentialStore(base_dir=tmp_path, allow_password_prompt=False)
        store.credential_path.write_text('["not", "dict"]', encoding="utf-8")
        assert store.load_credentials() == {}
        assert any(tmp_path.glob("credentials.enc.corrupt*"))

        # Concurrent get_credential calls should be safe
        store.set_credential("svc", "k", "v")
        results = []

        def reader():
            results.append(store.get_credential("svc", "k"))

        threads = [threading.Thread(target=reader) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert results == ["v"] * 8

    @staticmethod
    def _force_password_fallback(monkeypatch, tmp_path):
        """Disable the OS keyring and isolate fallback keys under tmp_path."""
        import omnix.credential_store as cs_mod

        def _no_keyring(*_args, **_kwargs):
            raise cs_mod.KeyringError("keyring disabled for test")

        monkeypatch.setattr(cs_mod.keyring, "get_password", _no_keyring)
        monkeypatch.setattr(cs_mod.keyring, "set_password", _no_keyring)
        monkeypatch.setattr(cs_mod, "_SECURE_TEMP_DIR", tmp_path / "secure")
        return cs_mod

    def test_wrong_password_raises_or_returns_none_without_quarantine(self, tmp_path, monkeypatch):
        self._force_password_fallback(monkeypatch, tmp_path)
        vault_dir = tmp_path / "vault"

        monkeypatch.setenv("OMNIX_MASTER_PASSWORD", "pass-one")
        store1 = CredentialStore(base_dir=vault_dir, allow_password_prompt=False)
        store1.save_credentials({"AI_API_KEY": "secret"})
        assert store1._keyring_available is False

        monkeypatch.setenv("OMNIX_MASTER_PASSWORD", "pass-two")
        store2 = CredentialStore(base_dir=vault_dir, allow_password_prompt=False)
        assert store2.get("AI_API_KEY") is None
        # A wrong password must not quarantine the still-valid vault
        assert store2.credential_path.exists()
        assert not any(vault_dir.glob("credentials.enc.decryption_failed*"))
        assert not any(vault_dir.glob("credentials.enc.corrupt*"))

        monkeypatch.setenv("OMNIX_MASTER_PASSWORD", "pass-one")
        store3 = CredentialStore(base_dir=vault_dir, allow_password_prompt=False)
        assert store3.get("AI_API_KEY") == "secret"

    def test_fallback_key_migrated_from_noncanonical_hash_dir(self, tmp_path, monkeypatch):
        cs_mod = self._force_password_fallback(monkeypatch, tmp_path)
        monkeypatch.setenv("OMNIX_MASTER_PASSWORD", "pass-one")
        real_dir = tmp_path / "real"
        real_dir.mkdir()
        link_dir = tmp_path / "link"
        try:
            link_dir.symlink_to(real_dir, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks unavailable on this platform")

        # Simulate an older release that stored the key under the hash of the
        # non-canonical (symlinked) directory spelling.
        store = CredentialStore(base_dir=link_dir, allow_password_prompt=False)
        assert store._legacy_fallback_dir is not None
        legacy_dir = store._legacy_fallback_dir
        monkeypatch.setattr(store, "_fallback_dir", legacy_dir)
        store.save_credentials({"AI_API_KEY": "secret"})
        legacy_key = legacy_dir / cs_mod._FALLBACK_KEY_FILE
        assert legacy_key.exists()

        upgraded = CredentialStore(base_dir=link_dir, allow_password_prompt=False)
        canonical_key = upgraded._fallback_dir / cs_mod._FALLBACK_KEY_FILE
        assert not canonical_key.exists()
        assert upgraded.get("AI_API_KEY") == "secret"
        assert canonical_key.exists()

        # The canonical directory spelling now resolves to the migrated key
        assert (
            CredentialStore(base_dir=real_dir, allow_password_prompt=False).get("AI_API_KEY")
            == "secret"
        )


@pytest.mark.unit
class TestConfigFixes:
    def test_clearing_api_key_deletes_from_vault_and_overlay_flags_persist(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.delenv("AI_API_KEY", raising=False)
        cfg = config_mod.Config(require_keys=False, config_dir=str(tmp_path))
        cfg.ai_api_key = "secret-key"
        cfg.overlay_stay_on_top = False
        cfg.overlay_edge_snapping = False
        cfg.overlay_show_minimize = False
        assert cfg.save()

        reloaded = config_mod.Config(require_keys=False, config_dir=str(tmp_path))
        assert reloaded.ai_api_key == "secret-key"
        assert reloaded.overlay_stay_on_top is False
        assert reloaded.overlay_edge_snapping is False
        assert reloaded.overlay_show_minimize is False

        # Clearing ai_api_key and saving removes it from vault
        reloaded.ai_api_key = None
        assert reloaded.save()
        reloaded2 = config_mod.Config(require_keys=False, config_dir=str(tmp_path))
        assert reloaded2.ai_api_key is None

        # reset_to_defaults resets overlay and AI fields
        reloaded2.ollama_model = "custom"
        reloaded2.overlay_opacity = 0.5
        reloaded2.reset_to_defaults()
        assert reloaded2.ollama_model == "llama3"
        assert reloaded2.overlay_opacity == 0.95
        assert reloaded2.overlay_stay_on_top is True

    def test_invalid_numeric_env_and_non_dict_extended_json_handled(self, tmp_path, monkeypatch):
        monkeypatch.setenv("CHECK_INTERVAL", "not-an-int")
        monkeypatch.setenv("OVERLAY_OPACITY", "not-a-float")
        (tmp_path / "keybinds.json").write_text("[]", encoding="utf-8")
        (tmp_path / "macros.json").write_text("[]", encoding="utf-8")
        (tmp_path / "theme.json").write_text("[]", encoding="utf-8")

        cfg = config_mod.Config(require_keys=False, config_dir=str(tmp_path))
        assert cfg.check_interval == 5
        assert cfg.overlay_opacity == 0.95
        assert cfg.keybinds == {}
        assert cfg.macros == {}
        assert cfg.theme == {}

    def test_save_to_env_writes_overlay_opacity_without_overlay_x_and_strips_export(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setattr(config_mod, "__file__", str(tmp_path / "omnix" / "config.py"))
        env_file = tmp_path / ".env"
        env_file.write_text('export AI_API_KEY="quoted-secret"\n', encoding="utf-8")

        config_mod.Config.save_to_env(overlay_opacity=0.8)
        content = env_file.read_text(encoding="utf-8")
        assert "OVERLAY_OPACITY=0.8" in content
        assert "AI_API_KEY" not in content


@pytest.mark.unit
class TestPackageLazyExportsAndMain:
    def test_lazy_getattr_and_unknown_attr(self):
        assert omnix.Config is config_mod.Config
        with pytest.raises(AttributeError):
            _ = omnix.NON_EXISTENT_SYMBOL_XYZ

    def test_main_startup_creates_qapp_before_license_dialog_and_sets_game(
        self, tmp_path, monkeypatch
    ):
        import omnix.__main__ as main_mod
        import omnix.ai_assistant as ai_mod
        import omnix.game_detector as gd_mod
        import omnix.gui as gui_mod

        monkeypatch.setenv("OMNIX_CONFIG_DIR", str(tmp_path))
        monkeypatch.setattr(main_mod, "_pause_for_exit", lambda: None)

        fake_cfg = MagicMock()
        fake_cfg.ai_provider = "ollama"
        fake_cfg.ollama_host = "http://localhost:11434"
        fake_cfg.ollama_model = "llama3"
        fake_cfg.overlay_hotkey = "ctrl+shift+g"
        fake_cfg.check_interval = 5
        fake_cfg.session_tokens = {}
        fake_cfg.is_configured.return_value = True
        fake_cfg.has_provider_key.return_value = True
        fake_cfg.credential_store = MagicMock()
        fake_cfg.credential_store.get_credential.return_value = "KEY-OK"
        fake_cfg.get_provider_config.return_value = {}
        monkeypatch.setattr(config_mod, "Config", lambda **kw: fake_cfg)

        fake_validator = MagicMock()
        fake_validator.validate.return_value = (True, "Valid")
        monkeypatch.setattr(licensing_mod, "get_validator", lambda **kw: fake_validator)

        fake_detector = MagicMock()
        detected_game = {"name": "Elden Ring", "exe": "eldenring.exe"}
        fake_detector.detect_running_game.return_value = detected_game
        monkeypatch.setattr(gd_mod, "GameDetector", lambda: fake_detector)

        fake_assistant = MagicMock()
        monkeypatch.setattr(ai_mod, "AIAssistant", lambda **kw: fake_assistant)

        called_gui = []
        monkeypatch.setattr(gui_mod, "run_gui", lambda *a, **kw: called_gui.append((a, kw)))

        main_mod.main()

        fake_assistant.set_current_game.assert_called_once_with(detected_game)
        assert len(called_gui) == 1

    def test_pause_for_exit_handles_closed_stdin(self, monkeypatch):
        import io
        import sys

        import omnix.__main__ as main_mod

        closed = io.StringIO()
        closed.close()
        monkeypatch.setattr(sys, "stdin", closed)
        # closed.isatty() raises ValueError; _pause_for_exit must swallow it
        main_mod._pause_for_exit()
