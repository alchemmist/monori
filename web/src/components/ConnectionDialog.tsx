import {
    NEW_LOGIN,
    type ConnectionSummary,
    type ConnectionAccount,
    useConnectionForm,
} from "./useConnectionForm.js";
import { useConnectionActions } from "./useConnectionActions.js";
import { accountInputs } from "./AccountInputs.jsx";
import { resultBody } from "./SyncOutcome.jsx";
import { renderCode, CODE_RESEND, type SignIn } from "./SyncCode.jsx";
import { lazy, Suspense, type ReactNode } from "react";
import { Button, Radio } from "@mantine/core";
import { previewRequest } from "./syncPeriod.js";
import { FnsCaptcha, FnsCredentials, FnsSyncResult } from "./FnsSync.jsx";
import { SyncSchedule } from "./SyncSchedule.jsx";
import { SyncActivity, SyncRunProgress } from "./SyncRunProgress.jsx";
import { SyncPeriodPicker } from "./SyncPeriodPicker.jsx";
import { api } from "../api.js";
import { fmtDate } from "../format.js";
import Tab from "../ui/Tab.jsx";
import { FSelect, FTextInput } from "../ui/fields.jsx";
import Tag from "../ui/Tag.jsx";
import Txt from "../ui/Txt.jsx";

const BrowserPreview = lazy(() => import("./BrowserPreview.jsx"));

const STATUS_THEME: Record<string, string> = {
    connected: "success",
    awaiting_sms: "warning",
    error: "danger",
    disconnected: "unknown",
};

interface DialogFooter {
    apply: string;
    onApply: (() => void | Promise<void>) | null;
    applyProps: { loading?: boolean; disabled?: boolean };
}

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
    const form = useConnectionForm(account, connection);
    const actions = useConnectionActions(form, account, connection, onClose);
    const {
        isFns,
        liveAccount,
        connectors,
        bankKey,
        setBankKey,
        setLoginChoice,
        credentials,
        setCredentials,
        accountFields,
        setAccountFields,
        step,
        setStep,
        rememberPin,
        setRememberPin,
        code,
        setCode,
        reportedChallenge,
        setCodeMode,
        usePayCode,
        challenge,
        resendSeconds,
        busy,
        setBusy,
        result,
        error,
        setError,
        pendingLink,
        previewEpoch,
        connId,
        connector,
        bank,
        isYandexPay,
        isPin,
        isPhrase,
        masked,
        canRememberPin,
        isChoice,
        isCaptcha,
        isCodeChallenge,
        yandexCodeLength,
        captchaUrl,
        numericCode,
        codeComplete,
        existingLogins,
        payLogins,
        loginChoice,
        needsCredentials,
        credentialsComplete,
        accountComplete,
        readyConnector,
        source,
        scoped,
        calendar,
        target,
        archiveSync,
        setSelection,
        selection,
        range,
        preview,
        setPreview,
        needsPreview,
        previews,
        previewRequestKey,
        progress,
        activeRun,
        pollError,
        active,
        tracking,
    } = form;
    const {
        dispatch,
        stop,
        runSync,
        fnsCredentials,
        connect,
        confirmSms,
        refDirty,
        saveRef,
        unlink,
        disconnect,
        signIn,
        isCaptchaCheckbox,
        handleClose,
        gone,
    } = actions;
    if (gone) return null;

    let footer: DialogFooter = { apply: "Close", onApply: handleClose, applyProps: {} };
    let body: ReactNode = null;

    if (step === "done" && !result && !tracking) return null;
    resolveStep();

    const apply = footer.onApply;
    function previewIdentity() {
        const foreground = step === "syncing" || signIn?.background === false;
        const previewRun =
            foreground && previewRequestKey !== undefined
                ? `request:${previewRequestKey}`
                : signIn && !signIn.background
                  ? signIn.cancelRunId
                  : activeRun?.runId;
        return { previewRun };
    }
    const { previewRun } = previewIdentity();
    function credentialsForm() {
        return (
            <>
                <FSelect
                    label="Bank"
                    placeholder="Pick a bank"
                    value={bankKey}
                    onChange={(key) => {
                        setBankKey(key);
                        setLoginChoice(null);
                        setCredentials({});
                        setSelection(undefined);
                    }}
                    data={connectors.map((c) => ({
                        value: `${c.bank}/${c.kind}`,
                        label: c.label,
                    }))}
                />
                {connector && (
                    <Txt tone="secondary" caption>
                        Connects to {connector.label} in a headless browser and pulls your
                        operations. Automated access to your own account is a grey area under the
                        bank's terms — use it at your own risk. Credentials are unencrypted in this
                        browser on this server and used only by it to log in to the bank as you.
                    </Txt>
                )}
                {connector && existingLogins.length + payLogins.length > 0 && (
                    <FSelect
                        label="Bank login"
                        value={loginChoice}
                        onChange={setLoginChoice}
                        data={[
                            { value: NEW_LOGIN, label: "New login…" },
                            ...payLogins.map((c) => ({
                                value: `pay:${c.id}`,
                                label: `Use Yandex Pay login #${c.id}`,
                            })),
                            ...existingLogins.map((c) => ({
                                value: String(c.id),
                                label: `${connector.label} login #${c.id}`,
                            })),
                        ]}
                    />
                )}
                {connector != null &&
                    needsCredentials &&
                    connector.connectionParams.map((p) => (
                        <FTextInput
                            key={p.name}
                            label={p.label}
                            type={p.secret === true ? "password" : "text"}
                            value={credentials[p.name] ?? ""}
                            onChange={(e) =>
                                setCredentials((prev) => ({ ...prev, [p.name]: e.target.value }))
                            }
                        />
                    ))}
                {connector != null && accountInputs(connector, accountFields, setAccountFields)}
            </>
        );
    }
    function credentialsFooter(): DialogFooter {
        return {
            apply: "Connect & sync",
            onApply: connect,
            applyProps: {
                loading: busy,
                disabled:
                    range === null ||
                    connector == null ||
                    (needsCredentials && !credentialsComplete) ||
                    !accountComplete(connector),
            },
        };
    }
    function connectionDetails(connection: ConnectionSummary) {
        return (
            <>
                <div style={{ display: "flex", alignItems: "center", gap: 8 }}>
                    <Txt tone="secondary">Status</Txt>
                    <Tag
                        style={{ color: "inherit" }}
                        theme={STATUS_THEME[connection.status] ?? "unknown"}
                    >
                        {connection.status}
                    </Tag>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <Txt tone="secondary">Last sync</Txt>
                    <span className="num">
                        {connection.lastSync == null || connection.lastSync === ""
                            ? "never"
                            : fmtDate(connection.lastSync)}
                    </span>
                </div>
                {readyConnector != null
                    ? accountInputs(readyConnector, accountFields, setAccountFields)
                    : liveAccount?.bankRef != null &&
                      liveAccount.bankRef !== "" && (
                          <div style={{ display: "flex", justifyContent: "space-between" }}>
                              <Txt tone="secondary">Bank account</Txt>
                              <span className="num">{liveAccount.bankRef}</span>
                          </div>
                      )}
            </>
        );
    }
    function readyForm(connection: ConnectionSummary) {
        return (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
                {connectionDetails(connection)}
                {refDirty && (
                    <div>
                        <Button
                            variant="subtle"
                            size="s"
                            onClick={() => void saveRef()}
                            loading={busy}
                            disabled={!accountComplete(readyConnector)}
                        >
                            Save bank account
                        </Button>
                    </div>
                )}
                {needsPreview && refDirty && (
                    <Txt>Save the bank account before previewing dates.</Txt>
                )}
                {error && <div role="alert">{error}</div>}
                {connection.lastError != null && connection.lastError !== "" && (
                    <Txt tone="danger" caption>
                        {connection.lastError}
                    </Txt>
                )}
                <div style={{ display: "flex", gap: 8 }}>
                    {account && (
                        <Button
                            variant="subtle"
                            size="s"
                            onClick={() => void unlink()}
                            loading={busy}
                        >
                            Unlink account
                        </Button>
                    )}
                    <Button
                        variant="subtle"
                        data-tone="danger"
                        size="s"
                        onClick={() => void disconnect()}
                        loading={busy}
                    >
                        {isFns ? "Disconnect FNS" : "Disconnect bank"}
                    </Button>
                </div>
            </div>
        );
    }
    function readyFooter(connection: ConnectionSummary): DialogFooter {
        const request = previewRequest(range, calendar, refDirty);
        return needsPreview && !preview
            ? {
                  apply: "Preview dates",
                  onApply:
                      request &&
                      (async () => {
                          setError("");
                          setBusy(true);
                          try {
                              setPreview({
                                  timezone: request.timezone,
                                  rows: await api.previewSync(
                                      connection.id,
                                      request.period,
                                      ...target,
                                  ),
                              });
                          } catch (e) {
                              setError(String(e));
                          } finally {
                              setBusy(false);
                          }
                      }),
                  applyProps: {
                      loading: busy,
                      disabled: !accountComplete(readyConnector),
                  },
              }
            : {
                  apply: "Sync now",
                  onApply: async () => {
                      if (refDirty && !(await saveRef())) return;
                      await runSync(connection.id);
                  },
                  applyProps: {
                      loading: busy,
                      disabled:
                          range === null ||
                          (needsPreview && refDirty) ||
                          !accountComplete(readyConnector),
                  },
              };
    }
    function question(signIn: SignIn) {
        if (
            isYandexPay &&
            challenge?.kind === "code" &&
            challenge.codeLength === 4 &&
            challenge.canResend
        ) {
            body = (
                <div role="alert">
                    <Txt tone="danger">{challenge.prompt}</Txt>
                </div>
            );
            footer = {
                apply: "Resend SMS",
                onApply: () => confirmSms(signIn, CODE_RESEND),
                applyProps: { loading: busy },
            };
        } else if (isCaptchaCheckbox) {
            body = (
                <>
                    <Txt tone="secondary" caption>
                        {challenge?.prompt}
                    </Txt>
                    <FnsCaptcha
                        imageUrl={captchaUrl}
                        answer={(value) => {
                            if (!busy) void confirmSms(signIn, value);
                        }}
                    />
                </>
            );
        } else if (isChoice) {
            body = (
                <Radio.Group label={challenge?.prompt} value={code} onChange={setCode}>
                    {challenge?.accounts.map((name, index) => (
                        <Radio mt="sm" key={index} value={String(index + 1)} label={name} />
                    ))}
                </Radio.Group>
            );
            footer = {
                apply: "Continue",
                onApply: () => confirmSms(signIn),
                applyProps: { loading: busy, disabled: !codeComplete },
            };
        } else {
            body = renderCode(signIn, {
                isFns,
                challenge,
                isCaptcha,
                isCodeChallenge,
                masked,
                captchaUrl,
                error,
                isPhrase,
                isPin,
                yandexCodeLength,
                code,
                setError,
                setCode,
                numericCode,
                isYandexPay,
                reportedChallenge,
                usePayCode,
                setCodeMode,
                resendSeconds,
                busy,
                confirmSms,
                canRememberPin,
                rememberPin,
                setRememberPin,
            });
            footer = {
                apply: isPhrase ? "Continue" : "Confirm",
                onApply: () => confirmSms(signIn),
                applyProps: { loading: busy, disabled: !codeComplete },
            };
        }
    }
    function finishStep() {
        if (step === "done" && result) {
            body = isFns ? <FnsSyncResult result={result} /> : resultBody(result, scoped, account);
        } else {
            body = (
                <Txt tone="danger" caption>
                    {error}
                </Txt>
            );
            footer = {
                apply: "Retry",
                onApply: () => {
                    if (pendingLink !== null) return connect();
                    setError("");
                    return connId == null ? setStep("credentials") : runSync(connId);
                },
                applyProps: { loading: busy },
            };
        }
    }
    function beginStep() {
        if (tracking) {
            body = null;
            if (activeRun)
                footer = {
                    apply: "Stop sync",
                    onApply: () => stop(activeRun),
                    applyProps: { loading: busy },
                };
        } else if (step === "credentials" && isFns) {
            body = error ? (
                <div role="alert">{error}</div>
            ) : (
                <FnsCredentials value={credentials} onChange={setCredentials} />
            );
            footer = {
                apply: "Connect & sync",
                onApply: connect,
                applyProps: {
                    loading: busy,
                    disabled: !connector || !fnsCredentials || range === null,
                },
            };
        } else if (step === "credentials") {
            body = credentialsForm();
            footer = credentialsFooter();
        }
    }
    function resolveStep() {
        if (tracking || step === "credentials") {
            beginStep();
        } else if (step === "ready") {
            if (!connection) return;
            body = readyForm(connection);
            footer = readyFooter(connection);
        } else if (step === "syncing" || (signIn?.background === false && busy)) {
            body = (
                <div>
                    <Txt tone="secondary">Syncing…</Txt>
                    <SyncActivity />
                    <Txt tone="secondary" caption>
                        Collapse this tab to keep your sign-in open while you work.
                    </Txt>
                </div>
            );
            footer = { apply: "Close", onApply: onClose, applyProps: { disabled: true } };
        } else if (signIn) {
            question(signIn);
        } else finishStep();
    }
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
                footer={dialogActions()}
            >
                <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                    {syncStatus()}
                    {body}
                    {schedule()}
                    {periodHint()}
                    {periodPicker()}
                    {periodPreview()}
                    {browserPreview()}
                </div>
            </Tab>
        );
    }
}
