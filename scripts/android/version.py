# Copyright (c) 2026
import json
import re
import sys
from pathlib import Path


def code(version):
    if not re.fullmatch(r"(?:0|[1-9]\d?)(?:\.(?:0|[1-9]\d{0,2})){2}", version, re.ASCII):
        raise ValueError("Only canonical stable releases are supported")
    major, minor, patch = map(int, version.split("."))
    return 1000000 + major * 1000000 + minor * 1000 + patch


if __name__ == "__main__":
    version = sys.argv[1]
    path = Path("src-tauri/tauri.conf.json")
    config = json.loads(path.read_text())
    config["version"] = version
    config["bundle"]["android"]["versionCode"] = code(version)
    path.write_text(json.dumps(config, indent=2) + "\n")
    for name in ["Cargo.toml", "Cargo.lock"]:
        path = Path("src-tauri", name)
        content, count = re.subn(
            r'(name = "app"\nversion = ")[^"]+', lambda m: m[1] + version, path.read_text()
        )
        if count != 1:
            raise ValueError(name)
        path.write_text(content)
