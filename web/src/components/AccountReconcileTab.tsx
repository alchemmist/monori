import { demoRoute } from "../demo/session.js";
import { Link } from "react-router-dom";
import { useEffect, useMemo, useState } from "react";
import { Button } from "@mantine/core";
import { useStore } from "../store.js";
import { reconciliationDelta } from "../engine/kernel.js";
import { exactAmountInput, parseExactRub } from "../format.js";
import Tab from "../ui/Tab.jsx";
import { FAmountInput } from "../ui/fields.jsx";
import type { Account, ReconcileEvent } from "../types.js";

interface ReconcileTabProps {
    account: Account;
    balance: number;
    onClose: () => void;
}

export function AccountReconcileTab(props: ReconcileTabProps) {
    return <ReconcileForm key={props.account.id} {...props} />;
}

function ReconcileForm({ account, balance, onClose }: ReconcileTabProps) {
    const { reconcileAccount, reconcileHistory, notify, snapshot } = useStore();
    const demoReceipts = snapshot?.demoReconciles?.[account.id];
    const [history, setHistory] = useState<ReconcileEvent[] | "failed" | null>(null);
    const [historyVersion, refreshHistory] = useState<symbol>();
    useEffect(() => {
        let current = true;
        setHistory(null);
        void reconcileHistory(account.id).then(
            (rows) => {
                if (current) setHistory(rows);
            },
            () => {
                if (current) setHistory("failed");
            },
        );
        return () => {
            current = false;
        };
    }, [account.id, reconcileHistory, historyVersion, demoReceipts]);
    const [draft, setActual] = useState<string | null>(null);
    const actual = draft ?? exactAmountInput(balance);
    const [busy, setBusy] = useState(false);
    const actualKop = parseExactRub(actual);
    const delta = actualKop == null ? null : reconciliationDelta(account.id, balance, actualKop);

    const apply = async () => {
        if (actualKop == null) {
            notify({ title: "Balance is not a number", theme: "danger" });
            return;
        }
        setBusy(true);
        try {
            const res = await reconcileAccount(account.id, actualKop);
            notify({
                title:
                    res.delta === 0
                        ? "Already reconciled"
                        : `Adjustment of ${amount(res.delta)} posted`,
                theme: "success",
            });
            setActual(null);
            refreshHistory(Symbol());
        } catch (e) {
            notify({ title: "Failed to reconcile", theme: "danger", content: String(e) });
        } finally {
            setBusy(false);
        }
    };

    const amount = useMemo(() => {
        const options = { style: "currency", currency: account.currency } as const;
        const whole = new Intl.NumberFormat(undefined, { ...options, minimumFractionDigits: 0 });
        const fractional = new Intl.NumberFormat(undefined, {
            ...options,
            minimumFractionDigits: 2,
        });
        return (kop: number) => (kop % 100 === 0 ? whole : fractional).format(kop / 100);
    }, [account.currency]);
    const dateTime = useMemo(
        () => new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }),
        [],
    );
    const stamp = (iso: string) => dateTime.format(new Date(iso));
    return (
        <Tab
            title={`Reconcile ${account.name}`}
            strip={`Reconcile · ${account.name}`}
            persistKey="account-reconcile"
            width={30}
            onClose={onClose}
            footer={
                <Button
                    data-enter-submit
                    loading={busy}
                    disabled={delta == null}
                    onClick={() => void apply()}
                >
                    Reconcile
                </Button>
            }
        >
            <section className="rc-form">
                <div className="rc-balance">
                    <span>Computed balance</span>
                    <strong className="num">{amount(balance)}</strong>
                </div>
                <FAmountInput
                    label="Actual bank balance"
                    value={actual}
                    onChange={setActual}
                    autoFocus
                />
                {actualKop != null && delta == null && (
                    <p role="alert">Adjustment exceeds the supported amount range.</p>
                )}
                {delta != null && (
                    <p className="rc-note">
                        {delta === 0
                            ? "Balances match. No adjustment needed."
                            : `An adjustment of ${amount(delta)} will be posted.`}
                    </p>
                )}
            </section>
            <section className="rc-history" aria-label="Reconciliation history">
                <h3>History</h3>
                {history === null ? (
                    <p>Loading reconciliation history…</p>
                ) : history === "failed" ? (
                    <p>Could not load reconciliation history.</p>
                ) : !history.length ? (
                    <div className="rc-empty">
                        <strong>No reconciliations recorded.</strong>
                        <p>Your first balance check will appear here.</p>
                    </div>
                ) : (
                    <>
                        <p>Last reconciled: {stamp(history[0]!.createdAt)}</p>
                        <ol aria-label="Recent reconciliations">
                            {history.map((event) => (
                                <li key={event.id}>
                                    <header>
                                        <span className="rc-status" data-match={event.delta === 0}>
                                            {event.delta === 0 ? "Matched" : "Adjusted"}
                                        </span>
                                        <time dateTime={event.createdAt}>
                                            {stamp(event.createdAt)}
                                        </time>
                                    </header>
                                    <dl>
                                        {[
                                            ["Computed", amount(event.computedBalance)],
                                            ["Actual", amount(event.actualBalance)],
                                            [
                                                "Difference",
                                                (event.delta > 0 ? "+" : "") + amount(event.delta),
                                            ],
                                        ].map(([label, value]) => (
                                            <div key={label}>
                                                <dt>{label}</dt>
                                                <dd>{value}</dd>
                                            </div>
                                        ))}
                                    </dl>
                                    {event.adjustmentTxId != null && (
                                        <Link
                                            onClick={onClose}
                                            to={`${demoRoute() ? "/demo" : ""}/transactions?transactionId=${event.adjustmentTxId}`}
                                        >
                                            Adjustment #{event.adjustmentTxId}{" "}
                                            <span aria-hidden="true">↗</span>
                                        </Link>
                                    )}
                                </li>
                            ))}
                        </ol>
                    </>
                )}
            </section>
        </Tab>
    );
}
