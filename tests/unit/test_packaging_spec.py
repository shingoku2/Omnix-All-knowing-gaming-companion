"""Guards for the Omnix executable rebrand (EDW-39).

The executable/product name is Omnix, but the user data directory and keyring
service name must stay ``gaming_ai_assistant`` so existing installs keep their
settings, profiles, and stored credentials.
"""

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SPECS = ["Omnix.spec", "Omnix_DEBUG.spec"]


def _read(relative: str) -> str:
    return (REPO_ROOT / relative).read_text(encoding="utf-8")


@pytest.mark.parametrize("spec", SPECS)
def test_spec_is_valid_python_without_old_name(spec):
    text = _read(spec)
    ast.parse(text)
    assert "GamingAIAssistant" not in text
    assert "Gaming AI Assistant" not in text
    assert "icon=APP_ICON" in text
    assert "version=VERSION_INFO" in text


def test_release_spec_names_executable_omnix():
    text = _read("Omnix.spec")
    assert text.count("name='Omnix'") == 2  # EXE and COLLECT
    assert "name='Omnix.app'" in text
    assert "bundle_identifier='com.shingoku2.omnix'" in text


def test_debug_spec_keeps_console():
    text = _read("Omnix_DEBUG.spec")
    assert text.count("name='Omnix_DEBUG'") == 2
    assert "console=True" in text


def test_old_spec_files_removed():
    assert not (REPO_ROOT / "GamingAIAssistant.spec").exists()
    assert not (REPO_ROOT / "GamingAIAssistant_DEBUG.spec").exists()


@pytest.mark.parametrize("icon", ["omnix.ico", "omnix.icns", "omnix.png"])
def test_app_icons_committed(icon):
    path = REPO_ROOT / "assets" / "icons" / icon
    assert path.is_file() and path.stat().st_size > 0


@pytest.mark.parametrize("spec", SPECS)
def test_spec_trims_bundle(spec):
    """EDW-41: no UPX, unused heavy packages excluded, Qt trimming applied."""
    text = _read(spec)
    assert "upx=True" not in text
    assert text.count("upx=False") == 2  # EXE and COLLECT
    for module in ("'lxml'", "'pypdfium2'", "'pypdfium2_raw'"):
        assert module in text
    # pdfplumber stays (Edward's decision); never exclude it or its stack.
    for module in ("'pdfplumber'", "'pdfminer'", "'PIL'"):
        assert module not in text
    assert "trim_analysis(a, _get_imports)" in text


def _load_trim_module():
    import importlib.util

    path = REPO_ROOT / "scripts" / "pyinstaller_trim.py"
    spec = importlib.util.spec_from_file_location("pyinstaller_trim", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


trim = _load_trim_module()


@pytest.mark.parametrize(
    "dest",
    [
        "PyQt6/Qt6/plugins/platformthemes/libqgtk3.so",
        "PyQt6/Qt6/plugins/platforms/libqvnc.so",
        "PyQt6/Qt6/plugins/platforms/libqeglfs.so",
        "PyQt6/Qt6/plugins/egldeviceintegrations/libqeglfs-x11-integration.so",
        "PyQt6/Qt6/plugins/generic/libqtuiotouchplugin.so",
        "PyQt6\\Qt6\\plugins\\generic\\qtuiotouchplugin.dll",
        "PyQt6\\Qt6\\plugins\\imageformats\\qtiff.dll",
        "PyQt6/Qt6/plugins/imageformats/libqwebp.dylib",
    ],
)
def test_unused_qt_plugins_are_excluded(dest):
    assert trim.is_excluded_qt_plugin(dest)


@pytest.mark.parametrize(
    "dest",
    [
        "PyQt6/Qt6/plugins/platforms/libqxcb.so",
        "PyQt6/Qt6/plugins/platforms/libqwayland.so",
        "PyQt6/Qt6/plugins/platforms/libqoffscreen.so",
        "PyQt6\\Qt6\\plugins\\platforms\\qwindows.dll",
        "PyQt6/Qt6/plugins/platforms/libqcocoa.dylib",
        "PyQt6/Qt6/plugins/platformthemes/libqxdgdesktopportal.so",
        "PyQt6/Qt6/plugins/wayland-decoration-client/libadwaita.so",
        "PyQt6/Qt6/plugins/wayland-shell-integration/libxdg-shell.so",
        "PyQt6/Qt6/plugins/xcbglintegrations/libqxcb-glx-integration.so",
        "PyQt6/Qt6/plugins/platforminputcontexts/libibusplatforminputcontextplugin.so",
        "PyQt6/Qt6/plugins/iconengines/libqsvgicon.so",
        "PyQt6/Qt6/plugins/imageformats/libqsvg.so",
        "PyQt6/Qt6/plugins/imageformats/libqico.so",
        "PyQt6/Qt6/plugins/imageformats/libqjpeg.so",
        "libgtk-3.so.0",  # not a plugin; only pruned if orphaned
    ],
)
def test_needed_qt_plugins_are_kept(dest):
    assert not trim.is_excluded_qt_plugin(dest)


class _FakeAnalysis:
    def __init__(self, binaries, datas):
        self.binaries = binaries
        self.datas = datas


def test_trim_analysis_prunes_only_orphaned_libraries():
    gtk3 = "PyQt6/Qt6/plugins/platformthemes/libqgtk3.so"
    xcb = "PyQt6/Qt6/plugins/platforms/libqxcb.so"
    needed = {
        "/src/gtk3": ["libgtk-3.so.0", "libglib-2.0.so.0", "libQt6Gui.so.6"],
        "/src/gtk": ["libpango-1.0.so.0", "libglib-2.0.so.0"],
        "/src/pango": ["libglib-2.0.so.0"],
        "/src/xcb": ["libQt6Gui.so.6"],
        "/src/gui": ["libglib-2.0.so.0"],
        "/src/glib": [],
    }
    binaries = [
        (gtk3, "/src/gtk3", "BINARY"),
        (xcb, "/src/xcb", "BINARY"),
        ("libgtk-3.so.0", "/src/gtk", "BINARY"),
        ("libpango-1.0.so.0", "/src/pango", "BINARY"),
        ("libglib-2.0.so.0", "/src/glib", "BINARY"),
        ("PyQt6/Qt6/lib/libQt6Gui.so.6", "/src/gui", "BINARY"),
        ("libQt6Gui.so.6", "PyQt6/Qt6/lib/libQt6Gui.so.6", "SYMLINK"),
        ("libgtk-3.so.0.link", "libgtk-3.so.0", "SYMLINK"),
    ]
    datas = [
        ("PyQt6/Qt6/translations/qt_de.qm", "/src/qt_de.qm", "DATA"),
        ("omnix/ui/omnix.qss", "/src/omnix.qss", "DATA"),
    ]
    analysis = _FakeAnalysis(binaries, datas)

    dropped = trim.trim_analysis(analysis, lambda src: [(name, None) for name in needed[src]])

    kept = {dest for dest, _, _ in analysis.binaries}
    assert kept == {
        xcb,
        "libglib-2.0.so.0",  # still needed by QtGui
        "PyQt6/Qt6/lib/libQt6Gui.so.6",
        "libQt6Gui.so.6",
    }
    assert {"libgtk-3.so.0", "libpango-1.0.so.0", gtk3} <= dropped
    assert [d for d, _, _ in analysis.datas] == ["omnix/ui/omnix.qss"]


def test_trim_analysis_without_get_imports_keeps_libraries():
    """Windows/macOS builds only drop plugins and translations."""
    analysis = _FakeAnalysis(
        [
            ("PyQt6\\Qt6\\plugins\\generic\\qtuiotouchplugin.dll", "a", "BINARY"),
            ("PyQt6\\Qt6\\bin\\Qt6Network.dll", "b", "BINARY"),
        ],
        [("PyQt6\\Qt6\\translations\\qt_fr.qm", "c", "DATA")],
    )
    trim.trim_analysis(analysis)
    assert analysis.binaries == [("PyQt6\\Qt6\\bin\\Qt6Network.dll", "b", "BINARY")]
    assert analysis.datas == []


def test_user_data_dir_and_keyring_service_unchanged():
    config_text = _read("src/omnix/config.py")
    assert (
        'CONFIG_DIR = Path(os.getenv("OMNIX_CONFIG_DIR", '
        'str(Path.home() / ".gaming_ai_assistant")))'
    ) in config_text
    credential_text = _read("src/omnix/credential_store.py")
    assert '_DEFAULT_SERVICE_NAME = "gaming_ai_assistant"' in credential_text
