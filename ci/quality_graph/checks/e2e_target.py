# Copyright (c) 2026
"""Validate trusted remote E2E rollout evidence before and after Playwright."""

import argparse
import sys
from dataclasses import field
from pathlib import Path
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, TypeAdapter, ValidationError
from pydantic.dataclasses import dataclass

type Digest = Annotated[str, Field(pattern=r"^sha256:[0-9a-f]{64}$")]
type Revision = Annotated[str, Field(pattern=r"^[0-9a-f]{40}$")]


_CONFIG = ConfigDict(strict=True, extra="forbid")


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Images:
    """Digests keyed by workload, never an unordered image set."""

    front: Digest
    back: Digest
    sync: Digest


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Candidate:
    """Expected deployment from the trusted build, independent of live state."""

    target: Literal["pr-beta", "dev"]
    pr: Annotated[int, Field(gt=0, le=9007199254740991)] | None = None
    revision: Revision
    images: Images

    def origin(self) -> str:
        """Derive the only allowed browser origin from the deployment identity."""
        if self.target == "dev" and self.pr is None:
            return "https://dev.monori.alchemmist.xyz"
        if self.target == "pr-beta" and self.pr is not None:
            if self.images.front == self.images.back == self.images.sync:
                return f"https://monori-pr-{self.pr}.kosm.socrat.alchemmist.xyz"
            message = "Kosm serves all components from one preview image"
            raise ValueError(message)
        message = "Only PR previews require a pull request number"
        raise ValueError(message)


@dataclass(frozen=True, kw_only=True, config=_CONFIG)
class Rollout:
    """Fresh observer sample of all serving replicas and the public route."""

    origin: str
    revision: Revision
    images: Images
    ready: bool
    sample: Annotated[int, Field(gt=0)] = field(compare=False)
    generation: Annotated[str, Field(pattern=r"^[A-Za-z0-9._:-]{1,128}$")]


def verify(candidate: Candidate, before: Rollout, after: Rollout | None = None) -> str:
    """Return a safe browser origin only for a matching, unchanged deployment."""
    origin = candidate.origin()
    if not before.ready or before.origin != origin:
        message = "Unexpected or unready E2E route"
        raise ValueError(message)
    if before.revision != candidate.revision or before.images != candidate.images:
        # Only validated hashes, never the observer payload or environment.
        for component, expected, observed in (
            ("revision", candidate.revision, before.revision),
            ("front", candidate.images.front, before.images.front),
            ("back", candidate.images.back, before.images.back),
            ("sync", candidate.images.sync, before.images.sync),
        ):
            if expected != observed:
                sys.stderr.write(f"{component}: candidate={expected} live={observed}\n")
        message = "Live E2E revision or component digest differs from the build"
        raise ValueError(message)
    if after is not None and (before != after or after.sample <= before.sample):
        message = "E2E deployment changed or observation is stale"
        raise ValueError(message)
    return origin


def main(argv: list[str] | None = None) -> None:
    """Emit the Playwright setting on admission; require fresh evidence on acceptance."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("before", type=Path)
    phase = parser.add_mutually_exclusive_group(required=True)
    phase.add_argument("--admit", action="store_true")
    phase.add_argument("--accept", type=Path, metavar="AFTER")
    args = parser.parse_args(argv)
    try:
        candidate = TypeAdapter(Candidate).validate_json(args.candidate.read_bytes())
        before = TypeAdapter(Rollout).validate_json(args.before.read_bytes())
        after = (
            TypeAdapter(Rollout).validate_json(args.accept.read_bytes()) if args.accept else None
        )
        origin = verify(candidate, before, after)
    except (OSError, ValidationError):
        parser.error("Missing or invalid E2E deployment metadata")
    except ValueError as error:
        parser.error(str(error))
    if args.admit:
        sys.stdout.write(f"E2E_BASE_URL={origin}\n")


if __name__ == "__main__":
    main()
