# Copyright (c) 2027
"""
Read-only plan under the existing production writer lock.
"""

import os
import re

from publish import candidate


def plan():
    release = candidate()
    if not release:
        print("version=noop")
        return
    version = release[-1][1:]
    if not re.fullmatch(r"(?:0|[1-9][0-9]?)(?:\.(?:0|[1-9][0-9]{0,2})){2}", version):
        raise SystemExit("Unsupported mobile release version")
    print(f"version={version}")
    if os.getenv("ANDROID_RELEASE") == "enabled":
        print("android=enabled")
    if os.getenv("IOS_VERIFY_RELEASE") == "enabled":
        print("ios=enabled")


if __name__ == "__main__":
    plan()
