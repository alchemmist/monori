const environment = "dev";
const task = "monori-dev-e2e";

module.exports = async function stageStatus({ github, context }, env) {
    const { SOURCE_SHA: sha, MANIFEST_ID: manifest, DEPLOYMENT_ID: id } = env;
    if (!/^[0-9a-f]{40}$/.test(sha) || !/^[1-9][0-9]*$/.test(manifest)) {
        throw Error("Missing release identity");
    }
    const { repo, runId, serverUrl } = context;
    const runAttempt = Number(env.GITHUB_RUN_ATTEMPT);
    if (!Number.isSafeInteger(runAttempt) || runAttempt < 1) throw Error("Missing run attempt");
    const log = `${serverUrl}/${repo.owner}/${repo.repo}/actions/runs/${runId}/attempts/${runAttempt}`;
    const api = github.rest.repos;
    const payload = { runId, runAttempt, manifest };
    const start = id === undefined;
    const result = start
        ? await api.createDeployment({
              ...repo,
              ref: sha,
              task,
              environment,
              auto_merge: false,
              required_contexts: [],
              production_environment: false,
              payload,
          })
        : await api.getDeployment({ ...repo, deployment_id: Number(id) });
    const record = result.data;
    if (
        !record.id ||
        record.sha !== sha ||
        record.environment !== environment ||
        record.task !== task ||
        record.payload?.runId !== runId ||
        record.payload?.runAttempt !== runAttempt ||
        record.payload?.manifest !== manifest
    )
        throw Error("Unexpected Dev deployment identity");
    const state = start ? "in_progress" : env.RESULT === "success" ? "success" : "failure";
    await api.createDeploymentStatus({
        ...repo,
        deployment_id: record.id,
        state,
        environment_url: "https://dev.monori.alchemmist.xyz/",
        log_url: log,
        auto_inactive: state === "success",
        description: {
            in_progress: "Rolling out the verified manifest and running Chromium",
            success: "Both shards passed; replicas and public revision reverified",
            failure: "Dev rollout, browser tests or final verification did not pass",
        }[state],
    });
    return String(record.id);
};
