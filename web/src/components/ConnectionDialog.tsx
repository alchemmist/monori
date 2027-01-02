import {
    type ConnectionSummary,
    type ConnectionAccount,
    useConnectionForm,
} from "./useConnectionForm.js";
import { useConnectionActions } from "./useConnectionActions.js";
import { connectionStep } from "./connectionStep.jsx";
import { lazy, Suspense, useState } from "react";
import { FnsReceiptList } from "./FnsSync.jsx";
import { Button } from "@mantine/core";
import { SyncSchedule } from "./SyncSchedule.jsx";
import { SyncRunProgress } from "./SyncRunProgress.jsx";
import { SyncPeriodPicker } from "./SyncPeriodPicker.jsx";
import Tab from "../ui/Tab.jsx";
import Txt from "../ui/Txt.jsx";

const BrowserPreview = lazy(() => import("./BrowserPreview.jsx"));

export default function ConnectionDialog({
    account,
    connection,
    onClose,
}: {
    /** Only FnsSyncHost passes null: receipts span the user's accounts, even before sign-in. */
    account: ConnectionAccount | null;
    connection?: ConnectionSummary | null;
    onClose: () => void;
}) {
    const [reviewing, setReviewing] = useState(false);
    const form = useConnectionForm(account, connection);
    const actions = useConnectionActions(form, account, connection, onClose);
    const {
        isFns,
        step,
        busy,
        result,
        setError,
        previewEpoch,
        connId,
        bank,
        readyConnector,
        source,
        scoped,
        calendar,
        archiveSync,
        setSelection,
        selection,
        range,
        preview,
        setPreview,
        previews,
        progress,
        pollError,
        active,
        tracking,
    } = form;
    const { dispatch, refDirty, signIn, isCaptchaCheckbox, handleClose, gone } = actions;
    if (gone) return null;

    if (step === "done" && !result && !tracking) return null;
    const { footer, body, apply, previewRun } = connectionStep(
        form,
        actions,
        account,
        connection,
        onClose,
    );
    function syncStatus() {
        return (
            <>
                {progress && (step === "progress" || step === "ready") && (
                    <SyncRunProgress
                        run={progress}
                        busy={busy || (step === "ready" && !active && refDirty)}
                        onResume={() => {
                            void dispatch(progress.connectionId, { runId: progress.runId });
                        }}
                    />
                )}
                {pollError && step !== "error" && <div role="alert">{pollError}</div>}
            </>
        );
    }
    function schedule() {
        return (
            <>
                {step === "ready" && connection && readyConnector?.scheduleSync !== undefined && (
                    <SyncSchedule
                        key={`${connection.id}:${progress?.stage ?? "idle"}`}
                        id={connection.id}
                        available={readyConnector.scheduleSync}
                        receipts={isFns}
                        disabled={busy || refDirty || active}
                    />
                )}
            </>
        );
    }
    function periodHint() {
        return (
            <>
                {scoped && (step === "credentials" || step === "ready") && (
                    <Txt caption>
                        {source && !source.manualPeriods
                            ? "This server does not support account-specific sync."
                            : `Only ${account?.name} will sync.`}
                    </Txt>
                )}
            </>
        );
    }
    function periodPicker() {
        return (
            <>
                {!active && calendar && (step === "credentials" || step === "ready") && (
                    <SyncPeriodPicker
                        calendar={calendar}
                        selection={selection}
                        longHistory={
                            isFns || bank === "tbank" || bank === "yandex_pay" || bank === "split"
                        }
                        archiveSync={archiveSync}
                        verifiedRefresh={Boolean(readyConnector?.verifiedRefresh)}
                        onChange={(value) => {
                            setSelection(value);
                            setPreview(undefined);
                            setError("");
                        }}
                        disabled={busy}
                    />
                )}
            </>
        );
    }
    function periodPreview() {
        return (
            <>
                {!active && preview && step !== "done" && !refDirty && (
                    <div aria-live="polite">
                        <Txt block>
                            Preview ({preview.timezone}). Dates may change before sync starts.
                        </Txt>
                        {preview.rows.map(({ accountId, requested }) => (
                            <Txt block key={accountId}>
                                Source #{accountId}:{" "}
                                {requested
                                    ? `${requested.start} — ${requested.end}`
                                    : "Already covered — skipped"}
                            </Txt>
                        ))}
                    </div>
                )}
                {range?.kind === "custom" &&
                    step !== "credentials" &&
                    step !== "ready" &&
                    step !== "done" && (
                        <Txt caption>
                            Requested: {range.start} — {range.end}
                        </Txt>
                    )}
            </>
        );
    }
    function browserPreview() {
        return (
            <>
                {previews && connId != null && progress?.stage !== "cancelled" && (
                    <Suspense fallback={null}>
                        <BrowserPreview
                            key={`${connId}:${previewEpoch}`}
                            id={connId}
                            runId={previewRun}
                        />
                    </Suspense>
                )}
            </>
        );
    }
    function primaryAction() {
        const stop = active && tracking;
        return (
            <Button
                data-enter-submit={!stop || undefined}
                variant={stop ? "outline" : "filled"}
                data-tone={stop ? "danger" : undefined}
                loading={footer.applyProps.loading ?? false}
                disabled={!apply || footer.applyProps.disabled === true}
                onClick={apply ? () => void apply() : undefined}
            >
                {footer.apply}
            </Button>
        );
    }
    function dialogActions() {
        return (
            <div
                style={{
                    display: "flex",
                    gap: 8,
                    flexWrap: "wrap",
                    justifyContent: "flex-end",
                }}
            >
                <Button variant="subtle" onClick={handleClose}>
                    {active || signIn?.background === true ? "Close" : "Cancel"}
                </Button>
                {!isCaptchaCheckbox && primaryAction()}
            </div>
        );
    }
    return renderDialog();
    function renderDialog() {
        return (
            <Tab
                title={account === null ? "FNS receipts" : `Bank sync — ${account.name}`}
                strip={account === null ? "FNS receipts" : "Bank sync"}
                persistKey={account === null ? "fns-sync" : `bank-sync:${account.id}`}
                onClose={handleClose}
                footer={
                    reviewing ? (
                        <Button variant="default" onClick={() => setReviewing(false)}>
                            Back to sync
                        </Button>
                    ) : (
                        dialogActions()
                    )
                }
            >
                <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                    {reviewing ? (
                        <FnsReceiptList />
                    ) : (
                        <>
                            {isFns && (step === "ready" || step === "credentials") && (
                                <Button
                                    variant="default"
                                    disabled={busy}
                                    onClick={() => setReviewing(true)}
                                >
                                    Review unmatched receipts
                                </Button>
                            )}
                            {syncStatus()}
                            {body}
                            {schedule()}
                            {periodHint()}
                            {periodPicker()}
                            {periodPreview()}
                            {browserPreview()}
                        </>
                    )}
                </div>
            </Tab>
        );
    }
}
