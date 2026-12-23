#!/usr/bin/env python3
"""Repository hygiene checks for CS2 Co-Mayor releases (stdlib only).

Run locally from any directory:
    python tools/check_release_hygiene.py

Checks:
  * required open-source documentation and root license markers;
  * reviewed Mod adapter manifest shape and exact tested versions;
  * local Markdown link targets;
  * tracked-file size and binary-extension hygiene;
  * a small set of high-confidence secret/private-identifier patterns.

The C# bridge is not compiled here: it requires locally installed, licensed
Cities: Skylines II managed assemblies. No network access is performed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

REQUIRED_DOCS = (
    "LICENSE",
    "README.md",
    "CHANGELOG.md",
    "THIRD_PARTY_NOTICES.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "SUPPORT.md",
    "ARCHITECTURE.md",
    "ROADMAP.md",
    ".github/workflows/ci.yml",
    ".github/dependabot.yml",
    "docs/API-REFERENCE.md",
    "docs/MOD-ADAPTER-CONTRACTS.md",
    "docs/OPEN-SOURCE-RELEASE-CHECKLIST.md",
    "docs/PLAYBOOK.md",
    "docs/evidence/README.md",
    "docs/evidence/INDEPENDENT-REVIEWS.md",
    "helpers/README.md",
    "bridge/LICENSE-CS2MCP",
    "bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj",
    "bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json",
)

LICENSE_MARKERS = (
    "MIT + NO CLAUDE License (MITNC-1.0)",
    "SPDX-License-Identifier: LicenseRef-MITNC-1.0",
    "Copyright (c) 2026 lugabe",
)

MANIFEST_PATH = "bridge/CS2MCP.Bridge/mod-adapter-manifest-v1.json"
CSPROJ_PATH = "bridge/CS2MCP.Bridge/CS2MCP.Bridge.csproj"
EXPECTED_MANIFEST_SCHEMA = "cs2mcp/mod-adapter-manifest-v1"
EXPECTED_MANIFEST_STATUS = "READONLY_CONTRACT_PHASE1_NO_ENFORCEMENT"
EXPECTED_ADAPTERS = {
    "tte": ("4.2.0", 1),
    "fiscal": ("1.3.3", 1),
    "roadBuilder": (None, 0),
    "advancedLineTool": (None, 0),
    "treeController": (None, 0),
}

# Binaries, saves, archives, raw logs and compiled launcher artifacts must not
# be committed. Source code and the text patch under analysis/ are allowed.
FORBIDDEN_SUFFIXES = {
    ".dll", ".pdb", ".exe", ".so", ".dylib", ".bundle", ".cok", ".cid",
    ".zip", ".7z", ".rar", ".tar", ".gz", ".nupkg", ".log", ".pyc", ".pyo",
    ".class", ".jar", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".mp4", ".wav",
}
MAX_TRACKED_BYTES = 2 * 1024 * 1024

SENSITIVE_PATTERNS = {
    "private-key block": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
    "GitHub classic token": re.compile(r"\bghp_[A-Za-z0-9]{36,}\b"),
    "GitHub fine-grained token": re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    "AWS access key id": re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    "SteamID64 account identifier": re.compile(r"(?<!\d)7656\d{13}(?!\d)"),
    "personal Windows user-directory path": re.compile(r"[A-Za-z]:\\Users\\[A-Za-z0-9_.-]+"),
}


def tracked_files(root: Path) -> list[Path]:
    """Return git-tracked files, falling back to filesystem walk outside git."""
    try:
        raw = subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ).stdout
        return [root / rel for rel in (p.decode("utf-8") for p in raw.split(b"\0")) if rel]
    except (OSError, subprocess.CalledProcessError):
        return sorted(
            p for p in root.rglob("*")
            if p.is_file() and ".git" not in p.parts and "node_modules" not in p.parts
        )


def check_required_docs(root: Path, errors: list[str]) -> None:
    for rel in REQUIRED_DOCS:
        if not (root / rel).is_file():
            errors.append(f"missing required document: {rel}")


def check_license(root: Path, errors: list[str]) -> None:
    path = root / "LICENSE"
    if not path.is_file():
        return
    text = path.read_text(encoding="utf-8", errors="replace")
    for marker in LICENSE_MARKERS:
        if marker not in text:
            errors.append(f"LICENSE missing marker: {marker}")


def check_manifest(root: Path, errors: list[str]) -> None:
    path = root / MANIFEST_PATH
    if not path.is_file():
        return
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"manifest is not valid UTF-8 JSON: {exc}")
        return
    if manifest.get("schema") != EXPECTED_MANIFEST_SCHEMA:
        errors.append("manifest schema mismatch")
    if manifest.get("status") != EXPECTED_MANIFEST_STATUS:
        errors.append("manifest status changed without a CI/release review update")
    policy = manifest.get("identityPolicy", {})
    if policy.get("forceAllowed") is not False:
        errors.append("manifest identityPolicy.forceAllowed must remain false")
    if policy.get("allowPrefixOrRange") is not False:
        errors.append("manifest identityPolicy.allowPrefixOrRange must remain false")
    adapters = manifest.get("adapters")
    if not isinstance(adapters, list):
        errors.append("manifest adapters must be a list")
        return
    by_key = {a.get("key"): a for a in adapters if isinstance(a, dict)}
    if set(by_key) != set(EXPECTED_ADAPTERS):
        errors.append("manifest adapter keys differ from reviewed set")
    for key, (version, tested_count) in EXPECTED_ADAPTERS.items():
        adapter = by_key.get(key)
        if not adapter:
            continue
        tested = adapter.get("testedMods") or []
        if not isinstance(tested, list) or len(tested) != tested_count:
            errors.append(f"{key}: expected {tested_count} testedMods entries")
            continue
        for mod in tested:
            if not isinstance(mod, dict):
                errors.append(f"{key}: testedMods entry is not an object")
                continue
            if mod.get("modVersion") != version:
                errors.append(f"{key}: tested modVersion is not {version}")
            if not re.fullmatch(r"[0-9a-f]{64}", str(mod.get("sha256", ""))):
                errors.append(f"{key}: tested SHA-256 is not 64 lowercase hex digits")
            if not isinstance(mod.get("bytes"), int) or mod.get("bytes", 0) <= 0:
                errors.append(f"{key}: tested DLL byte count is missing/invalid")
            contract = mod.get("assemblyContract") or {}
            types = contract.get("requiredTypes")
            if not isinstance(types, list) or not types or not all(isinstance(t, str) and t for t in types):
                errors.append(f"{key}: requiredTypes must be a non-empty string list")
        verification = adapter.get("verification") or {}
        if not isinstance(verification.get("status"), str):
            errors.append(f"{key}: verification.status missing")
    csproj = root / CSPROJ_PATH
    if csproj.is_file():
        proj = csproj.read_text(encoding="utf-8", errors="replace")
        if "mod-adapter-manifest-v1.json" not in proj or "EmbeddedResource" not in proj:
            errors.append("csproj does not embed the adapter manifest")


def strip_code(text: str) -> str:
    text = re.sub(r"```.*?```", "", text, flags=re.S)
    text = re.sub(r"`[^`\n]*`", "", text)
    return text


def check_markdown_links(root: Path, files: list[Path], errors: list[str]) -> tuple[int, int]:
    checked = 0
    docs = [p for p in files if p.suffix.lower() == ".md"]
    for md in docs:
        try:
            raw = md.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            errors.append(f"Markdown is not UTF-8: {md.relative_to(root)}")
            continue
        text = strip_code(raw)
        # Inline links only; skip autolinks and reference definitions.
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", text):
            t = target.strip()
            if t.startswith("<") and t.endswith(">"):
                t = t[1:-1].strip()
            else:
                t = t.split(' "', 1)[0].strip()
            low = t.lower()
            if not t or low.startswith(("http://", "https://", "mailto:", "#", "data:")):
                continue
            if any(ch in t for ch in ("<", ">", "{", "}")):
                continue  # documented placeholder, not a literal link
            path_part = urllib.parse.unquote(t.split("#", 1)[0].replace("\\", "/"))
            if not path_part:
                continue
            checked += 1
            candidate = (md.parent / path_part).resolve()
            try:
                candidate.relative_to(root.resolve())
            except ValueError:
                errors.append(f"link escapes repository: {md.relative_to(root)} -> {t}")
                continue
            if not candidate.exists():
                errors.append(f"broken local Markdown link: {md.relative_to(root)} -> {t}")
    return len(docs), checked


def check_files(root: Path, files: list[Path], errors: list[str]) -> int:
    total_bytes = 0
    regular = [p for p in files if p.is_file() and p.name != ".git"]
    for path in regular:
        rel = path.relative_to(root)
        if path.is_symlink():
            errors.append(f"symlink not allowed in release: {rel}")
            continue
        size = path.stat().st_size
        total_bytes += size
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            errors.append(f"forbidden binary/archive/log suffix: {rel}")
        if size > MAX_TRACKED_BYTES:
            errors.append(f"tracked file exceeds {MAX_TRACKED_BYTES} bytes: {rel} ({size} bytes)")
        if size == 0:
            errors.append(f"empty tracked file: {rel}")
    # Scan UTF-8 text candidates for a small set of high-confidence patterns.
    for path in regular:
        if path.suffix.lower() in {".png", ".jpg", ".gif", ".pdf"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for name, pattern in SENSITIVE_PATTERNS.items():
            if pattern.search(text):
                errors.append(f"sensitive pattern '{name}' found in {path.relative_to(root)}")
    return total_bytes


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    root = args.root.resolve()
    errors: list[str] = []
    check_required_docs(root, errors)
    check_license(root, errors)
    check_manifest(root, errors)
    files = tracked_files(root)
    total_bytes = check_files(root, files, errors)
    doc_count, link_count = check_markdown_links(root, files, errors)
    if errors:
        for e in errors:
            print(f"[FAIL] {e}", file=sys.stderr)
        print(f"Hygiene check failed with {len(errors)} issue(s).", file=sys.stderr)
        return 1
    print(f"[OK] required docs: {len(REQUIRED_DOCS)}")
    print("[OK] MITNC-1.0 root license markers")
    print("[OK] Mod adapter manifest schema, adapter keys, exact tested versions and SHA-256 shapes")
    print(f"[OK] tracked files: {len(files)} files, {total_bytes} bytes, no forbidden binary/large files")
    print("[OK] high-confidence secret/private-identifier scan")
    print(f"[OK] local Markdown links: {link_count} checked across {doc_count} Markdown files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
