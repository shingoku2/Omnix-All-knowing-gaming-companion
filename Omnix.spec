# -*- mode: python ; coding: utf-8 -*-
# Omnix - PyInstaller Build Specification
# Version 3.0 (Pure PyQt6 desktop application)
#
# Build: pyinstaller Omnix.spec --clean --noconfirm
# Output: dist/Omnix/Omnix[.exe] (plus dist/Omnix.app on macOS)
#
# Recent Updates:
# - Renamed executable to Omnix; added app icon, Windows version resource and
#   macOS .app bundle (EDW-39). User data dir and keyring service unchanged.
# - Removed React HUD (frontend/dist) — pure PyQt6 UI (2026-05)
# - Removed PyQt6-WebEngine dependency (2026-05)
# - Knowledge index persistence fix (2025-11-19)

import os
import re
import sys

_SPEC_DIR = os.path.dirname(os.path.abspath(SPEC))
sys.path.insert(0, os.path.join(_SPEC_DIR, 'scripts'))
from pyinstaller_trim import trim_analysis  # noqa: E402


def _read_version():
    """Parse __version__ from src/omnix/__init__.py without importing omnix."""
    init_path = os.path.join(_SPEC_DIR, 'src', 'omnix', '__init__.py')
    with open(init_path, encoding='utf-8') as fh:
        match = re.search(r'^__version__\s*=\s*[\'"]([^\'"]+)[\'"]', fh.read(), re.M)
    if not match:
        raise SystemExit(f'Could not find __version__ in {init_path}')
    return match.group(1)


APP_VERSION = _read_version()
# Windows needs a 4-part numeric tuple; take the leading digits of each part.
_VERSION_TUPLE = tuple(
    (
        [int(m.group()) for m in (re.match(r'\d+', p) for p in APP_VERSION.split('.')) if m]
        + [0, 0, 0, 0]
    )[:4]
)

_ICON_DIR = os.path.join(_SPEC_DIR, 'assets', 'icons')
if sys.platform == 'win32':
    APP_ICON = os.path.join(_ICON_DIR, 'omnix.ico')
elif sys.platform == 'darwin':
    APP_ICON = os.path.join(_ICON_DIR, 'omnix.icns')
else:
    APP_ICON = os.path.join(_ICON_DIR, 'omnix.png')

VERSION_INFO = None
if sys.platform == 'win32':
    # Imported lazily: versioninfo needs pefile, which only Windows builds have.
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo,
        StringFileInfo,
        StringStruct,
        StringTable,
        VarFileInfo,
        VarStruct,
        VSVersionInfo,
    )

    VERSION_INFO = VSVersionInfo(
        ffi=FixedFileInfo(filevers=_VERSION_TUPLE, prodvers=_VERSION_TUPLE),
        kids=[
            StringFileInfo([
                StringTable('040904B0', [
                    StringStruct('CompanyName', 'shingoku2'),
                    StringStruct('FileDescription', 'Omnix'),
                    StringStruct('FileVersion', APP_VERSION),
                    StringStruct('InternalName', 'Omnix'),
                    StringStruct('LegalCopyright', 'MIT License'),
                    StringStruct('OriginalFilename', 'Omnix.exe'),
                    StringStruct('ProductName', 'Omnix'),
                    StringStruct('ProductVersion', APP_VERSION),
                ])
            ]),
            VarFileInfo([VarStruct('Translation', [1033, 1200])]),
        ],
    )

_PYNPUT_IMPORTS = {
    'win32': ['pynput.keyboard._win32', 'pynput.mouse._win32'],
    'darwin': ['pynput.keyboard._darwin', 'pynput.mouse._darwin'],
}.get(sys.platform, ['pynput.keyboard._xorg', 'pynput.mouse._xorg'])

a = Analysis(
    ['main.py'],
    pathex=['src'],
    binaries=[],
    datas=[
        ('.env.example', '.'),
        ('README.md', '.'),
        ('SETUP.md', '.'),
        ('src/omnix/ui/omnix.qss', 'omnix/ui'),
    ],
    hiddenimports=_PYNPUT_IMPORTS + [
        # PyQt6
        'PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtWidgets',
        # Core modules
        'omnix.config', 'omnix.game_detector', 'omnix.ai_assistant', 'omnix.gui',
        # New secure modules
        'omnix.credential_store', 'omnix.provider_tester', 'omnix.providers',
        'omnix.ai_router', 'omnix.setup_wizard', 'omnix.migrations', 'omnix.capabilities',
        # Settings and UI
        'omnix.providers_tab', 'omnix.settings_dialog', 'omnix.settings_tabs', 'omnix.appearance_tabs',
        # Game profiles and macros
        'omnix.game_profile', 'omnix.game_profiles_tab', 'omnix.game_watcher', 'omnix.overlay_modes',
        'omnix.macro_store', 'omnix.macro_runner',
        # Knowledge and session management
        'omnix.knowledge_pack', 'omnix.knowledge_store', 'omnix.knowledge_index', 'omnix.knowledge_ingestion',
        'omnix.knowledge_integration', 'omnix.knowledge_packs_tab', 'omnix.session_logger',
        'omnix.session_coaching',
        # Managers
        'omnix.keybind_manager', 'omnix.macro_manager', 'omnix.ui.theme_manager',
        # Utilities
        'psutil', 'requests', 'bs4', 'dotenv', 'cryptography', 'keyring', 'pynput',
        # UI Design System
        'omnix.ui.design_system', 'omnix.ui.tokens', 'omnix.ui.icons',
        'omnix.ui.components.buttons', 'omnix.ui.components.inputs', 'omnix.ui.components.cards',
        'omnix.ui.components.layouts', 'omnix.ui.components.navigation', 'omnix.ui.components.modals',
        'omnix.ui.components.dashboard_button', 'omnix.ui.components.avatar_display',
        'omnix.ui.components.overlay', 'omnix.ui.components.dashboard'
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'IPython', 'black', 'isort', 'mypy', 'pylint', 'pytest', 'tkinter',
        # bs4 is only used with "html.parser"; lxml is an optional bs4 builder.
        'lxml',
        # Only pdfplumber's page.to_image() rendering needs pdfium; Omnix uses
        # pdfplumber for text extraction (pdfminer), which does not.
        'pypdfium2', 'pypdfium2_raw',
    ],
    noarchive=False,
    optimize=0,
)
# Drop unused Qt plugins/translations and (on Linux) the host libraries only
# they linked, e.g. the GTK3 stack behind libqgtk3. See scripts/pyinstaller_trim.py.
_get_imports = None
if sys.platform.startswith('linux'):
    from PyInstaller.depend.bindepend import get_imports as _get_imports
_TRIMMED = trim_analysis(a, _get_imports)
print(f'Omnix.spec: trimmed {len(_TRIMMED)} unused Qt plugins/translations/libraries')
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Omnix',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX stays off: UPX-packed executables trigger Windows antivirus false
    # positives, and UPX is not installed on the build hosts anyway.
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=APP_ICON,
    version=VERSION_INFO,
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,  # see EXE above
    upx_exclude=[],
    name='Omnix',
)

if sys.platform == 'darwin':
    app = BUNDLE(
        coll,
        name='Omnix.app',
        icon=APP_ICON,
        bundle_identifier='com.shingoku2.omnix',
        info_plist={
            'CFBundleName': 'Omnix',
            'CFBundleDisplayName': 'Omnix',
            'CFBundleShortVersionString': APP_VERSION,
            'CFBundleVersion': APP_VERSION,
            'NSHighResolutionCapable': True,
        },
    )
