import init, { Ledger, LedgerPage, type Session } from "../mfk/mfk_wasm.js";
import type { ReportRequest } from "./engine/reportWorker.js";

let session: Session | undefined;
self.onmessage = (event: MessageEvent<ReportRequest>) => {
    const request = event.data;
    void init()
        .then(() => {
            if ("pages" in request) {
                const ledger = new Ledger([]);
                try {
                    for (const bytes of request.pages) ledger.append(new LedgerPage(bytes));
                    const basis = ledger.budget_basis(request.grid);
                    const balances = ledger.balances(request.balances);
                    session = ledger.session(request.book);
                    self.postMessage({ basis, balances }, { transfer: [basis.buffer] });
                } finally {
                    ledger.free();
                }
            } else {
                if (!session) throw new Error("Missing financial session");
                self.postMessage({ id: request.id, result: session.execute(request.action) });
            }
        })
        .catch(() => self.postMessage(null));
};
