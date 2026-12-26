# Socrat Compute push probe

This standalone Quality Graph checks the HTTPS client and native reporting on a fixed historical
mutation fixture. It does not evaluate the push revision, check out Monori, gate releases, or
replace hosted mutation or performance jobs. The root graph and release workflow are unchanged.

Only `main` pushes touching `ci/compute/**` or the generated workflow launch this historical
fixture. Unrelated commits must not displace a waiting probe. Running jobs are not cancelled
by new pushes. GitHub may still replace an older pending job in the same concurrency group.
This is not a per-commit quality gate or a required merge check.

The `socrat-compute` GitHub environment must allow only the `main` branch, not tags. Set
`SOCRAT_COMPUTE_TOKEN` there only, never at repository level. Use a short-lived grant restricted
to the `mutation` template. Rotate by installing a second grant, verifying a push, then revoking
the old grant. To stop the probe, disable the dedicated workflow and revoke the grant.

With the repository’s pinned Quality Graph dependencies, run:

```sh
uv run --group quality-graph bash ci/compute/render.sh --write
uv run --group quality-graph bash ci/compute/render.sh
```

The pinned Quality Graph push trigger cannot express path filters. The renderer compiles
an isolated graph in a temporary directory, validates it and adds the environment restriction
to the sole job. It scopes push paths, preserves active runs, pins the artifact uploader and names the workflow independently of the
root graph. Never substitute a release node or remove the environment to work around this limit.
