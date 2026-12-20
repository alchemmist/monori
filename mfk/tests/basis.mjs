import { execFileSync } from "node:child_process";
export function exportBasis(snapshot, floor, measure = false) {
    return execFileSync(
        "target/mfk-env/bin/python",
        [
            "-c",
            `import monori_mfk, sys, time
data=sys.stdin.buffer.read()
start=time.perf_counter()
packet=monori_mfk.budget_basis(data, sys.argv[1])
if sys.argv[2]=='true': print('Native compile and encode (ms):', round((time.perf_counter()-start)*1000,2),file=sys.stderr)
sys.stdout.buffer.write(packet)`,
            floor,
            String(measure),
        ],
        {
            input: JSON.stringify(snapshot),
            maxBuffer: 16 << 20,
            stdio: ["pipe", "pipe", "inherit"],
        },
    );
}
