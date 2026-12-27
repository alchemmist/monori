const task = "monori-preview";

module.exports = async function preview({ github, context }, mode, number, sha) {
    const { repo } = context;
    if (!Number.isSafeInteger(number) || number < 1) throw Error("Invalid PR");
    const environment = `pr-${number}`;
    const { data: pr } = await github.rest.pulls.get({ ...repo, pull_number: number });
    if (pr.head.repo?.full_name !== `${repo.owner}/${repo.repo}`) return;
    const api = github.rest.repos;
    const retire = mode === "retire";
    if (retire && pr.state !== "closed" && !pr.draft) return;
    if (!retire) {
        if (mode !== "publish" || pr.state !== "open" || pr.draft || pr.head.sha !== sha) {
            throw Error("Superseded preview");
        }
        if (!/^[a-f0-9]{40}$/.test(sha)) throw Error("Invalid SHA");
    }
    const records = await github.paginate(api.listDeployments, {
        ...repo,
        environment,
        task,
        per_page: 100,
    });
    const owned = records.filter((r) => r.creator?.login === "github-actions[bot]");
    const success = async (id) => {
        const { data } = await api.listDeploymentStatuses({
            ...repo,
            deployment_id: id,
            per_page: 1,
        });
        return data[0]?.state === "success";
    };
    const status = (id, state) =>
        api.createDeploymentStatus({
            ...repo,
            deployment_id: id,
            state,
            auto_inactive: false,
            environment_url: `https://monori-pr-${number}.kosm.socrat.alchemmist.xyz/`,
            log_url: `${context.serverUrl}/${repo.owner}/${repo.repo}/actions/runs/${context.runId}`,
            description:
                state === "success"
                    ? "Preview available; see separate E2E status"
                    : "Preview retired",
        });
    if (!retire && !(owned[0]?.sha === sha && (await success(owned[0].id)))) {
        const { data } = await api.createDeployment({
            ...repo,
            ref: sha,
            task,
            environment,
            transient_environment: true,
            production_environment: false,
            auto_merge: false,
            required_contexts: [],
            payload: { pr: number, run: context.runId },
        });
        if (!data.id || data.sha !== sha) throw Error("Unexpected deployment revision");
        await status(data.id, "success");
    }
    for (const record of owned) {
        if (!retire && record.sha === sha) continue;
        if (await success(record.id)) await status(record.id, "inactive");
    }
};
