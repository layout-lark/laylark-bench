#!/usr/bin/env python3
"""Fail-closed repository hygiene and path/artifact leak audit for laylark-bench.

Verifies that the repository contains:
- Zero binary layout streams, caches, archives, or compiled executables
- Zero host-specific absolute paths, IPv4 addresses, or unexpected GitHub repository URLs
- Clean UTF-8 text with LF line endings, no NUL bytes, and no BOM

When `.git` is present, all git-tracked files are always audited even if placed
under an otherwise ignored directory name. An optional external `--extra-patterns FILE`
(one regex per line, not tracked in git) can layer environment-specific blocklists.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_EXTS = {
    ".gds",
    ".gdsii",
    ".gds2",
    ".oas",
    ".oasis",
    ".llcache",
    ".llrc",
    ".llsc",
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".wasm",
    ".zip",
    ".gz",
    ".tgz",
    ".tar",
    ".7z",
    ".rar",
    ".dmg",
    ".msi",
    ".deb",
    ".appimage",
}

IGNORED_DIRS = {".git", "target", "work", "results", "out", "__pycache__", ".venv", "venv"}

GENERIC_LEAK_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "windows-abs-path",
        re.compile(r"(?:^|[^A-Za-z0-9_])[A-Za-z]:(?:\\|/[A-Za-z0-9._-]+/)"),
    ),
    (
        "posix-user-path",
        re.compile(r"(?:^|[^A-Za-z0-9_./])/(?:Users|home|root|opt|mnt|dev/shm)/[A-Za-z0-9._-]+"),
    ),
    (
        "ipv4-address",
        re.compile(r"\b(?!127\.0\.0\.1\b)(?!0\.0\.0\.0\b)(?:\d{1,3}\.){3}\d{1,3}\b"),
    ),
    (
        "private-dataset-ref",
        re.compile(r"\b[a-z0-9]+_private\b", re.I),
    ),
]

GITHUB_URL_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)")
ALLOWED_GITHUB_REPOS = {
    "layout-lark/laylark",
    "layout-lark/laylark-bench",
}


def _load_extra_patterns(path: Path | None) -> list[tuple[str, re.Pattern[str]]]:
    if path is None:
        return []
    out: list[tuple[str, re.Pattern[str]]] = []
    for idx, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        out.append((f"extra:{idx}", re.compile(line, re.I)))
    return out


def _collect_candidate_files(root_res: Path) -> list[Path]:
    found: dict[str, Path] = {}
    for p in sorted(root_res.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(root_res).parts
        if any(part in IGNORED_DIRS for part in rel_parts):
            continue
        found[p.relative_to(root_res).as_posix()] = p

    # Also include all git-tracked files even if they live under an ignored directory name.
    if (root_res / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(root_res), "ls-files", "-z"],
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            for item in proc.stdout.split(b"\x00"):
                if not item:
                    continue
                rel = item.decode("utf-8", "surrogateescape")
                p = root_res / rel
                if p.is_file():
                    found[rel] = p

    return [found[k] for k in sorted(found)]


def audit_tree(root: Path = ROOT, extra_patterns_file: Path | None = None) -> list[str]:
    root_res = root.resolve()
    if not root_res.is_dir():
        return [f"audit root does not exist or is not a directory: {root_res}"]

    errors: list[str] = []
    patterns = list(GENERIC_LEAK_PATTERNS) + _load_extra_patterns(extra_patterns_file)

    for p in _collect_candidate_files(root_res):
        rel = p.relative_to(root_res).as_posix()

        if p.suffix.lower() in FORBIDDEN_EXTS or p.name.lower().endswith(".tar.gz"):
            errors.append(f"forbidden binary/artifact file: {rel}")
            continue

        raw = p.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append(f"UTF-8 BOM present: {rel}")
        if b"\r\n" in raw:
            errors.append(f"CRLF line endings present: {rel}")
        if b"\x00" in raw:
            errors.append(f"NUL byte present in text file: {rel}")
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            errors.append(f"non-UTF-8 file: {rel} ({exc})")
            continue

        # Audit every file, including scripts/audit_repo.py itself (skipping only regex literal lines).
        is_self = rel == "scripts/audit_repo.py"
        for idx, line in enumerate(text.splitlines(), 1):
            if is_self and "re.compile(" in line:
                continue
            for label, rx in patterns:
                m = rx.search(line)
                if m:
                    s = max(0, m.start() - 24)
                    e = min(len(line), m.end() + 24)
                    errors.append(f"pattern [{label}] matched in {rel}:{idx}: {line[s:e]!r}")

            for m in GITHUB_URL_RE.finditer(line):
                slug = m.group(1).removesuffix(".git")
                if slug not in ALLOWED_GITHUB_REPOS:
                    errors.append(f"unexpected GitHub URL in {rel}:{idx}: {m.group(0)!r}")

    return errors


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--extra-patterns", type=Path, help="Optional file of extra regexes (one per line)")
    args = ap.parse_args(argv)

    errors = audit_tree(args.root, args.extra_patterns)
    if errors:
        print(f"audit_repo.py: FAILED ({len(errors)} issue(s)):", file=sys.stderr)
        for err in errors[:50]:
            print(f"  - {err}", file=sys.stderr)
        return 1
    print(f"audit_repo.py: PASS ({args.root.resolve()})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
