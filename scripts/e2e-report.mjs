// Remote jobs must never archive raw Playwright output, auth headers or fixture files.
import { writeFileSync } from "node:fs";
import { basename } from "node:path";

export default class ShardReport {
    onBegin(config, suite) {
        this.shard = config.shard;
        this.suite = suite;
    }

    onEnd(result) {
        const tests = this.suite.allTests().map((test) => ({
            id: test.id,
            file: basename(test.location.file),
            line: test.location.line,
            outcome: test.outcome(),
            attempts: test.results.map(({ retry, status, duration }) => ({
                retry,
                status,
                duration,
            })),
        }));
        const report = {
            namespace: process.env.E2E_NAMESPACE,
            origin: process.env.E2E_BASE_URL,
            shard: this.shard,
            status: result.status,
            tests,
        };
        writeFileSync("shard-report.json", JSON.stringify(report), { flag: "wx", mode: 0o600 });
    }
}
