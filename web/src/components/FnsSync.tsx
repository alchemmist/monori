import { Button, Checkbox } from "@mantine/core";
import { useEffect, useState } from "react";
import { api } from "../api.js";
import { fmtDate, rubExact } from "../format.js";
import { useStore } from "../store.js";
import type { SyncResult } from "../types.js";
import { FTextInput } from "../ui/fields.jsx";
import Txt from "../ui/Txt.jsx";
import "../pages/transfers.css";

export function FnsCredentials({
    replacing,
    value,
    onChange,
}: {
    replacing: boolean;
    value: Record<string, string>;
    onChange: (value: Record<string, string>) => void;
}) {
    return (
        <>
            <Txt tone="secondary" caption>
                Monori signs in to My Receipts Online in a browser on this server. Your phone number
                and session are stored on the server. Receipts are available across your accounts.
            </Txt>
            {replacing && (
                <Txt caption>
                    Re-enter your phone number to sign in again. Updating this login clears its
                    saved session and turns off automatic sync. Existing receipts are kept.
                </Txt>
            )}
            <FTextInput
                label="Phone number"
                type="tel"
                autoComplete="tel"
                value={value["phone"] ?? ""}
                onChange={(event) => onChange({ ...value, phone: event.currentTarget.value })}
            />
            <Checkbox
                checked={value["consent"] === "yes"}
                onChange={(event) =>
                    onChange({ ...value, consent: event.currentTarget.checked ? "yes" : "" })
                }
                label={
                    <>
                        I consent to FNS processing my personal data as described on{" "}
                        <a href="https://lkdr.nalog.ru/login" target="_blank" rel="noreferrer">
                            FNS My Receipts Online
                        </a>{" "}
                        and authorize Monori to access my receipts.
                    </>
                }
            />
            <Checkbox
                checked={value["auto_link"] === "yes"}
                onChange={(event) =>
                    onChange({ ...value, auto_link: event.currentTarget.checked ? "yes" : "no" })
                }
                label="Automatically link unique same-day matches"
                description="Off by default. Only exact cashless amounts on RUB transactions and RUB accounts qualify. Wider date ranges always require manual review."
            />
        </>
    );
}

export function FnsCaptcha({
    imageUrl,
    answer,
}: {
    imageUrl: string;
    answer: (code: string) => void;
}) {
    return (
        <img
            alt="FNS CAPTCHA"
            src={imageUrl}
            style={{ maxWidth: "100%", cursor: "crosshair" }}
            onClick={({ currentTarget, clientX, clientY }) => {
                const { naturalWidth, naturalHeight } = currentTarget;
                const { left, top, width, height } = currentTarget.getBoundingClientRect();
                if (!naturalWidth || !naturalHeight || !width || !height) return;
                const x = Math.floor(((clientX - left) * naturalWidth) / width);
                const y = Math.floor(((clientY - top) * naturalHeight) / height);
                if (x >= 0 && x < naturalWidth && y >= 0 && y < naturalHeight)
                    answer(`click:${x}:${y}`);
            }}
        />
    );
}

export function FnsSyncResult({ result }: { result: SyncResult }) {
    const report = result.receipts;
    return (
        <>
            <Txt block>
                {result.inserted} new {result.inserted === 1 ? "receipt" : "receipts"} ·{" "}
                {result.skipped} skipped
            </Txt>
            {report && (
                <Txt block>
                    {report.matched} unique {report.matched === 1 ? "match" : "matches"} ·{" "}
                    {report.cash_only} cash-only · {report.ambiguous} to review · {report.unmatched}{" "}
                    without matches · {report.skipped} excluded from matching
                </Txt>
            )}
            <FnsReceiptList />
        </>
    );
}

type Receipts = Awaited<ReturnType<typeof api.outstandingReceipts>>;
const pageSize = 50;

export function FnsReceiptList() {
    const receiptTick = useStore((state) => state.receiptTick);
    return <OutstandingReceipts key={receiptTick} />;
}

function OutstandingReceipts() {
    const [rows, setRows] = useState<Receipts | "failed" | null>(null);
    const [limit, setLimit] = useState(pageSize);
    useEffect(() => {
        if (rows !== null) return;
        let active = true;
        void api.outstandingReceipts().then(
            (receipts) => {
                if (active) setRows(receipts);
            },
            () => {
                if (active) setRows("failed");
            },
        );
        return () => {
            active = false;
        };
    }, [rows]);

    if (rows === null) return <Txt role="status">Loading unmatched receipts…</Txt>;
    if (rows === "failed")
        return (
            <>
                <Txt role="alert" tone="danger">
                    Could not load unmatched receipts.
                </Txt>
                <Button variant="default" onClick={() => setRows(null)}>
                    Retry loading receipts
                </Button>
            </>
        );
    if (rows.length === 0) return <Txt role="status">No unmatched receipts.</Txt>;
    return (
        <>
            <strong>Unmatched receipts ({rows.length})</strong>
            <Txt tone="secondary" caption>
                Select a transaction and choose FNS receipt to review or change its link.
            </Txt>
            <div className="tx-suggestions" role="list" aria-label="Unmatched receipts">
                {rows.slice(0, limit).map((r) => (
                    <div className="tx-suggestion" role="listitem" key={r.key}>
                        <div className="tx-suggestion__details">
                            <strong>{r.seller || r.place || r.inn}</strong>
                            <Txt caption>
                                {fmtDate(r.issued)} {r.issued.slice(11, 16)}
                            </Txt>
                        </div>
                        <div className="tx-suggestion__details">
                            <span className="money num">Total {rubExact(r.total)} ₽</span>
                            <Txt caption>
                                {r.amount === 0 ? "Cash only" : `Cashless ${rubExact(r.amount)} ₽`}
                            </Txt>
                        </div>
                    </div>
                ))}
            </div>
            {rows.length > limit && (
                <Button variant="default" onClick={() => setLimit(limit + pageSize)}>
                    Show more receipts
                </Button>
            )}
        </>
    );
}
