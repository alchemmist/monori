export function measureRoute(report, url, metrics) {
    if (report.runtimeError || report.runWarnings?.length || report.finalUrl !== url) {
        throw new Error(`Incomplete Lighthouse result or unexpected destination: ${url}`);
    }
    const values = {};
    for (const id of metrics) {
        const audit = report.audits[id];
        if (
            audit?.errorMessage ||
            !Number.isFinite(audit?.numericValue) ||
            audit.numericValue < 0
        ) {
            throw new Error(`Missing or invalid metric ${id}`);
        }
        values[id] = audit.numericValue;
    }
    return values;
}

function validate(id, limits, margin) {
    const names = Object.keys(limits);
    if (
        !names.length ||
        !Number.isFinite(margin) ||
        margin < 0 ||
        margin >= 1 ||
        names.some((key) => !Number.isFinite(limits[key]) || limits[key] <= 0)
    ) {
        throw new Error(`Invalid budgets for ${id}`);
    }
    return names;
}

export async function evaluate(id, limits, margin, sample) {
    const names = validate(id, limits, margin);
    const samples = [await sample()];
    if (names.some((key) => samples[0][key] >= limits[key] * (1 - margin))) {
        samples.push(await sample(), await sample());
    }
    return summarize(id, limits, samples);
}

export function summarize(id, limits, samples) {
    const names = validate(id, limits, 0);
    if (![1, 3].includes(samples.length)) throw new Error("Expected one or three samples");
    const findings = [];
    const values = {};
    for (const key of names) {
        const sorted = samples.map((row) => row[key]).sort((a, b) => a - b);
        if (sorted.some((v) => !Number.isFinite(v) || v < 0))
            throw new Error(`Invalid sample ${key}`);
        const value = sorted[Math.floor(sorted.length / 2)];
        values[key] = value;
        if (value > limits[key]) {
            findings.push({
                id: `perf.${id}.${key}`,
                message: `${id} ${key}: ${value.toFixed(3)} exceeds ${limits[key]}`,
            });
        }
    }
    return { id, samples, values, findings };
}

export function validateProfile(config, budgets, profile) {
    if (!profile || budgets.profile !== profile || budgets.margin !== 0.2) {
        throw new Error("Expected a matching profile and 20% repeat margin");
    }
    function exactKeys(record, names) {
        if (
            new Set(names).size !== names.length ||
            Object.keys(record).length !== names.length ||
            names.some((key) => !Object.hasOwn(record, key))
        )
            throw new Error("Budget coverage mismatch");
    }
    if (!config.lighthouseRoutes.length || !config.navigationScenarios.length)
        throw new Error("Empty scenario inventory");
    const metrics = Object.keys(config.metrics).filter((key) => key !== "navigation");
    exactKeys(
        budgets.routes,
        config.lighthouseRoutes.map((r) => r.id),
    );
    exactKeys(
        budgets.navigation,
        config.navigationScenarios.map((r) => r.id),
    );
    for (const route of config.lighthouseRoutes) {
        exactKeys(budgets.routes[route.id], metrics);
        validate(route.id, budgets.routes[route.id], budgets.margin);
    }
    validate("navigation", budgets.navigation, budgets.margin);
    return metrics;
}

export function outcome(profile, rows) {
    const violations = rows.flatMap((r) => r.findings);
    const findings = rows
        .filter((row) => row.findings.length)
        .map((row) => ({
            id: `perf.${row.id}`,
            message: row.findings.map((item) => item.message).join("; "),
        }));
    return {
        summary: `${profile}: ${rows.length} scenarios, ${violations.length} budget violations`,
        findings,
    };
}

export function calibration(config, budgets, runs) {
    if (runs.length < 30) throw new Error("At least 30 independent runs required");
    const metrics = validateProfile(config, budgets, budgets.profile);
    const seen = new Set();
    const signature = JSON.stringify(runs[0].environment);
    const series = {};
    for (const run of runs) {
        if (
            !run.id ||
            seen.has(run.id) ||
            !run.environment ||
            !/^[a-f0-9]{40}$/.test(run.environment.revision) ||
            run.environment.profile !== budgets.profile ||
            !run.environment.chrome ||
            !run.environment.lighthouse ||
            !run.environment.machine ||
            JSON.stringify(run.environment) !== signature
        )
            throw new Error("Duplicate or incompatible measurements");
        seen.add(run.id);
        const expected = [...config.lighthouseRoutes, ...config.navigationScenarios];
        if (run.rows.length !== expected.length) throw new Error("Incomplete suite");
        for (const [i, { id }] of expected.entries()) {
            const row = run.rows[i];
            if (row.id !== id) throw new Error("Unexpected scenario");
            const limits = budgets.routes[id] ?? { navigation: budgets.navigation[id] };
            summarize(id, limits, row.samples);
            for (const key of budgets.routes[id] ? metrics : ["navigation"]) {
                (series[`${id}.${key}`] ??= []).push(row.samples[0][key]);
            }
        }
    }
    const stats = {};
    for (const [id, values] of Object.entries(series)) {
        values.sort((a, b) => a - b);
        stats[id] = {
            p50: values[Math.ceil(values.length * 0.5) - 1],
            p95: values[Math.ceil(values.length * 0.95) - 1],
            max: values.at(-1),
        };
    }
    return { environment: runs[0].environment, runs: runs.length, stats };
}

export function nativeReport(result) {
    const failed = result.findings.length > 0;
    return {
        reportVersion: 0,
        status: failed ? "failed" : "passed",
        ...(failed ? { failureKind: "quality" } : {}),
        ...result,
        findings: result.findings.map((item) => ({ ...item, severity: "error" })),
    };
}
