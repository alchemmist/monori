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
    """Require explicit matches against repository-relative Git pathspecs."""
    pathspecs = [f":(top,glob){pattern}" for pattern in sorted(patterns)]
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", prefix], text=True)
    matched = subprocess.check_output(["git", "ls-files", "-z", "--", *pathspecs], text=True)
    unmapped = "\n".join(sorted(set(tracked.split("\0")) - set(matched.split("\0"))))
    if unmapped:
        message = f"Add Quality Graph routes for these files under {prefix}:\n{unmapped}"
        raise SystemExit(message)


require_routes(".", set().union(*decisions.values()))
domains = {
    "web/src/": ["web-code", "web-assets", "stylesheet"],
    "web/": ["web-code", "web-assets", "stylesheet", "browser-harness", "docs"],
    "server/": ["backend", "server-tests", "sqlite", "postgres", "migrations"],
    "kernel/": ["kernel"],
    "mfk/": [
        "rust",
        "python-binding",
        "wasm-binding",
        "cli-replay",
        "proofs",
        "parity",
        "comparison",
        "docs",
    ],
}
for prefix, names in domains.items():
    patterns = {glob for name in names for glob in decisions[f"{name}-changed"]}
    if prefix == "web/":
        patterns.update({"web/.gitignore", "web/prototypes/**"})
    require_routes(prefix, patterns)

for decision in ("server-tests-changed", "backend-suite-changed"):
    require_routes("server/fixtures/", set(decisions[decision]))
