import { demoRoute } from "../demo/session.js";
import InlineSelect from "../ui/InlineSelect.jsx";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, ArrowUpRightFromSquare } from "@gravity-ui/icons";
import { ActionIcon, Button, Tooltip } from "@mantine/core";
import { useStore } from "../store.js";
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
    const { snapshot, transferSuggestions, detectTransfers, notify } = useStore();
    if (!snapshot) throw new Error("Transfer suggestions require a loaded snapshot");
    const [state, setState] = useState<SuggestionState>({
        loading: true,
        rows: [],
        byId: new Map(),
    });
    const [merged, setMerged] = useState(0);

    const list = useRef<HTMLDivElement>(null);
    const positioned = useRef(false);
    useLayoutEffect(() => {
        const scroller = list.current?.parentElement;
        if (state.loading || positioned.current || !scroller) return;
        // column-reverse anchors removals at the bottom, so the top is negative.
        scroller.scrollTop = -scroller.scrollHeight;
        positioned.current = true;
    }, [state.loading]);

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

    return (
        <Tab title="Possible transfers" strip="Find transfers" onClose={onClose}>
            <div ref={list} className="tx-suggestions">
                {state.loading && <Txt caption>Looking for pairs…</Txt>}
                {!state.loading && merged > 0 && (
                    <Txt caption>
                        {merged === 1
                            ? "1 pair was merged automatically just now."
                            : `${merged} pairs were merged automatically just now.`}
                    </Txt>
                )}
                {!state.loading && state.rows.length === 0 && (
                    <Txt caption>
                        {merged > 0
                            ? "Nothing else needs confirming."
                            : "Nothing to merge — a transfer needs its two legs on two different accounts, with opposite amounts within a few days of each other. You can also select two rows in Transactions and choose Merge as transfer."}
                    </Txt>
                )}
                {state.rows.map((pair) => {
                    const out = state.byId.get(pair.outTxId);
                    const inLeg = state.byId.get(pair.inTxId);
                    if (!out || !inLeg) return null;
                    const key = `${pair.outTxId}-${pair.inTxId}`;
                    return (
                        <SuggestionCard
                            key={key}
                            pair={pair}
                            out={out}
                            inLeg={inLeg}
                            onRemove={() =>
                                setState((current) => ({
                                    ...current,
                                    rows: current.rows.filter((row) => row !== pair),
                                }))
                            }
                        />
                    );
                })}
            </div>
        </Tab>
    );
}

function SuggestionCard({
    pair,
    out,
    inLeg,
    onRemove,
}: {
    pair: TransferSuggestion;
    out: Transaction;
    inLeg: Transaction;
    onRemove: () => void;
}) {
    const accounts = useStore((s) => s.snapshot?.accounts) ?? [];
    const [from, setFrom] = useState(out.accountId);
    const [to, setTo] = useState(inLeg.accountId);
    const [busy, setBusy] = useState(false);
    const slot = useRef<HTMLDivElement>(null);
    const options = (id: Id) =>
        accounts
            .filter((a) => !a.archived || a.id === id)
            .map((a) => ({ value: String(a.id), label: a.name }));
    const source = accounts.find((a) => a.id === from);
    const target = accounts.find((a) => a.id === to);
    const changed = from !== out.accountId || to !== inLeg.accountId;
    const act = async (kind: "merge" | "dismiss") => {
        const node = slot.current;
        if (!node || busy) return;
        const { linkTransfer, dismissTransferSuggestion, notify } = useStore.getState();
        const slide = kind === "dismiss";
        if (!slide && (!source || !target || from === to)) return;
        setBusy(true);
        const animateChoice = () => {
            const animate =
                typeof node.animate === "function" &&
                !window.matchMedia("(prefers-reduced-motion: reduce)").matches;
            const exit = animate
                ? node.animate(
                      slide
                          ? [
                                { height: `${node.offsetHeight}px`, transform: "translateX(0)" },
                                {
                                    height: `${node.offsetHeight}px`,
                                    transform: "translateX(105%)",
                                    offset: 0.55,
                                },
                                { height: "0px", transform: "translateX(105%)" },
                            ]
                          : [{ height: `${node.offsetHeight}px` }, { height: "0px" }],
                      {
                          duration: slide ? 280 : 200,
                          easing: slide ? "ease-in-out" : "cubic-bezier(.3,0,.2,1)",
                          fill: "forwards",
                      },
                  )
                : null;

            return { exit };
        };

        const { exit } = animateChoice();
        if (!exit) node.hidden = true;
        try {
            function submitChoice() {
                return slide
                    ? dismissTransferSuggestion(out.id, inLeg.id)
                    : changed
                      ? linkTransfer(out.id, inLeg.id, {
                            originalAccounts: [out.accountId, inLeg.accountId],
                            accountNames: [source!.name, target!.name],
                            ...(from !== out.accountId && { fromAccountId: from }),
                            ...(to !== inLeg.accountId && { toAccountId: to }),
                        })
                      : linkTransfer(out.id, inLeg.id);
            }

            const request = submitChoice();
            await Promise.all([request, exit?.finished.catch(() => undefined)]);
            onRemove();
        } catch (e) {
            exit?.cancel();
            node.hidden = false;
            setBusy(false);
            notify({ title: "Failed to update the pair", theme: "danger", content: String(e) });
        }
    };
    function renderDescription() {
        return (
            (out.description !== "" || inLeg.description !== "") && (
                <Txt caption tone={pair.mismatch === true ? "danger" : "secondary"}>
                    {out.description === "" ? "—" : out.description} →{" "}
                    {inLeg.description === "" ? "—" : inLeg.description}
                </Txt>
            )
        );
    }
    return (
        <div ref={slot} className="tx-suggestion-slot" inert={busy || undefined}>
            <div className="tx-suggestion">
                <div className="tx-suggestion__route">
                    <InlineSelect
                        small
                        fullWidth
                        label="From account"
                        value={String(from)}
                        data={options(out.accountId)}
                        onChange={(v) => setFrom(Number(v))}
                    />
                    <ArrowRight width={16} height={16} aria-label="to" />
                    <InlineSelect
                        small
                        fullWidth
                        label="To account"
                        value={String(to)}
                        data={options(inLeg.accountId)}
                        onChange={(v) => setTo(Number(v))}
                    />
                </div>
                <div className="tx-suggestion__details">
                    <span className="money num">{money(pair.amount)}</span>
                    <Txt caption>
                        {fmtDate(out.date)} → {fmtDate(inLeg.date)} ·{" "}
                        {pair.days === 1 ? "1 day apart" : `${pair.days} days apart`}
                    </Txt>
                </div>
                {renderDescription()}
                <div className="tx-suggestion__actions">
                    <Tooltip label="Choose two different accounts to merge" disabled={from !== to}>
                        <span style={{ display: "inline-flex" }}>
                            <Button
                                size="xs"
                                disabled={from === to || !source || !target || busy}
                                onClick={() => void act("merge")}
                            >
                                Merge
                            </Button>
                        </span>
                    </Tooltip>
                    <Button
                        size="xs"
                        variant="default"
                        disabled={busy}
                        onClick={() => void act("dismiss")}
                    >
                        Not a transfer
                    </Button>
                    <ActionIcon
                        component={Link}
                        to={`${demoRoute() ? "/demo" : ""}/transactions?transferPair=${out.id},${inLeg.id}`}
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
        </div>
    );
}
