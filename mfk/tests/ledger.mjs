import { deepStrictEqual, strictEqual } from "node:assert";
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import init, { apply_ledger_delta, Ledger, LedgerPage } from "../../target/mfk-web/mfk_wasm.js";

const wasm = await init({ module_or_path: readFileSync("target/mfk-web/mfk_wasm_bg.wasm") });
// Length-prefixed native output keeps the fixture off disk. The first page
// contains 100 rows, followed by pages of 5,000. Only the second page changes.
const generate = `import sys, monori_mfk as m
class Row:
    date='2026-03-01'; mcc='1234'; comment=''; source='sync'; hidden=False
    bank_category='Food'; category_id=1; account_id=1; transfer_id=None
    refund_of_id=None; refund_part_id=None; refund_ids=[]; currency='RUB'
    card='*9999'; bank_url=None; splits=[]; refund_amounts={}
    def __init__(self, number):
        self.id=number
        self.amount=self.base_amount=self.account_amount=-number
        self.description='Merchant '+str(number%121)
def emit(packet):
    sys.stdout.buffer.write(len(packet).to_bytes(4, 'little'))
    sys.stdout.buffer.write(packet)
n=int(sys.argv[1])
for start in [n, *range(n-100,0,-5000)]:
    end=max(0,start-(100 if start==n else 5000))
    rows=[Row(i) for i in range(start,end,-1)]
    packet=m.ledger_page(n,rows)
    emit(packet)
    if start==n-100:
        rows[311].comment='changed'
        target=m.ledger_page(n,rows)
        emit(m.ledger_delta(packet,target))
        emit(target)`;
for (const size of [
    7403,
    50000,
    100000,
    ...(process.argv.includes("--million") ? [1000000] : []),
]) {
    const packets = execFileSync("target/mfk-env/bin/python", ["-c", generate, String(size)], {
        maxBuffer: 128 << 20,
    });
    let cursor = 0;
    function next() {
        const length = packets.readUInt32LE(cursor);
        cursor += 4;
        const data = packets.subarray(cursor, cursor + length);
        cursor += length;
        return data;
    }
    const ledger = new Ledger([]);
    let loaded = 0,
        bytes = 0,
        gzip = 0,
        deltaGzip = 0,
        indexMs = 0;
    while (cursor < packets.length) {
        const data = next();
        bytes += data.length;
        gzip += gzipSync(data).length;
        if (loaded === 100) {
            const patch = next();
            deltaGzip = gzipSync(patch).length;
            deepStrictEqual(Buffer.from(apply_ledger_delta(data, patch)), next());
        }
        const start = performance.now();
        const page = new LedgerPage(data);
        loaded += page.count();
        ledger.append(page);
        indexMs += performance.now() - start;
    }
    strictEqual(loaded, size);
    strictEqual(ledger.lookup(1n).amount, -1);
    const queryStart = performance.now();
    const hits = ledger.select({ query: "merchant 120" });
    const searchMs = performance.now() - queryStart;
    strictEqual(hits.length, Math.floor((size + 1) / 121));
    const viewStart = performance.now();
    const rows = ledger.window(size - 50, 50);
    const windowMs = performance.now() - viewStart;
    strictEqual(rows[49].id, size);
    console.log({
        size,
        bytes,
        gzip,
        deltaGzip,
        indexMs,
        searchMs,
        windowMs,
        wasmMiB: wasm.memory.buffer.byteLength / (1 << 20),
    });
    ledger.free();
}
