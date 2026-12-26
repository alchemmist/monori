# Copyright (c) 2026
"""Reject tracked files outside the review graph's Git pathspecs."""

import json
import subprocess
from pathlib import Path

manifest = json.loads(Path(".quality-graph/manifest.json").read_text())
decisions = {
    node["id"]: node["condition"]["changed"]
    for node in manifest["flows"]["review"]["nodes"]
    if "condition" in node
}


def require_routes(prefix: str, patterns: set[str]) -> None:
    """List tracked files left over after excluding the declared Git pathspecs."""
    exclusions = [f":(top,glob,exclude){pattern}" for pattern in sorted(patterns)]
    unmapped = subprocess.check_output(["git", "ls-files", "--", prefix, *exclusions], text=True)
    if unmapped:
        message = f"Add Quality Graph routes for these files under {prefix}:\n{unmapped}"
        raise SystemExit(message)


require_routes(".", set().union(*decisions.values()))
require_routes("web/", set(decisions["web-code-changed"]) | set(decisions["stylesheet-changed"]))
