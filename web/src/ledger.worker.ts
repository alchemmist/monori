import init, { apply_ledger_delta } from "../mfk/mfk_wasm.js";
import { pageTag, type Patch } from "./ledgerDelta.js";

self.onmessage = (event: MessageEvent<Patch>) => {
    const { base, delta, target } = event.data;
    void init()
        .then(async () => {
            const bytes = apply_ledger_delta(new Uint8Array(base), new Uint8Array(delta));
            const data = bytes.slice().buffer;
            if ((await pageTag(data)) !== target) throw new Error("Ledger digest mismatch");
            self.postMessage(data, { transfer: [data] });
        })
        .catch(() => self.postMessage(null));
};
