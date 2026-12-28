import { historyIncomplete } from "../engine/kernel.js";
import { useMemo, useRef, useState } from "react";
import { Button } from "@mantine/core";
import { api, ApiConflict } from "../api.js";
import { readStatementFile } from "../importFile.js";
import { refundMerchantKeys, reserveRefunds } from "../engine/refunds.js";
import { useStore } from "../store.js";
import { money, rubExact, fmtDate } from "../format.js";
import InlineSelect from "../ui/InlineSelect.jsx";
import Tab from "../ui/Tab.jsx";
import Tag from "../ui/Tag.jsx";
import Txt from "../ui/Txt.jsx";
import "./ImportPanel.css";
import type { ImportRow, Transaction } from "../types.js";

/* A statement is reviewed in a wide tab, rather than a dialog, because a
 * mixed-card CSV needs several decisions at once. The tab can be collapsed to
 * create an account or inspect the ledger without throwing the import away. */
export default function ImportPanel({ onClose }: { onClose: () => void }) {
    const { snapshot, commitImport, notify } = useStore();
    if (!snapshot) throw new Error("Import requires a loaded snapshot");
    const accounts = snapshot.accounts.filter((a) => !a.archived);
    const categories = snapshot.categories.filter((c) => !c.archived);
    const purchasesByMerchant = useMemo(() => {
        const purchases = new Map<string, typeof snapshot.transactions>();
        if (historyIncomplete(snapshot)) return purchases;
        const candidates = snapshot.transactions.filter(
            (t) => t.transferId == null && (t.splits?.length ?? 0) === 0,
        );
        const keys = refundMerchantKeys(candidates.map((t) => t.description));
        for (const [index, transaction] of candidates.entries()) {
            const merchant = keys[index]!;
            if (merchant === "") continue;
            const rows = purchases.get(merchant) ?? [];
            rows.push(transaction);
            purchases.set(merchant, rows);
        }
        return purchases;
    }, [snapshot]);
    const fileRef = useRef<HTMLInputElement>(null);
    const [fileName, setFileName] = useState("");
    const [rows, setRows] = useState<ImportRow[] | null>(null);
    const [errors, setErrors] = useState<Array<{ line: number; error: string }>>([]);
    const [busy, setBusy] = useState(false);
    const [review, setReview] = useState<"ready" | "checking" | "stale">("ready");
    const reviewEpoch = useRef(0);
    const previewEpoch = useRef(0);
    const refundHints = useMemo(() => {
        if (!rows) return [];
        const purchases = new Map<number | null, Transaction>(
            [...purchasesByMerchant.values()].flat().map((t) => [t.id, t]),
        );
        const currencies = new Map(snapshot.accounts.map((a) => [a.id, a.currency]));
        const keys = refundMerchantKeys(rows.map((row) => row.description));
        const requests = rows.map((row, index): [number, number[]] => {
            if (row.duplicate === true) return [row.amount, []];
            const candidates = purchasesByMerchant.get(keys[index]!) ?? [];
            return [
                row.amount,
                candidates
                    .filter(
                        (t) =>
                            t.date <= row.date &&
                            (row.accountId == null ||
                                currencies.get(t.accountId) === currencies.get(row.accountId)),
                    )
                    .map((t) => t.id),
            ];
        });
        const plan = reserveRefunds(snapshot.transactions, requests);
        return plan.targets.map((id) => purchases.get(id));
    }, [purchasesByMerchant, rows, snapshot.transactions, snapshot.accounts]);

    const accountOptions = (currency?: string) =>
        accounts
            .filter((a) => (currency ?? "") === "" || currency === a.currency.toUpperCase())
            .map((a) => ({ value: String(a.id), label: a.name }));
    const currencies = new Set(rows?.map((row) => row.currency).filter(Boolean));
    const categoryOptionsFor = (amount: number) => [
        { value: "", label: "Uncategorized" },
        ...categories
            .filter((c) => {
                const kind = snapshot.groups.find((g) => g.id === c.groupId)?.kind;
                if (kind === "goal") return amount < 0;
                return (amount >= 0 && kind === "income") || (amount <= 0 && kind === "expense");
            })
            .map((c) => ({ value: String(c.id), label: c.name })),
    ];
    function classifyRows() {
        const unassigned = rows?.filter((r) => r.accountId == null).length ?? 0;
        const fresh = rows?.filter((r) => r.duplicate !== true).length ?? 0;

        return { unassigned, fresh };
    }

    const { unassigned, fresh } = classifyRows();
    const currencyByAccount = new Map(accounts.map((account) => [account.id, account.currency]));
    const currencyConflict =
        rows?.some(
            (row) =>
                row.currency === "" ||
                (row.accountId != null &&
                    row.currency !== undefined &&
                    currencyByAccount.get(row.accountId) !== row.currency),
        ) === true;
    const allAssigned = Boolean(rows?.length) && unassigned === 0 && !currencyConflict;

    const pickFile = async (file?: File) => {
        if (file == null) return;
        const epoch = ++previewEpoch.current;
        setBusy(true);
        let title = "Could not read the file";
        try {
            const decoded = await readStatementFile(file);
            if (epoch !== previewEpoch.current) return;
            title = "Preview failed";
            const preview = await api.importPreview(decoded);
            if (epoch !== previewEpoch.current) return;
            reviewEpoch.current++;
            setReview("ready");
            setFileName(file.name);
            setRows(preview.rows);
            setErrors(preview.errors);
        } catch (e) {
            if (epoch === previewEpoch.current)
                notify({ title, theme: "danger", content: String(e) });
        } finally {
            if (epoch === previewEpoch.current) {
                setBusy(false);
                if (fileRef.current) fileRef.current.value = "";
            }
        }
    };

    const changeRow = (index: number, patch: Partial<ImportRow>) =>
        setRows(
            (current) =>
                current?.map((row, i) => (i === index ? { ...row, ...patch } : row)) ?? null,
        );

    const refreshPreview = async (nextRows: ImportRow[]) => {
        const epoch = ++reviewEpoch.current;
        setReview("checking");
        try {
            const { duplicates, predictions } = await api.importDuplicates(nextRows);
            if (epoch !== reviewEpoch.current) return;
            if (duplicates.length !== nextRows.length || predictions.length !== nextRows.length) {
                throw new Error("Incomplete import preview");
            }
            setRows(
                (current) =>
                    current?.map((row, index) => {
                        const prediction = predictions[index]!;
                        return {
                            ...row,
                            duplicate: duplicates[index]!,
                            predictedCategoryId: prediction.categoryId,
                            ...(row.categoryManual === true ? {} : prediction),
                        };
                    }) ?? null,
            );
            setReview("ready");
        } catch (e) {
            if (epoch !== reviewEpoch.current) return;
            setReview("stale");
            notify({ title: "Could not refresh preview", theme: "danger", content: String(e) });
        }
    };

    const changeAccount = (index: number | "all", value: string | null) => {
        if (!rows) return;
        const nextRows = rows.map((row, i) =>
            index === "all" || i === index
                ? { ...row, accountId: value == null || value === "" ? null : Number(value) }
                : row,
        );
        setRows(nextRows.map((row) => ({ ...row, duplicate: false })));
        void refreshPreview(nextRows);
    };

    const commit = async () => {
        if (busy || !allAssigned || review !== "ready" || !rows) return;
        setBusy(true);
        try {
            const { inserted } = await commitImport(rows);
            notify({ title: `Imported ${inserted} transactions`, theme: "success" });
            onClose();
        } catch (e) {
            if (e instanceof ApiConflict) setReview("stale");
            notify({ title: "Import failed", theme: "danger", content: String(e) });
        } finally {
            setBusy(false);
        }
    };

    function renderActions() {
        return (
            <>
                <Button size="l" variant="subtle" onClick={onClose}>
                    Cancel
                </Button>
                <Button
                    size="l"
                    variant="filled"
                    loading={busy && !!rows}
                    disabled={!allAssigned || review !== "ready"}
                    onClick={() => void commit()}
                >
                    Import {fresh}
                </Button>
            </>
        );
    }

    const footer = renderActions();

    function renderAssignment(entries: NonNullable<typeof rows>) {
        return (
            <div
                style={{
                    display: "flex",
                    gap: 8,
                    alignItems: "center",
                    flexWrap: "wrap",
                    marginBottom: 12,
                }}
            >
                {entries.length > 1 && currencies.size <= 1 && (
                    <InlineSelect
                        searchable
                        disabled={busy}
                        value={null}
                        placeholder="Set account for all rows"
                        data={accountOptions([...currencies][0])}
                        onChange={(value) => changeAccount("all", value)}
                    />
                )}
                {review === "ready" && (
                    <>
                        <Tag theme="success">{fresh} new</Tag>
                        <Tag theme="warning">{entries.length - fresh} duplicates skipped</Tag>
                    </>
                )}
                {review === "checking" && <Tag theme="info">Refreshing preview</Tag>}
                {review === "stale" && (
                    <Button variant="default" onClick={() => void refreshPreview(entries)}>
                        Refresh preview
                    </Button>
                )}
                {currencyConflict && (
                    <Tag theme="danger">Check missing or mismatched statement currencies</Tag>
                )}
                {unassigned > 0 && <Tag theme="danger">{unassigned} need an account</Tag>}
                {errors.length > 0 && <Tag theme="danger">{errors.length} unparsed lines</Tag>}
                {unassigned > 0 && (
                    <Txt tone="warning" caption>
                        Choose an account for every unassigned row before importing. Only accounts
                        with a matching currency are shown.
                    </Txt>
                )}
            </div>
        );
    }
    return (
        <Tab
            title="Import bank statement"
            strip="Import"
            width={86}
            persistKey="statement-import"
            onClose={onClose}
            footer={footer}
        >
            <input
                ref={fileRef}
                type="file"
                accept=".csv,text/csv"
                style={{ display: "none" }}
                onChange={(e) => void pickFile(e.target.files?.[0])}
            />
            <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "wrap" }}>
                <Button
                    variant="default"
                    disabled={busy}
                    loading={busy && !rows}
                    onClick={() => fileRef.current?.click()}
                >
                    {fileName ? "Choose another CSV" : "Upload bank CSV"}
                </Button>
                {fileName && <Txt tone="secondary">{fileName}</Txt>}
                <Txt tone="secondary" caption>
                    UTF-8 or windows-1251
                </Txt>
            </div>

            {!rows ? (
                <div className="import-preview" style={{ marginTop: 16 }}>
                    <Txt tone="secondary" block>
                        Upload a bank CSV. Transactions are matched to accounts by the card tails
                        configured on each account.
                    </Txt>
                </div>
            ) : (
                <div className="import-preview" style={{ marginTop: 16 }}>
                    {renderAssignment(rows)}
                    <div className="import-preview__table">
                        <table className="budget-grid import-grid">
                            <colgroup>
                                <col className="import-col-date" />
                                <col className="import-col-description" />
                                <col className="import-col-amount" />
                                <col className="import-col-card" />
                                <col className="import-col-account" />
                                <col className="import-col-category" />
                            </colgroup>
                            <thead>
                                <tr>
                                    <th style={{ textAlign: "left" }}>Date</th>
                                    <th
                                        className="import-description-head"
                                        style={{ textAlign: "left" }}
                                    >
                                        Description
                                    </th>
                                    <th>Amount</th>
                                    <th className="import-card" style={{ textAlign: "left" }}>
                                        Card
                                    </th>
                                    <th style={{ textAlign: "left" }}>Account</th>
                                    <th className="import-category" style={{ textAlign: "left" }}>
                                        Category
                                    </th>
                                </tr>
                            </thead>
                            <tbody>
                                {rows.map((row, index) => {
                                    const refundHint = refundHints[index];
                                    function renderComment() {
                                        return (
                                            (row.comment ?? "") !== "" &&
                                            review === "ready" && (
                                                <div className="import-comment">
                                                    <Txt tone="secondary" caption>
                                                        Comment: {row.comment}
                                                    </Txt>
                                                </div>
                                            )
                                        );
                                    }
                                    function renderMoneyAndCard() {
                                        return (
                                            <>
                                                <td>
                                                    <span
                                                        className={`money num ${row.amount > 0 ? "money_pos" : ""}`}
                                                    >
                                                        {(row.currency ?? "") !== ""
                                                            ? `${rubExact(row.amount)} ${row.currency}`
                                                            : money(row.amount)}
                                                    </span>
                                                </td>
                                                <td
                                                    className="num import-card"
                                                    style={{ textAlign: "left" }}
                                                >
                                                    {row.card == null || row.card === ""
                                                        ? "—"
                                                        : row.card}
                                                </td>
                                            </>
                                        );
                                    }
                                    return (
                                        <tr
                                            key={index}
                                            style={{ opacity: row.duplicate === true ? 0.48 : 1 }}
                                        >
                                            <td
                                                className="num import-date"
                                                style={{ textAlign: "left" }}
                                            >
                                                <span className="import-date__full">
                                                    {fmtDate(row.date)}
                                                </span>
                                                <span className="import-date__short">
                                                    {fmtDate(row.date).slice(0, 5)}
                                                </span>
                                            </td>
                                            <td
                                                style={{
                                                    textAlign: "left",
                                                    overflow: "hidden",
                                                    textOverflow: "ellipsis",
                                                }}
                                                title={row.description}
                                            >
                                                {row.description}
                                                {refundHint && (
                                                    <Txt tone="secondary" caption block>
                                                        looks like a refund of{" "}
                                                        {refundHint.description}
                                                    </Txt>
                                                )}
                                            </td>
                                            {renderMoneyAndCard()}
                                            <td style={{ textAlign: "left" }}>
                                                <InlineSelect
                                                    small
                                                    searchable
                                                    fullWidth
                                                    value={row.accountId?.toString() ?? null}
                                                    onChange={(value) =>
                                                        changeAccount(index, value)
                                                    }
                                                    disabled={busy}
                                                    data={accountOptions(row.currency)}
                                                    placeholder="Choose account"
                                                />
                                            </td>
                                            <td
                                                className="import-category"
                                                style={{ textAlign: "left" }}
                                            >
                                                <InlineSelect
                                                    small
                                                    searchable
                                                    fullWidth
                                                    value={
                                                        row.categoryId == null
                                                            ? ""
                                                            : String(row.categoryId)
                                                    }
                                                    disabled={busy || review !== "ready"}
                                                    onChange={(value) =>
                                                        changeRow(index, {
                                                            categoryManual: true,
                                                            comment: "",
                                                            categoryId: value
                                                                ? Number(value)
                                                                : null,
                                                        })
                                                    }
                                                    data={categoryOptionsFor(row.amount)}
                                                />
                                                {renderComment()}
                                            </td>
                                        </tr>
                                    );
                                })}
                            </tbody>
                        </table>
                    </div>
                    {errors.length > 0 && (
                        <div style={{ marginTop: 12 }}>
                            {errors.slice(0, 5).map((e, i) => (
                                <Txt key={i} tone="danger" caption block>
                                    line {e.line}: {e.error}
                                </Txt>
                            ))}
                        </div>
                    )}
                </div>
            )}
        </Tab>
    );
}
