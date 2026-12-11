# -*- mode: python ; coding: utf-8 -*-
# Omnix - DEBUG Build Specification
# Version 3.0 (Pure PyQt6 desktop application)
#
# This debug build includes console output for troubleshooting
#
# Build: pyinstaller Omnix_DEBUG.spec --clean --noconfirm
# Output: dist/Omnix_DEBUG/Omnix_DEBUG[.exe]
#
# Recent Updates:
# - Renamed executable to Omnix_DEBUG; added app icon and Windows version
#   resource (EDW-39). User data dir and keyring service unchanged.
# - Removed React HUD (frontend/dist) — pure PyQt6 UI (2026-05)
# - Removed PyQt6-WebEngine dependency (2026-05)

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
                    StringStruct('InternalName', 'Omnix_DEBUG'),
                    StringStruct('LegalCopyright', 'MIT License'),
                    StringStruct('OriginalFilename', 'Omnix_DEBUG.exe'),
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
        'PyQt6.QtCore', 'PyQt6.QtGui', 'PyQt6.QtWidgets',
        'omnix.config', 'omnix.game_detector', 'omnix.ai_assistant', 'omnix.gui',
        'omnix.credential_store', 'omnix.provider_tester', 'omnix.providers', 'omnix.ai_router',
        'omnix.setup_wizard', 'omnix.providers_tab', 'omnix.settings_dialog',
        'omnix.settings_tabs', 'omnix.appearance_tabs', 'omnix.keybind_manager',
        'omnix.macro_manager', 'omnix.ui.theme_manager', 'omnix.game_profile',
        'omnix.game_profiles_tab', 'omnix.game_watcher', 'omnix.overlay_modes',
        'omnix.macro_store', 'omnix.macro_runner',
        'omnix.knowledge_pack', 'omnix.knowledge_store', 'omnix.knowledge_index',
        'omnix.knowledge_ingestion', 'omnix.knowledge_integration',
        'omnix.knowledge_packs_tab', 'omnix.session_logger', 'omnix.session_coaching',
        'psutil', 'requests', 'bs4', 'dotenv', 'cryptography', 'keyring', 'pynput',
        'omnix.ui.design_system', 'omnix.ui.tokens', 'omnix.ui.icons',
        'omnix.ui.components.buttons', 'omnix.ui.components.inputs', 'omnix.ui.components.cards',
        'omnix.ui.components.layouts', 'omnix.ui.components.navigation',
        'omnix.ui.components.modals', 'omnix.ui.components.dashboard_button',
        'omnix.ui.components.avatar_display', 'omnix.ui.components.overlay',
        'omnix.ui.components.dashboard',
        'omnix.migrations', 'omnix.capabilities'
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        'IPython', 'black', 'isort', 'mypy', 'pylint', 'pytest', 'tkinter',
        # Same size trimming as Omnix.spec (EDW-41); see the comments there.
        'lxml', 'pypdfium2', 'pypdfium2_raw',
    ],
    noarchive=False,
    optimize=0,
)
_get_imports = None
if sys.platform.startswith('linux'):
    from PyInstaller.depend.bindepend import get_imports as _get_imports
_TRIMMED = trim_analysis(a, _get_imports)
print(f'Omnix_DEBUG.spec: trimmed {len(_TRIMMED)} unused Qt plugins/translations/libraries')
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='Omnix_DEBUG',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # see Omnix.spec: avoids AV false positives; UPX not on build hosts
    console=True,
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
    upx=False,
    upx_exclude=[],
    name='Omnix_DEBUG',
)
