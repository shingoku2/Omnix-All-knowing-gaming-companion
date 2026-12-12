"""Release version guard and notes extraction for .github/workflows/release.yml (EDW-38).

Usage:
    python scripts/release_version.py label --tag v3.0.0-rc1
        Tag build: prints "3.0.0-rc1". Fails unless the tag is v<__version__>
        or v<__version__>-rcN.
    python scripts/release_version.py label --dev <short-sha>
        Manual build: prints "<version>-dev.<short-sha>".
    python scripts/release_version.py version
        Prints __version__ (e.g. "3.0.0"), the Windows installer's AppVersion.
    python scripts/release_version.py notes --output release-notes.md
        Writes the CHANGELOG section for __version__ (falling back to
        [Unreleased]) plus the fixed release disclaimer.
    python scripts/release_version.py arch [--machine AMD64]
        Prints the artifact architecture (x64 or arm64) for platform.machine()
        or the given machine name. Does not check versions.

Every other command first checks that src/omnix/__init__.py __version__ equals
pyproject.toml [project].version and exits non-zero if they disagree.
"""

from __future__ import annotations

import argparse
import platform
import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

_INIT_VERSION_RE = re.compile(r"""^__version__\s*=\s*['"]([^'"]+)['"]""", re.M)
_HEADING_RE = re.compile(r"^##\s+\[?([^\]\s]+)\]?")
_LINK_REFERENCE_RE = re.compile(r"^\s{0,3}\[[^\]]+\]:\s*\S")
_DEV_SHA_RE = re.compile(r"^[0-9a-f]{4,40}$")

# One line per bullet: GitHub renders single newlines in release notes as breaks.
_NOTES_BULLETS = (
    "**Windows:** `-windows-x64-setup.exe` installs Omnix for your user (no admin needed; "
    "uninstall from *Settings* → *Apps*, which keeps your data); `-windows-x64.zip` is "
    "the portable build: extract it and run `Omnix.exe`.",
    "**Unsigned builds.** These binaries are not code-signed. On Windows, SmartScreen may "
    'warn "Windows protected your PC": choose *More info* → *Run anyway*. On macOS, '
    "Gatekeeper blocks the app on first launch: right-click `Omnix.app` → *Open*, or allow "
    "it under *System Settings* → *Privacy & Security*.",
    "**Verify your download** against `SHA256SUMS.txt` from this release: "
    "`sha256sum -c SHA256SUMS.txt --ignore-missing` (Linux). On macOS run "
    "`shasum -a 256 <archive>` and on Windows PowerShell "
    "`Get-FileHash <archive> -Algorithm SHA256`, then compare the hash with the "
    "archive's line in `SHA256SUMS.txt`.",
    "**No auto-update.** Omnix does not update itself; download new releases from this page.",
    "**The macOS build is EXPERIMENTAL:** built by CI, never tested on a real Mac.",
)
RELEASE_NOTES_FOOTER = "---\n\n### Before you install\n\n" + "".join(
    f"- {bullet}\n" for bullet in _NOTES_BULLETS
)


class ReleaseVersionError(Exception):
    """Raised when versions, tags or the changelog do not line up."""


def read_init_version(root: Path = REPO_ROOT) -> str:
    path = root / "src" / "omnix" / "__init__.py"
    match = _INIT_VERSION_RE.search(path.read_text(encoding="utf-8"))
    if not match:
        raise ReleaseVersionError(f"No __version__ found in {path}")
    return match.group(1)


def read_pyproject_version(root: Path = REPO_ROOT) -> str:
    path = root / "pyproject.toml"
    with path.open("rb") as fh:
        data = tomllib.load(fh)
    try:
        return str(data["project"]["version"])
    except KeyError as exc:
        raise ReleaseVersionError(f"No [project].version in {path}") from exc


def checked_version(root: Path = REPO_ROOT) -> str:
    """Return the app version, failing if __init__.py and pyproject.toml disagree."""
    init_version = read_init_version(root)
    pyproject_version = read_pyproject_version(root)
    if init_version != pyproject_version:
        raise ReleaseVersionError(
            f"Version mismatch: src/omnix/__init__.py has {init_version!r} but "
            f"pyproject.toml has {pyproject_version!r}"
        )
    return init_version


def tag_label(tag: str, version: str) -> str:
    """Return the version label for a release tag (tag without the leading v)."""
    if not re.fullmatch(rf"v{re.escape(version)}(-rc[1-9][0-9]*)?", tag):
        raise ReleaseVersionError(
            f"Tag {tag!r} does not match version {version!r}: expected "
            f"v{version} or v{version}-rcN"
        )
    return tag[1:]


def dev_label(short_sha: str, version: str) -> str:
    """Return the version label for an untagged (workflow_dispatch) build."""
    if not _DEV_SHA_RE.fullmatch(short_sha):
        raise ReleaseVersionError(f"Not a short git SHA: {short_sha!r}")
    return f"{version}-dev.{short_sha}"


_ARCH_ALIASES = {
    "x86_64": "x64",
    "amd64": "x64",
    "x64": "x64",
    "arm64": "arm64",
    "aarch64": "arm64",
}


def normalize_arch(machine: str) -> str:
    """Map a platform.machine() value to the artifact arch name (x64 or arm64).

    Strips whitespace (Windows Python run from Git Bash leaves a trailing CR)
    and ignores case (Windows reports AMD64/ARM64).
    """
    arch = _ARCH_ALIASES.get(machine.strip().lower())
    if arch is None:
        raise ReleaseVersionError(f"Unknown machine architecture: {machine.strip()!r}")
    return arch


def changelog_section(changelog: str, version: str) -> str:
    """Return the body of the "## <version>" section, else "## [Unreleased]".

    Accepts "## 3.0.0", "## [3.0.0]" and either form followed by a date.
    The section ends at the next level-2 heading. Link-reference definitions
    such as "[3.0.0]: https://..." are dropped, since Keep a Changelog puts
    them at the end of the file, inside the last section.
    """
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in changelog.splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            current = sections.setdefault(heading.group(1).lower(), [])
            continue
        if _LINK_REFERENCE_RE.match(line):
            continue
        if current is not None:
            current.append(line)

    for key in (version.lower(), "unreleased"):
        body = "\n".join(sections.get(key, [])).strip()
        if body:
            return body
    raise ReleaseVersionError(f"CHANGELOG has no non-empty section for {version} or [Unreleased]")


def release_notes(root: Path = REPO_ROOT) -> str:
    version = checked_version(root)
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    return f"{changelog_section(changelog, version)}\n\n{RELEASE_NOTES_FOOTER}"


def main(argv: list[str] | None = None, root: Path = REPO_ROOT) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    label = sub.add_parser("label", help="print the version label for artifact names")
    source = label.add_mutually_exclusive_group(required=True)
    source.add_argument("--tag", help="release tag, e.g. v3.0.0 or v3.0.0-rc1")
    source.add_argument("--dev", metavar="SHORT_SHA", help="short commit SHA for a dev build")
    sub.add_parser("version", help="print __version__ after checking it matches pyproject.toml")
    notes = sub.add_parser("notes", help="write GitHub release notes")
    notes.add_argument("--output", type=Path, required=True)
    arch = sub.add_parser("arch", help="print the artifact architecture (x64 or arm64)")
    arch.add_argument("--machine", help="machine name to map (default: platform.machine())")
    args = parser.parse_args(argv)

    try:
        if args.command == "arch":
            machine = args.machine if args.machine is not None else platform.machine()
            print(normalize_arch(machine))
        elif args.command == "version":
            print(checked_version(root))
        elif args.command == "label":
            version = checked_version(root)
            print(tag_label(args.tag, version) if args.tag else dev_label(args.dev, version))
        else:
            args.output.write_text(release_notes(root), encoding="utf-8")
            print(f"Wrote release notes to {args.output}")
    except ReleaseVersionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
