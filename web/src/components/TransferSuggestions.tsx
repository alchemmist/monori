import MergeTransferDialog from "./MergeTransferDialog.jsx";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowUpRightFromSquare } from "@gravity-ui/icons";
import { ActionIcon, Button } from "@mantine/core";
import { isDemo, useStore } from "../store.js";
import { money, fmtDate } from "../format.js";
import Tab from "../ui/Tab.jsx";
import Txt from "../ui/Txt.jsx";
import type { Id, Transaction, TransferSuggestion } from "../types.js";

interface SuggestionState {
    loading: boolean;
    rows: TransferSuggestion[];
    byId: Map<Id, Transaction>;
}

/**
 * Pairs that look like a transfer but did not land close enough in time for the
 * server to merge them unasked. Each one is confirmed or dismissed by hand;
 * dismissing is remembered, so the same pair is never offered twice.
 */
export default function TransferSuggestions({ onClose }: { onClose: () => void }) {
    const {
        snapshot,
        transferSuggestions,
        linkTransfer,
        dismissTransferSuggestion,
        detectTransfers,
        notify,
    } = useStore();
    if (!snapshot) throw new Error("Transfer suggestions require a loaded snapshot");
    const [state, setState] = useState<SuggestionState>({
        loading: true,
        rows: [],
        byId: new Map(),
    });
    const [pending, setPending] = useState<Set<Id>>(new Set());
    const visible = state.rows.filter((pair) => !pending.has(pair.outTxId));
    const [review, setReview] = useState<[Transaction, Transaction] | null>(null);
    const [merged, setMerged] = useState(0);

    const acctName = new Map(snapshot.accounts.map((a) => [a.id, a.name]));

    const refresh = async () => {
        setState((s) => ({ ...s, loading: true }));
        try {
            const { rows, transactions } = await transferSuggestions();
            setState({
                loading: false,
                rows,
                byId: new Map(transactions.map((t) => [t.id, t])),
            });
        } catch (e) {
            setState({ loading: false, rows: [], byId: new Map() });
            notify({ title: "Failed to look for transfers", theme: "danger", content: String(e) });
        }
    };

    useEffect(() => {
        // a scan first, so anything unambiguous is merged rather than listed —
        // and reported, or a fruitful scan reads as "nothing found"
        detectTransfers().then(
            (r) => {
                setMerged(r.merged.length);
                return refresh();
            },
            () => refresh(),
        );
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    const act = (pair: TransferSuggestion, fn: () => Promise<unknown>) => async () => {
        setPending((ids) => new Set(ids).add(pair.outTxId));
        try {
            await fn();
            setState((s) => ({
                ...s,
                rows: s.rows.filter((p) => p.outTxId !== pair.outTxId || p.inTxId !== pair.inTxId),
            }));
        } catch (e) {
            notify({ title: "Failed to update the pair", theme: "danger", content: String(e) });
        } finally {
            setPending((ids) => {
                const next = new Set(ids);
                next.delete(pair.outTxId);
                return next;
            });
        }
    };

    if (review)
        return (
            <MergeTransferDialog
                out={review[0]}
                incoming={review[1]}
                onClose={() => setReview(null)}
                onMerged={() => {
                    setReview(null);
                    void refresh();
                }}
            />
        );
    return (
        <Tab title="Possible transfers" strip="Find transfers" onClose={onClose}>
            <div style={{ display: "flex", flexDirection: "column", gap: 10, paddingTop: 4 }}>
                {state.loading && <Txt caption>Looking for pairs…</Txt>}
                {!state.loading && merged > 0 && (
                    <Txt caption>
                        {merged === 1
                            ? "1 pair was merged automatically just now."
                            : `${merged} pairs were merged automatically just now.`}
                    </Txt>
                )}
                {!state.loading && visible.length === 0 && pending.size === 0 && (
                    <Txt caption>
                        {merged > 0
                            ? "Nothing else needs confirming."
                            : "Nothing to merge — a transfer needs its two legs on two different accounts, with opposite amounts within a few days of each other. You can also select two rows in Transactions and choose Merge as transfer."}
                    </Txt>
                )}
                {visible.map((pair) => {
                    const out = state.byId.get(pair.outTxId);
                    const inLeg = state.byId.get(pair.inTxId);
                    if (!out || !inLeg) return null;
                    const key = `${pair.outTxId}-${pair.inTxId}`;
                    return (
                        <div key={key} className="tx-suggestion">
                            <div className="tx-suggestion__route">
                                <span>{acctName.get(out.accountId) ?? "—"}</span>
                                <span aria-label="to">→</span>
                                <span>{acctName.get(inLeg.accountId) ?? "—"}</span>
                                <span className="money num">{money(pair.amount)}</span>
                            </div>
                            <Txt caption>
                                {fmtDate(out.date)} → {fmtDate(inLeg.date)} ·{" "}
                                {pair.days === 1 ? "1 day apart" : `${pair.days} days apart`}
                            </Txt>
                            {(out.description !== "" || inLeg.description !== "") && (
                                <Txt caption tone={pair.mismatch === true ? "danger" : "secondary"}>
                                    {out.description === "" ? "—" : out.description} →{" "}
                                    {inLeg.description === "" ? "—" : inLeg.description}
                                </Txt>
                            )}
                            <div className="tx-suggestion__actions">
                                {out.accountId === inLeg.accountId ? (
                                    <Button size="xs" onClick={() => setReview([out, inLeg])}>
                                        Review accounts
                                    </Button>
                                ) : (
                                    <Button
                                        size="xs"
                                        variant="filled"
                                        onClick={() =>
                                            void act(pair, () =>
                                                linkTransfer(pair.outTxId, pair.inTxId),
                                            )()
                                        }
                                    >
                                        Merge
                                    </Button>
                                )}
                                <Button
                                    size="xs"
                                    variant="default"
                                    onClick={() =>
                                        void act(pair, () =>
                                            dismissTransferSuggestion(pair.outTxId, pair.inTxId),
                                        )()
                                    }
                                >
                                    Not a transfer
                                </Button>
                                <ActionIcon
                                    component={Link}
                                    to={`${isDemo() ? "/demo" : ""}/transactions?transferPair=${out.id},${inLeg.id}`}
                                    aria-label="Show pair in transactions"
                                    title="Show pair in transactions"
                                    variant="subtle"
                                    size="sm"
                                    ml="auto"
                                >
                                    <ArrowUpRightFromSquare width={16} height={16} />
                                </ActionIcon>
                            </div>
                        </div>
                    );
                })}
            </div>
        </Tab>
    );
}
