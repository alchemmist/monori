# Copyright (c) 2026
"""Inspect synthetic inputs without connecting to a database."""

import argparse
import json
import sys
from datetime import date

from monori.server.fixtures.story import DEFAULT_SEED, REFERENCE_DATE, STORY, generate


def main() -> None:
    """Print a reproducibility manifest or full internal story."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat, default=REFERENCE_DATE)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--story", action="store_true")
    args = parser.parse_args()
    story = generate(args.as_of, args.seed)
    manifest = STORY.dump_python(story, mode="json", include={"version", "as_of", "seed"})
    manifest["fingerprint"] = story.fingerprint()
    manifest["entries"] = len(story.entries)
    if args.story:
        manifest["story"] = STORY.dump_python(story, mode="json")
    json.dump(manifest, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")


if __name__ == "__main__":
    main()
