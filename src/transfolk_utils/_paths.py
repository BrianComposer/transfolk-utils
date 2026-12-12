"""Shared input checks for the two command-line programs."""

import sys
from itertools import combinations
from pathlib import Path


def configure_console() -> None:
    """Keep the original Unicode progress messages usable with redirected output."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")


def directory(value: str | Path) -> Path:
    if not str(value).strip():
        raise ValueError("A directory path cannot be blank.")
    path = Path(value).expanduser().resolve()
    if path.exists() and not path.is_dir():
        raise ValueError(f"Expected a directory, found a file at {path}")
    return path


def check_separate(*paths: Path) -> None:
    """Disallow overlapping trees because both engines scan recursively."""
    for a, b in combinations(paths, 2):
        if a == b or a in b.parents or b in a.parents:
            raise ValueError(f"Use separate, non-nested directories for {a} and {b}.")


def score_files(root: Path) -> list[Path]:
    if not root.is_dir():
        raise ValueError(f"Corpus directory does not exist: {root}")
    files = [
        path
        for path in root.rglob("*")
        if path.suffix.lower() in {".xml", ".musicxml", ".mxl"} and path.is_file()
    ]
    if not files:
        raise ValueError(f"No .xml, .musicxml or .mxl files found in {root}.")
    return files
