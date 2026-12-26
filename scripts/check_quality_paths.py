# Copyright (c) 2026
"""Reject tracked files outside the review graph's Git pathspecs."""

import json
import subprocess
from pathlib import Path

manifest = json.loads(Path(".quality-graph/manifest.json").read_text())
patterns = {
    glob
    for node in manifest["flows"]["review"]["nodes"]
    for glob in node.get("condition", {}).get("changed", [])
}
exclusions = [f":(top,glob,exclude){pattern}" for pattern in sorted(patterns)]
unmapped = subprocess.check_output(["git", "ls-files", "--", *exclusions], text=True)
if unmapped:
    message = f"Add Quality Graph routes for these files:\n{unmapped}"
    raise SystemExit(message)
