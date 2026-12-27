const test = require("node:test");
const assert = require("node:assert/strict");
const preview = require("./preview-deployment.cjs");

const sha = "a".repeat(40);
function fixture() {
    const pr = { state: "open", draft: false, head: { sha, repo: { full_name: "o/r" } } };
    const records = [];
    const statuses = new Map();
    const api = {
        createDeployment: async (request) => {
            assert.equal(request.ref, sha);
            assert.equal(request.environment, "pr-824");
            assert.equal(request.production_environment, false);
            assert.equal(request.auto_merge, false);
            const data = { id: records.length + 1, sha, creator: { login: "github-actions[bot]" } };
            records.unshift(data);
            return { data };
        },
        listDeploymentStatuses: async ({ deployment_id }) => ({
            data: [statuses.get(deployment_id)],
        }),
        createDeploymentStatus: async (request) => statuses.set(request.deployment_id, request),
    };
    const github = {
        paginate: async () => [...records],
        rest: { pulls: { get: async () => ({ data: pr }) }, repos: api },
    };
    const context = { repo: { owner: "o", repo: "r" }, serverUrl: "https://github.com", runId: 7 };
    return {
        pr,
        records,
        statuses,
        invoke: (mode) => preview({ github, context }, mode, 824, sha),
    };
}

test("same SHA is idempotent and a delayed close cannot retire a ready PR", async () => {
    const { invoke, records, statuses, pr } = fixture();
    await invoke("publish");
    await invoke("publish");
    await invoke("retire");
    assert.equal(records.length, 1);
    assert.equal(statuses.get(1).state, "success");
    assert.equal(
        statuses.get(1).environment_url,
        "https://monori-pr-824.kosm.socrat.alchemmist.xyz/",
    );
    pr.draft = true;
    await invoke("retire");
    assert.equal(statuses.get(1).state, "inactive");
    pr.draft = false;
    await invoke("publish");
    assert.equal(statuses.get(2).state, "success");
    pr.state = "closed";
    await invoke("retire");
    assert.equal(statuses.get(2).state, "inactive");
});

test("only the current same-repo head can replace an active deployment", async () => {
    const { invoke, records, statuses, pr } = fixture();
    pr.head.sha = "b".repeat(40);
    await assert.rejects(invoke("publish"), /Superseded/);
    pr.head.sha = sha;
    pr.head.repo.full_name = "fork/r";
    await invoke("publish");
    assert.equal(records.length, 0);
    pr.head.repo.full_name = "o/r";
    await invoke("publish");
    records[0].sha = "c".repeat(40);
    await invoke("publish");
    assert.equal(statuses.get(1).state, "inactive");
    assert.equal(statuses.get(2).state, "success");
});
