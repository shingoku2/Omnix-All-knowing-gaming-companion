"""Bundle-size trimming shared by Omnix.spec and Omnix_DEBUG.spec (EDW-41).

PyInstaller's PyQt6 hooks collect every Qt plugin and translation shipped in
the wheel, and binary dependency analysis then bundles everything those
plugins link against. Omnix only uses QtCore/QtGui/QtWidgets/QtSvg, renders
its icons from inline SVG, and installs no QTranslator, so most of that is
dead weight. The worst offender is the GTK3 platform theme (libqgtk3), which
drags ~20 MB of host GTK/GLib/Pango/Cairo libraries into Linux builds.

This module only manipulates PyInstaller TOC lists (``(dest, src, typecode)``
tuples); it does not import PyInstaller so it can be unit tested directly.
"""

import os
import posixpath

# Qt plugins Omnix never loads, keyed by plugin directory. ``None`` drops the
# whole directory; otherwise the set holds plugin stems (file name without a
# ``lib`` prefix or extension), so one entry covers .so/.dll/.dylib builds.
#
# Kept on purpose: platforms xcb/wayland/offscreen/minimal (+ windows/cocoa),
# the wayland-* and xcbglintegrations helpers, platforminputcontexts (IME
# input), platformthemes/xdgdesktopportal (portal file dialogs, no GTK deps),
# iconengines/svg and imageformats svg/ico/jpeg.
EXCLUDED_QT_PLUGINS = {
    # GTK3 theme: links libgtk-3 and its whole dependency stack.
    "platformthemes": {"qgtk3"},
    # Embedded / framebuffer / remote-display backends, not desktop sessions.
    "platforms": {"qeglfs", "qlinuxfb", "qminimalegl", "qvkkhrdisplay", "qvnc"},
    "egldeviceintegrations": None,  # only used by the eglfs platform
    # evdev input (used by eglfs/linuxfb) and TUIO network touch, which is
    # the only thing linking QtNetwork.
    "generic": None,
    # Image formats Omnix never reads (it only rasterises inline SVG).
    "imageformats": {"qgif", "qicns", "qtga", "qtiff", "qwbmp", "qwebp"},
}

QT_PREFIX = "PyQt6/Qt6/"
_SYMLINK = "SYMLINK"


def _norm(dest):
    return dest.replace("\\", "/")


def _plugin_stem(filename):
    stem = filename.split(".", 1)[0]
    return stem[3:] if stem.startswith("lib") else stem


def is_excluded_qt_plugin(dest, excluded=None):
    """Return True if TOC destination ``dest`` is a Qt plugin we drop."""
    excluded = EXCLUDED_QT_PLUGINS if excluded is None else excluded
    parts = _norm(dest).split("/")
    if len(parts) < 2 or not _norm(dest).startswith(QT_PREFIX + "plugins/"):
        return False
    plugin_dir, filename = parts[-2], parts[-1]
    if plugin_dir not in excluded:
        return False
    stems = excluded[plugin_dir]
    return stems is None or _plugin_stem(filename) in stems


def is_qt_translation(dest):
    """Return True for Qt's bundled ``.qm`` translations (Omnix is English-only)."""
    return _norm(dest).startswith(QT_PREFIX + "translations/")


def _symlink_target(entry):
    dest, src, _ = entry
    dest = _norm(dest)
    return posixpath.normpath(posixpath.join(posixpath.dirname(dest), _norm(src)))


def prune_orphaned_libraries(binaries, removed, get_imports):
    """Drop libraries that only ``removed`` binaries needed.

    ``get_imports(src_path)`` returns ``(name, path)`` pairs for a binary's
    link-time dependencies (``PyInstaller.depend.bindepend.get_imports``).
    Dependencies are matched to bundled files by base name, which holds for
    ELF ``NEEDED`` entries; callers should only use this on Linux.

    A library is dropped only if it is reachable from a removed plugin and not
    reachable from any binary that stays. SYMLINK entries are left alone (the
    caller drops the ones pointing at dropped files). Returns
    ``(binaries, dropped_dests)``.
    """
    files = [e for e in binaries if e[2] != _SYMLINK]
    by_name = {}
    for dest, _src, _ in files:
        by_name.setdefault(posixpath.basename(_norm(dest)), []).append(_norm(dest))
    src_of = {_norm(dest): src for dest, src, _ in files}

    def deps_of(src):
        found = set()
        for name, _path in get_imports(src) or ():
            found.update(by_name.get(os.path.basename(name), ()))
        return found

    def closure(start):
        seen, stack = set(), list(start)
        while stack:
            dest = stack.pop()
            if dest in seen:
                continue
            seen.add(dest)
            stack.extend(deps_of(src_of[dest]) - seen)
        return seen

    candidates = set()
    for _dest, src, _ in removed:
        candidates |= closure(deps_of(src))
    if not candidates:
        return list(binaries), set()

    roots = [d for d in src_of if d not in candidates]
    orphans = candidates - closure(roots)
    return [e for e in binaries if _norm(e[0]) not in orphans], orphans


def trim_analysis(analysis, get_imports=None):
    """Filter an ``Analysis`` in place; return dropped TOC destinations.

    Pass ``get_imports`` (Linux only) to also drop libraries left with no
    remaining user once the excluded plugins are gone.
    """
    removed = [e for e in analysis.binaries if is_excluded_qt_plugin(e[0])]
    binaries = [e for e in analysis.binaries if not is_excluded_qt_plugin(e[0])]
    dropped = {_norm(e[0]) for e in removed}
    if get_imports is not None:
        binaries, orphans = prune_orphaned_libraries(binaries, removed, get_imports)
        dropped |= orphans
    binaries = [e for e in binaries if not (e[2] == _SYMLINK and _symlink_target(e) in dropped)]
    datas = [
        e
        for e in analysis.datas
        if not is_qt_translation(e[0]) and not (e[2] == _SYMLINK and _symlink_target(e) in dropped)
    ]
    dropped |= {_norm(e[0]) for e in analysis.datas if is_qt_translation(e[0])}
    analysis.binaries = binaries
    analysis.datas = datas
    return dropped
