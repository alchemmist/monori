const threshold = Number(process.env["MUTATION_THRESHOLD"] ?? 85);

export default {
    $schema: "./node_modules/@stryker-mutator/core/schema/stryker-schema.json",
    testRunner: "vitest",
    coverageAnalysis: "perTest",
    // the whole app, not just the engine: coverage says a line ran, mutation
    // says an assertion would have noticed it change, and the components are
    // where that distinction has actually cost us
    mutate: [
        "src/**/*.{ts,tsx}",
        "!src/**/*.test.{ts,tsx}",
        "!src/main.tsx",
        "!src/test/**",
        // generative canvas art: every mutant lands on a 2d context jsdom does
        // not implement, so they all survive for a reason no test can fix
        "!src/components/Meadow.tsx",
        "!src/components/GlyphFlower.tsx",
        // bundled sample data, not logic
        "!src/demo/**",
    ],
    // a class name, a label or a palette entry blanked out is a mutant no
    // sensible test kills — asserting every literal in the markup is how a
    // suite becomes a change detector. What is left is the bug-shaped set:
    // conditionals, comparisons, arithmetic, booleans and dropped statements.
    mutator: {
        plugins: [],
        legacyDecorators: true,
        excludedMutations: ["StringLiteral", "ObjectLiteral", "ArrayDeclaration"],
    },
    // module-level mutants (nav tables, theme objects) cannot be attributed to
    // a single test, so stryker would rerun the entire suite for each one —
    // hours of wall clock for constants no assertion is meant to pin
    ignoreStatic: process.env["MUTATION_DIFF"] !== "1",
    reporters: ["clear-text", "progress-append-only"],
    concurrency: process.env["RUNNER_ENVIRONMENT"] === "self-hosted" ? 1 : 4,
    // the docs pages glob ../../docs/*.md, which a sandbox copy of web/ alone
    // cannot resolve; mutating in place keeps that path real (stryker restores
    // the originals when the run ends)
    inPlace: true,
    // reuse the previous verdict for untouched code: a full sweep of the app is
    // an overnight job, a pull request that moves three files is minutes
    incremental: true,
    // jsdom mounts are slower than the engine's pure functions, and a mutant
    // that puts a component into an infinite render loop must time out rather
    // than hang the run
    timeoutMS: 30000,
    timeoutFactor: 3,
    // the dry run mounts every component test once under instrumentation; the
    // 5-minute default is an engine-sized budget, not an app-sized one
    dryRunTimeoutMinutes: 30,
    thresholds: { high: Math.min(100, threshold + 5), low: threshold, break: threshold },
} satisfies Partial<StrykerOptions>;
import type { StrykerOptions } from "@stryker-mutator/api/core";
