const test = require("node:test");
const assert = require("node:assert/strict");
const stage = require("./stage-status.cjs");

for (const result of ["success", "failure", "cancelled", "skipped"]) {
    test(`Dev result ${result} is bound to the train SHA, publisher and attempt`, async () => {
        const env = { SOURCE_SHA: "b".repeat(40), MANIFEST_ID: "712", GITHUB_RUN_ATTEMPT: "2" };
        let deployment;
        const statuses = [];
        const api = {
            createDeployment: async (request) => {
                deployment = { ...request, sha: request.ref, id: 45 };
                return { data: deployment };
            },
            getDeployment: async ({ deployment_id }) => {
                assert.equal(deployment_id, 45);
                return { data: deployment };
            },
            createDeploymentStatus: async (request) => statuses.push(request),
        };
        const context = {
            repo: { owner: "owner", repo: "app" },
            runId: 18,
            runAttempt: 2,
            serverUrl: "https://github.com",
        };
        const args = { github: { rest: { repos: api } }, context };
        const id = await stage(args, env);
        assert.equal(deployment.ref, env.SOURCE_SHA);
        assert.equal(deployment.environment, "dev");
        assert.equal(deployment.production_environment, false);
        assert.equal(deployment.auto_merge, false);
        assert.equal(statuses[0].state, "in_progress");
        const finish = { ...env, DEPLOYMENT_ID: id, RESULT: result };
        await assert.rejects(stage(args, { ...finish, MANIFEST_ID: "713" }), /identity/);
        await stage(args, finish);
        assert.equal(statuses.length, 2);
        assert.equal(statuses[1].state, result === "success" ? "success" : "failure");
        assert.equal(
            statuses[1].log_url,
            "https://github.com/owner/app/actions/runs/18/attempts/2",
        );
        assert.equal(statuses[1].environment_url, "https://dev.monori.alchemmist.xyz/");
    });
}

test("Prestable consumes a SHA even if cancelled before its first status", async () => {
    const repo = { owner: "owner", repo: "app" };
    const env = {
        RELEASE_STAGE: "prestable",
        SOURCE_SHA: "a".repeat(40),
        MANIFEST_ID: "712",
        GITHUB_RUN_ATTEMPT: "1",
        PUBLISH_ATTEMPT: "1",
    };
    const history = [];
    const api = {
        listDeployments: async (query) => {
            assert.deepEqual(query, {
                ...repo,
                sha: env.SOURCE_SHA,
                task: "monori-prestable",
                environment: "prestable",
                per_page: 1,
            });
            return { data: history };
        },
        createDeployment: async (request) => {
            const data = { ...request, sha: request.ref, id: 45 };
            history.push(data);
            return { data };
        },
        createDeploymentStatus: async () => {
            throw Error("cancelled");
        },
    };
    const context = { repo, runId: 18, serverUrl: "https://github.com" };
    const args = { github: { rest: { repos: api } }, context };
    await assert.rejects(stage(args, { ...env, GITHUB_RUN_ATTEMPT: "2" }), /publication/);
    await assert.rejects(
        stage(args, { ...env, GITHUB_RUN_ATTEMPT: "4", PUBLISH_ATTEMPT: "4" }),
        /publication/,
    );
    await assert.rejects(stage(args, env), /cancelled/);
    context.runId = 19;
    await assert.rejects(stage(args, { ...env, MANIFEST_ID: "713" }), /already attempted/);
    assert.equal(history.length, 1);
    const retry = { ...env, GITHUB_RUN_ATTEMPT: "2", PUBLISH_ATTEMPT: "2" };
    await assert.rejects(stage(args, retry), /already attempted/);
    history.length = 0;
    await assert.rejects(stage(args, retry), /cancelled/);
    assert.equal(history[0].payload.runAttempt, 2);
});
