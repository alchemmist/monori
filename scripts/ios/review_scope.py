"""Limit short simulator reviews to presentation-only pull requests."""

import os
import re
import sys


# Include both sides of renames via --no-renames. Unknown paths require full review.
def smoke_only(paths: list[str]) -> bool:
    """Require full review unless every changed path is allowlisted."""
    return bool(paths) and all(
        re.fullmatch(
            r"docs/.*|web/src/(?:components|pages)/(?:[^/]+\.css|"
            r"(?:Budget|Year)[A-Za-z]*(?:\.test)?\.tsx)",
            path,
        )
        for path in paths
    )


if __name__ == "__main__":
    paths = os.fsdecode(sys.stdin.buffer.read()).split("\0")[:-1]
    sys.stdout.write(f"smoke={str(smoke_only(paths)).lower()}\n")
