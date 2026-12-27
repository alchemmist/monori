import { DockAction, RowAction } from "../TransactionDock.jsx";
import { SlidersVertical } from "@gravity-ui/icons";
import BankOperationLink from "../../components/BankOperationLink.jsx";
import {
    Receipt,
    ArrowUturnCcwLeft,
    Shuffle,
    Link,
    LinkSlash,
    Scissors,
    TrashBin,
    Check,
    CodeFork,
    CodeMerge,
    Eye,
    EyeSlash,
} from "@gravity-ui/icons";
import { isDemo } from "../../store.js";
import "../budget.css";
import "../transfers.css";
import type { Transaction } from "../../types.js";

import type { ControlsModel } from "./useTransactionControls.js";
import type { QueryResultModel } from "./useTransactionQuery.js";
import type { BulkSelectionModel } from "./useBulkSelection.js";
interface ActionState {
    createRule: ((ids: number[]) => void) | undefined;
    unmerge: () => Promise<void>;
    summaryRows: Transaction[];
    partialTransfer: boolean;
}
export function transactionActions(
    { createRule, unmerge, summaryRows, partialTransfer }: ActionState,
    controls: ControlsModel,
    queryResult: QueryResultModel,
    bulk: BulkSelectionModel,
) {
    const {
        unlinkRefund,
        openSplitTabs,
        notify,
        copied,
        setSelected,
        setMerging,
        setDeleting,
        setReceiptTx,
        setConverting,
        setRefunding,
        acctName,
    } = controls;
    const { items } = queryResult;
    const {
        selected,
        transferIds,
        bulkSelection,
        nativeSelection,
        chosen,
        single,
        canConvert,
        canMerge,
        canSplit,
        restore,
        mixedVisibility,
        hasHidden,
        changeVisibility,
        copyLink,
    } = bulk;
    function selectionActions(menu: boolean) {
        const Action = menu ? RowAction : DockAction;
        const ruleActions = () => (
            <>
                {createRule &&
                    !isDemo() &&
                    chosen.length === selected.size &&
                    chosen.length <= 32 &&
                    chosen.every(
                        (t) => t.description.trim().length > 0 && t.description.length <= 256,
                    ) && (
                        <Action
                            label="Create rule"
                            icon={SlidersVertical}
                            onClick={() => {
                                if (hasHidden) {
                                    notify({
                                        title: "Unhide or deselect hidden transactions before creating a rule",
                                    });
                                    return;
                                }
                                createRule(chosen.map((t) => t.id));
                            }}
                        />
                    )}
                {selected.size === 1 &&
                    summaryRows.map((tx) => (
                        <BankOperationLink
                            key={tx.id}
                            menu={menu}
                            url={tx.bankUrl}
                            account={tx.transferId != null ? acctName.get(tx.accountId) : undefined}
                        />
                    ))}
            </>
        );
        const linkActions = () => (
            <>
                {!isDemo() && selected.size === 1 && chosen.length === 1 && (
                    <Action
                        label="FNS receipt"
                        icon={Receipt}
                        onClick={() => setReceiptTx(chosen[0] ?? null)}
                    />
                )}
                {!isDemo() && (
                    <Action
                        label={copied ? "Transaction link copied" : "Copy transaction link"}
                        icon={copied ? Check : Link}
                        onClick={() => void copyLink()}
                    />
                )}
            </>
        );
        const visibilityAction = () =>
            transferIds.length === 0 &&
            !mixedVisibility && (
                <Action
                    label={`${restore ? "Unhide" : "Hide"} transaction${selected.size === 1 ? "" : "s"}`}
                    icon={restore ? Eye : EyeSlash}
                    onClick={changeVisibility}
                />
            );
        const splitActions = () => (
            <>
                {canSplit && (
                    <Action
                        label={
                            single
                                ? (single.splits?.length ?? 0) > 0
                                    ? "Edit split"
                                    : "Split transaction"
                                : "Split transactions"
                        }
                        tooltip={single ? undefined : "Open a split tab for each transaction"}
                        icon={Scissors}
                        onClick={() => {
                            if (openSplitTabs(bulkSelection?.ids ?? chosen.map((t) => t.id)))
                                setSelected(new Set());
                        }}
                    />
                )}
                {canConvert && single && (
                    <Action
                        label="Convert to transfer"
                        tooltip="Create a matching transfer entry"
                        icon={Shuffle}
                        onClick={() => setConverting(single)}
                    />
                )}
            </>
        );
        const refundActions = () =>
            single &&
            (!isDemo() || (single.splits?.length ?? 0) === 0) &&
            single.amount > 0 && (
                <>
                    <Action
                        label={single.refundOfId != null ? "Change refund link" : "Mark as refund"}
                        icon={ArrowUturnCcwLeft}
                        onClick={() => setRefunding(single)}
                    />
                    {single.refundOfId != null && (
                        <Action
                            label="Unlink refund"
                            icon={LinkSlash}
                            onClick={() =>
                                void unlinkRefund(single.id).catch((error: unknown) =>
                                    notify({
                                        title: "Failed to unlink refund",
                                        theme: "danger",
                                        content: String(error),
                                    }),
                                )
                            }
                        />
                    )}
                </>
            );
        const transferActions = () => (
            <>
                {transferIds.length === selected.size && (
                    <Action
                        label="Unmerge"
                        tooltip="Separate transfers into individual transactions"
                        icon={CodeFork}
                        onClick={() => void unmerge()}
                    />
                )}
                {canMerge && (
                    <Action
                        label="Merge as transfer"
                        icon={CodeMerge}
                        onClick={() => setMerging(true)}
                    />
                )}
                <Action
                    label={
                        transferIds.length === 1 && selected.size === 1
                            ? "Delete both transactions"
                            : selected.size === 1
                              ? "Delete transaction"
                              : "Delete transactions"
                    }
                    icon={TrashBin}
                    danger
                    onClick={() => {
                        const legs =
                            nativeSelection?.filter((t) => t.transferId != null) ??
                            items.flatMap((item) =>
                                item.kind === "transfer" && selected.has(item.transferId)
                                    ? [item.out, item.in]
                                    : [],
                            );
                        setDeleting(bulkSelection?.read() ?? [...chosen, ...legs]);
                    }}
                />
            </>
        );

        return (
            <>
                {ruleActions()}
                {linkActions()}
                {!partialTransfer && (
                    <>
                        {visibilityAction()}
                        {splitActions()}
                        {refundActions()}
                        {transferActions()}
                    </>
                )}
            </>
        );
    }

    return selectionActions;
}
