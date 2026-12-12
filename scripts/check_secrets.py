"""High-confidence local secret and repository hygiene scan."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SKIP_PARTS = {
    ".git",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "env",
    "venv",
}
TEXT_SUFFIXES = {
    "",
    ".cfg",
    ".env",
    ".example",
    ".ini",
    ".md",
    ".py",
    ".toml",
    ".txt",
    ".yaml",
    ".yml",
}
SECRET_PATTERNS = {
    "private key": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    "Telegram bot token": re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}\b"),
    "OpenAI API key": re.compile(r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}\b"),
    "GitHub token": re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
}
FORBIDDEN_NAMES = {".env", ".env.local", ".env.production"}


def candidate_files() -> list[Path]:
    return sorted(
        path
        for path in PROJECT_ROOT.rglob("*")
        if path.is_file()
        and not (set(path.relative_to(PROJECT_ROOT).parts) & SKIP_PARTS)
        and path.suffix.lower() in TEXT_SUFFIXES
    )


def tracked_files() -> set[Path]:
    if shutil.which("git") is None:
        return set()
    result = subprocess.run(
        ["git", "ls-files", "-z"],
        cwd=PROJECT_ROOT,
        check=False,
        capture_output=True,
    )
    if result.returncode != 0:
        return set()
    return {PROJECT_ROOT / item.decode("utf-8") for item in result.stdout.split(b"\0") if item}


def main() -> None:
    problems: list[str] = []
    tracked = tracked_files()
    for path in tracked:
        if path.name in FORBIDDEN_NAMES:
            problems.append(f"forbidden tracked environment file: {path.relative_to(PROJECT_ROOT)}")

    for path in candidate_files():
        try:
            content = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for label, pattern in SECRET_PATTERNS.items():
            if pattern.search(content):
                problems.append(f"{label}: {path.relative_to(PROJECT_ROOT)}")

    if problems:
        raise SystemExit("Secret scan failed:\n" + "\n".join(f"- {item}" for item in problems))

    mode = "tracked files plus workspace" if tracked else "workspace (Git has no tracked files)"
    print(f"Secret scan passed: {len(candidate_files())} files checked; mode={mode}")


if __name__ == "__main__":
    main()
