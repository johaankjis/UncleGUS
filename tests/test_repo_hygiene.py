"""Repository hygiene (docs/M5_CONTRACT.md §4): tracked files must never
contain credentials, connector/gateway IDs, the Sprite URL suffix or personal
names/emails (the git author metadata is the only exception).

Only GENERIC patterns are used here: hardcoding the owner's real name, org or
Sprite URL into this test would itself publish them. The literal placeholders
`<redacted>` and `<gus>` are allowed (they are how evidence and docs spell a
redacted URL), as is the generic example address in docs/06_CONNECTORS.md.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".ico", ".gz", ".tgz", ".zip",
    ".woff", ".woff2", ".ttf", ".otf", ".mp4", ".webm", ".webp", ".db",
}

PATTERNS: dict[str, re.Pattern[str]] = {
    "connector/gateway ID": re.compile(r"api\.sprites\.dev/v1/gateway/[a-z]+/[A-Za-z0-9]{12,}"),
    "sprites.app URL suffix": re.compile(r"[a-z0-9-]+-[a-z0-9]{5}\.sprites\.app"),
    "OpenAI-style API key": re.compile(r"sk-[A-Za-z0-9]{20,}"),
    "Resend-style API key": re.compile(r"re_[A-Za-z0-9]{20,}"),
    "AWS access key id": re.compile(r"AKIA[0-9A-Z]{16}"),
    # built by concatenation so this test file never contains a match for
    # the very pattern it enforces
    "private key block": re.compile("-----BEGIN " + ".*PRIVATE " + "KEY-----"),
    "bearer token": re.compile(r"Bearer [A-Za-z0-9._-]{20,}"),
}

# The placeholder spellings allowed in docs and evidence files.
PLACEHOLDERS = ("<redacted>", "<gus>")
# The one generic example address in docs/06_CONNECTORS.md (an alias, not a person).
ALLOWED_EMAILS = {"you+lisa@gmail.com"}
PERSONAL_EMAIL = re.compile(r"[\w.+-]+@(?:gmail|yahoo|outlook|icloud)\.com")


def tracked_files() -> list[Path]:
    out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True,
                         text=True, check=True)
    return [REPO / line for line in out.stdout.splitlines() if line.strip()]


def read_text(path: Path) -> str | None:
    """File content, or None for binaries (NUL byte or known binary suffix)."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\0" in raw[:8192] or path.suffix.lower() in BINARY_SUFFIXES:
        return None
    return raw.decode("utf-8", errors="replace")


def test_tracked_files_are_clean():
    problems: list[str] = []
    for path in tracked_files():
        text = read_text(path)
        if text is None:
            continue
        rel = path.relative_to(REPO)
        # allow the literal placeholder spellings, then hunt for real IDs
        cleaned = text
        for placeholder in PLACEHOLDERS:
            cleaned = cleaned.replace(placeholder, "")
        for label, pattern in PATTERNS.items():
            for m in pattern.finditer(cleaned):
                problems.append(f"{rel}: {label}: {m.group(0)[:60]!r}")
        for m in PERSONAL_EMAIL.finditer(text):
            if m.group(0).lower() not in ALLOWED_EMAILS:
                problems.append(f"{rel}: personal email: {m.group(0)[:60]!r}")
    assert not problems, "hygiene violations in tracked files:\n" + "\n".join(problems)


def test_hygiene_patterns_catch_the_real_thing_and_pass_placeholders():
    """The patterns themselves: a real-looking ID fails, placeholders pass.

    The violation samples are built by concatenation so this test file never
    contains a match for the very patterns it enforces.
    """
    bad = [
        "REDIS_GATEWAY=https://api.sprites.dev/v1/gateway/" + "upstash/" + "Ab12Cd34Ef56Qq78",
        "url https://uncle-gus-m3a-x7k2p" + ".sprites" + ".app",
        "key sk-" + "abcdefghijklmnopqrstuv",
        "key re_" + "abcdefghijklmnopqrst",
        "aws AKIA" + "IOSFODNN7EXAMPLE",
        "-----BEGIN RSA PRIV" + "ATE KEY-----",
        "Authorization: Bearer abcdefgh" + "ijklmnopqrstuv",
        "contact somebody@" + "outlook.com",
    ]
    for sample in bad:
        hit = any(p.search(sample) for p in [*PATTERNS.values(), PERSONAL_EMAIL])
        assert hit, f"pattern missed a violation: {sample}"
    ok = [
        "https://<gus>.sprites.app",
        "https://uncle-gus-m3a-<redacted>.sprites.app",
        "you+lisa@gmail.com",
        "marigold@example.com",
    ]
    for sample in ok:
        cleaned = sample
        for placeholder in PLACEHOLDERS:
            cleaned = cleaned.replace(placeholder, "")
        assert not any(p.search(cleaned) for p in PATTERNS.values()), sample
        match = PERSONAL_EMAIL.search(sample)
        assert match is None or match.group(0).lower() in ALLOWED_EMAILS
