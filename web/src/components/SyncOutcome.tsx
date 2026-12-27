import { fmtDate } from "../format.js";

import Txt from "../ui/Txt.jsx";
import type { Account, SyncResult } from "../types.js";
export function resultBody(
    result: SyncResult,
    scoped: boolean,
    account: Pick<Account, "id" | "name"> | null,
) {
    const unmappedTails = result.unmappedTails ?? [];
    return (
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <Txt block>
                {result.inserted} new, {result.skipped} duplicates skipped
                {result.accounts != null && result.accounts.length > 1
                    ? ` across ${result.accounts.length} accounts`
                    : ""}
                .
            </Txt>
            {result.periods?.map(({ accountId, requested, outcome }) => (
                <Txt
                    block
                    key={`${accountId}:${requested.start}`}
                    tone={outcome === "partial" ? "warning" : "secondary"}
                >
                    {scoped && account && accountId === account.id
                        ? account.name
                        : `Source #${accountId}`}{" "}
                    · {requested.start} — {requested.end}:{" "}
                    {outcome === "partial"
                        ? result.inserted === 0 && result.skipped === 0
                            ? "Partial — no transactions were imported. The bank did not confirm an empty period."
                            : "Partial — some transactions may be missing"
                        : outcome === "empty"
                          ? "No transactions in this period"
                          : "Complete"}
                </Txt>
            ))}
            {result.dateFrom != null &&
                result.dateFrom !== "" &&
                result.dateTo != null &&
                result.dateTo !== "" && (
                    <Txt tone="secondary" caption>
                        {result.periods && "Transaction dates: "}
                        {fmtDate(result.dateFrom)} — {fmtDate(result.dateTo)}
                    </Txt>
                )}
            {unmappedTails.length > 0 && (
                <Txt tone="warning" caption block>
                    Cards not bound to any account:{" "}
                    {unmappedTails.map((u) => `*${u.tail} (${u.rows} rows)`).join(", ")}. Their rows
                    landed on this account — add each tail to its account (Accounts → Edit → Card
                    tails) to route them automatically.
                </Txt>
            )}
        </div>
    );
}
