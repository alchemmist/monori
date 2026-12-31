# Copyright (c) 2026
"""Trace the observed last-finisher chain for locally available Actions revisions."""

import json
import re
import sys
from datetime import datetime

import anyio
import yaml


def workflow(sha: str, path: str) -> dict:
    """Read only workflow definitions at the measured revision, never execute them."""
    if not re.fullmatch("[a-f0-9]{40}", sha) or not re.fullmatch(
        r"\.github/workflows/[\w-]+\.ya?ml", path
    ):
        raise ValueError(path)
    source = anyio.run(anyio.run_process, ["git", "show", f"{sha}:{path}"]).stdout
    return yaml.safe_load(source)["jobs"]


def graph(sha: str, path: str, names: set[str], prefix: str = "") -> dict[str, set[str]]:
    """Expand observed matrix names and local reusable workflow calls."""
    jobs = workflow(sha, path)
    members = {}
    edges = {}
    for key, job in jobs.items():
        name = prefix + job.get("name", key)
        target = job.get("uses", "")
        if target.startswith("./.github/workflows/"):
            nested = graph(sha, target[2:], names, name + " / ")
            edges.update(nested)
            members[key] = set(nested)
        else:
            members[key] = {n for n in names if n == name or n.startswith(name + " (")}
            edges.update({n: set() for n in members[key]})
    for key, job in jobs.items():
        needs = job.get("needs", [])
        for parent in [needs] if isinstance(needs, str) else needs:
            for name in members[key]:
                edges[name].update(members[parent])
    return edges


def elapsed(start: str, end: str) -> float:
    """Measure timestamp gaps in seconds."""
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def trace(run: dict, target: str) -> list[dict]:
    """Walk backwards using completed jobs only; gaps include scheduling overhead."""
    jobs = {
        j["name"]: j
        for j in run["jobs"]
        if j["runner_id"] and j["started_at"] and j["completed_at"]
    }
    edges = graph(run["head_sha"], run["path"], set(jobs))
    chain = []
    while target:
        job = jobs[target]
        parents = sorted(edges[target], key=lambda n: (jobs[n]["completed_at"], n), reverse=True)
        ready = jobs[parents[0]]["completed_at"] if parents else run["created_at"]
        chain.append(
            {
                "name": target,
                "wall": elapsed(job["started_at"], job["completed_at"]),
                "gap": elapsed(ready, job["started_at"]),
                "last_lead": elapsed(jobs[parents[1]]["completed_at"], ready)
                if len(parents) > 1
                else None,
            }
        )
        target = parents[0] if parents else ""
    return chain[::-1]


if __name__ == "__main__":
    for line in sys.stdin:
        record = json.loads(line)
        if record["id"] == int(sys.argv[1]):
            sys.stdout.write(json.dumps(trace(record, sys.argv[2])) + "\n")
