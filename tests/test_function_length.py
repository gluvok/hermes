"""No function outside tests/ may be longer than 60 lines: it must fit on one printed page."""
from __future__ import annotations

import ast
import subprocess
from pathlib import Path

MAX_LINES = 60
REPO = Path(__file__).resolve().parent.parent


def test_no_function_is_longer_than_sixty_lines() -> None:
    tracked = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py"],
        cwd=REPO, check=True, capture_output=True, text=True,
    ).stdout.split()
    too_long = []
    for name in tracked:
        path = REPO / name
        if name.startswith("tests/") or not path.exists():
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = (node.end_lineno or node.lineno) - node.lineno + 1
                if length > MAX_LINES:
                    too_long.append(f"{name}:{node.lineno} {node.name} ({length} lines)")
    assert not too_long, "\n".join(too_long)
