import { useEffect, useState, type ReactNode } from "react";
import { Button, Radio } from "@mantine/core";
import { useStore } from "../store.js";
import { standard, selectedRange } from "./syncPeriod.js";
import { RUN_CHANGED, useSyncProgress } from "./useSyncProgress.js";
import { SyncSchedule } from "./SyncSchedule.jsx";
import { SyncRunProgress } from "./SyncRunProgress.jsx";
import { SyncPeriodPicker } from "./SyncPeriodPicker.jsx";
import { api } from "../api.js";
import { fmtDate } from "../format.js";
import AppDialog from "../ui/AppDialog.jsx";
import { FSelect, FTextInput } from "../ui/fields.jsx";
import Tag from "../ui/Tag.jsx";
import Txt from "../ui/Txt.jsx";
import type {
    Account,
    AvailableConnector,
    Connection,
    Id,
    SyncChallenge,
    SyncResult,
    SyncCommand,
} from "../types.js";

const STATUS_THEME: Record<string, string> = {
    connected: "success",
    awaiting_sms: "warning",
    error: "danger",
    disconnected: "unknown",
};

const NEW_LOGIN = "new";
const CAPTCHA_REFRESH = "__refresh_captcha__";
const CODE_RESEND = "__resend_yandex_code__";
const RESEND_DELAY_SECONDS = 60;

const formatYandexCode = (value: string, length: number) => {
    const digits = value.replace(/\D/g, "").slice(0, length);
    return length === 6 && digits.length > 3 ? `${digits.slice(0, 3)}-${digits.slice(3)}` : digits;
};

const formatCountdown = (seconds: number) =>
    `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;

type DialogStep = "credentials" | "ready" | "syncing" | "progress" | "sms" | "done" | "error";
interface DialogFooter {
    apply: string;
    onApply: () => void | Promise<void>;
    applyProps: { loading?: boolean; disabled?: boolean };
}

type ConnectionAccount = Pick<Account, "id" | "name"> & Partial<Pick<Account, "bankRef">>;
type ConnectionSummary = Pick<Connection, "id" | "bank" | "kind" | "status" | "lastSync"> &
    Partial<Pick<Connection, "lastError">>;

export default function ConnectionDialog({
    account,
    connection,
    onClose,
}: {
    account: ConnectionAccount;
    connection?: ConnectionSummary | null;
    onClose: () => void;
}) {
    const {
        createConnection,
        syncConnection,
        backgroundSync,
        submitConnectionSms,
        cancelConnectionSync,
        deleteConnection,
        patchAccount,
        notify,
    } = useStore();
    const connections = useStore((s) => s.snapshot?.connections ?? []);
    // the `account` prop is captured when the dialog opens; read the live row
    // from the store so a saved bankRef resets the dirty check without a reopen
    const liveAccount =
        useStore((s) => s.snapshot?.accounts.find((a) => a.id === account.id)) ?? account;
    const [connectors, setConnectors] = useState<AvailableConnector[]>([]);
    const [bankKey, setBankKey] = useState<string | null>(null);
    const [loginChoice, setLoginChoice] = useState(NEW_LOGIN);
    const [credentials, setCredentials] = useState<Record<string, string>>({});
    const [accountFields, setAccountFields] = useState<Record<string, string>>({
        account: account.bankRef == null || account.bankRef === "" ? "" : account.bankRef,
    });
    const [step, setStep] = useState<DialogStep>(connection == null ? "credentials" : "ready");
    const [code, setCode] = useState("");
    const [challenge, setChallenge] = useState<SyncChallenge | null>(null);
    const [resendSeconds, setResendSeconds] = useState(0);
    const [busy, setBusy] = useState(false);
    const [result, setResult] = useState<SyncResult | null>(null);
    const [error, setError] = useState("");
    const [connId, setConnId] = useState<Id | null>(connection?.id ?? null);

    useEffect(() => {
        api.connectionsAvailable()
            .then((list) => {
                setConnectors(list);
                if (list.length === 1) setBankKey(`${list[0]!.bank}/${list[0]!.kind}`);
            })
            .catch((e) =>
                notify({ title: "Failed to load banks", theme: "danger", content: String(e) }),
            );
    }, [notify]);

    useEffect(() => {
        if (resendSeconds === 0) return;
        const timer = window.setTimeout(() => setResendSeconds(resendSeconds - 1), 1000);
        return () => window.clearTimeout(timer);
    }, [resendSeconds]);

    const connector = connectors.find((c) => `${c.bank}/${c.kind}` === bankKey) ?? null;
    const isYandexPay = (connection?.bank ?? connector?.bank) === "yandex_pay";
    const isPin = challenge?.kind === "pin";
    const isAccount = challenge?.kind === "account";
    const isCaptcha = challenge?.kind === "captcha";
    const isCodeChallenge = challenge?.kind === "code";
    const yandexCodeLength = challenge?.codeLength ?? 6;
    const captchaUrl = challenge?.imageUrl ?? "";
    const numericCode = isYandexPay && !isCaptcha && !isAccount;
    const submittedCode = numericCode ? code.replace(/\D/g, "") : code.trim();
    const codeComplete = numericCode
        ? submittedCode.length === yandexCodeLength
        : submittedCode !== "";
    const existingLogins =
        connector != null
            ? connections.filter((c) => c.bank === connector.bank && c.kind === connector.kind)
            : [];
    const needsCredentials = loginChoice === NEW_LOGIN;
    const credentialsComplete =
        connector != null &&
        connector.connectionParams.every(
            (p) => !p.required || String(credentials[p.name] ?? "").trim() !== "",
        );
    const accountComplete = (c: AvailableConnector | null) =>
        c == null ||
        c.accountParams.every(
            (p) => !p.required || String(accountFields[p.name] ?? "").trim() !== "",
        );

    // the connector of an existing connection (the credentials-step `connector`
    // is keyed on the bank picker, which is untouched in the ready step)
    const readyConnector =
        connection != null
            ? (connectors.find((c) => c.bank === connection.bank && c.kind === connection.kind) ??
              null)
            : null;
    const source = connection == null ? connector : readyConnector;
    const calendar = source?.manualPeriods;
    const archiveSync = source?.archiveSync === true;
    const [selection, setSelection] = useState(standard);
    const range = selectedRange(calendar, selection, archiveSync);
    const [preview, setPreview] = useState<Awaited<ReturnType<typeof api.previewSync>>>();
    const needsPreview = selection.choice === "incremental" || selection.choice === "next_gap";
    const [requestKey] = useState(() =>
        typeof crypto.randomUUID === "function" ? crypto.randomUUID() : undefined,
    );
    const [challengeId, setChallengeId] = useState<string>();

    const background = source?.backgroundSync === true;
    const { progress, setProgress, active, pollError, setPollError } = useSyncProgress(
        background && !busy && (step === "ready" || step === "progress") ? connId : null,
    );
    const tracking = step === "progress" || (step === "ready" && active);
    const showResult = (res: SyncResult) => {
        setCode("");
        setChallengeId(res.challengeId);
        if (res.status === "awaiting_sms") {
            setChallenge(res.challenge ?? null);
            setResendSeconds(res.challenge?.canResend === true ? RESEND_DELAY_SECONDS : 0);
            setStep("sms");
        } else {
            setResult(res);
            setStep("done");
        }
    };
    const discardDraft = () => {
        setSelection(standard);
        setPreview(undefined);
    };
    const dispatch = async (id: Id, command: SyncCommand) => {
        setBusy(true);
        if ("runId" in command && step === "ready") discardDraft();
        setError("");
        setPollError("");
        setCode("");
        try {
            const res = await backgroundSync(id, command);
            if ("runId" in res) {
                setProgress(res);
                setStep("progress");
                return;
            }
            showResult(res);
        } catch (e) {
            setPollError(String(e));
            setStep(progress && !("period" in command) ? "progress" : "error");
            setError(String(e));
        } finally {
            setBusy(false);
        }
    };

    const stop = async () => {
        if (!progress || connId == null) return;
        if (step === "ready") discardDraft();
        setBusy(true);
        try {
            await cancelConnectionSync(connId, progress.runId);
            const latest = await api.syncProgress(connId);
            if (latest?.runId === progress.runId) {
                setProgress(latest);
                setPollError("");
            } else {
                setPollError(RUN_CHANGED);
            }
            setStep("progress");
        } catch (e) {
            setPollError(String(e));
        } finally {
            setBusy(false);
        }
    };

    const runSync = async (id: Id) => {
        if (background && range) {
            setProgress(undefined);
            return dispatch(id, { period: range, key: requestKey });
        }
        setError("");
        setStep("syncing");
        try {
            if (range === null) throw new Error("Invalid sync period");
            const res = range
                ? await syncConnection(id, range, requestKey)
                : await syncConnection(id);
            showResult(res);
        } catch (e) {
            setError(String(e));
            setStep("error");
        } finally {
            setBusy(false);
        }
    };

    const connect = async () => {
        if (!connector) return;
        setBusy(true);
        setError("");
        try {
            let id: Id;
            if (needsCredentials) {
                const conn = await createConnection({
                    bank: connector.bank,
                    kind: connector.kind,
                    credentials: Object.fromEntries(
                        connector.connectionParams.map((p) => [
                            p.name,
                            String(credentials[p.name] ?? "").trim(),
                        ]),
                    ),
                });
                id = conn.id;
            } else {
                id = Number(loginChoice);
            }
            setConnId(id);
            const ref = (accountFields["account"] ?? "").trim();
            await patchAccount(account.id, { connectionId: id, bankRef: ref });
            await runSync(id);
        } catch (e) {
            setError(String(e));
            setStep("error");
            setBusy(false);
        }
    };

    const confirmSms = async (overrideCode?: string) => {
        const value = overrideCode ?? submittedCode;
        if (background && challengeId !== undefined && connId != null)
            return dispatch(connId, { challengeId, code: value });
        setError("");
        setStep("syncing");
        try {
            const res =
                challengeId === undefined
                    ? await submitConnectionSms(connId!, value)
                    : await submitConnectionSms(connId!, value, challengeId);
            setChallengeId(res.challengeId);
            if (res.status === "awaiting_sms") {
                setCode("");
                const nextChallenge = res.challenge ?? null;
                setChallenge(nextChallenge);
                setResendSeconds(nextChallenge?.canResend === true ? RESEND_DELAY_SECONDS : 0);
                setError(
                    nextChallenge?.kind === "captcha"
                        ? overrideCode === CAPTCHA_REFRESH
                            ? "A new CAPTCHA is shown."
                            : "Yandex issued a new CAPTCHA. This can also happen when automated login is challenged."
                        : nextChallenge != null
                          ? ""
                          : res.message == null || res.message === ""
                            ? "The bank rejected the code — try again."
                            : res.message,
                );
                setStep("sms");
            } else {
                setResult(res);
                setStep("done");
            }
        } catch (e) {
            setError(String(e));
            setStep("error");
        } finally {
            setBusy(false);
        }
    };

    const refDirty =
        String(accountFields["account"] ?? "").trim() !==
        (liveAccount.bankRef == null ? "" : liveAccount.bankRef);

    const saveRef = async () => {
        setBusy(true);
        try {
            setPreview(undefined);
            setError("");
            await patchAccount(account.id, {
                bankRef: String(accountFields["account"] ?? "").trim(),
            });
            return true;
        } catch (e) {
            notify({ title: "Failed to save bank account", theme: "danger", content: String(e) });
            return false;
        } finally {
            setBusy(false);
        }
    };

    const unlink = async () => {
        setBusy(true);
        try {
            await patchAccount(account.id, { connectionId: 0 });
            notify({ title: "Account unlinked", theme: "info" });
            onClose();
        } catch (e) {
            notify({ title: "Failed to unlink", theme: "danger", content: String(e) });
            setBusy(false);
        }
    };

    const disconnect = async () => {
        if (connection == null) return;
        setBusy(true);
        try {
            await deleteConnection(connection.id);
            notify({ title: "Bank disconnected", theme: "info" });
            onClose();
        } catch (e) {
            notify({ title: "Failed to disconnect", theme: "danger", content: String(e) });
            setBusy(false);
        }
    };

    // Background questions survive closing; legacy logins must release the browser.
    const parkedQuestion = step === "sms" && background && challengeId !== undefined;
    const handleClose = () => {
        if (step === "sms" && connId != null && !parkedQuestion) {
            cancelConnectionSync(connId).catch(() => {});
        }
        onClose();
    };

    // unlink/disconnect refresh the snapshot before onClose runs, so the
    // connection prop can vanish while the dialog is still mounted — render
    // nothing instead of crashing on connection.status, and actively close so
    // the parent's dialog state is cleared even when the connection vanished
    // for an external reason (another tab's sync, a background refresh)
    const gone = step === "ready" && connection == null;
    useEffect(() => {
        if (gone) onClose();
    }, [gone, onClose]);
    if (gone) return null;

    let footer: DialogFooter = { apply: "Close", onApply: handleClose, applyProps: {} };
    let body: ReactNode = null;

    if (tracking) {
        body = null;
        if (active) footer = { apply: "Stop sync", onApply: stop, applyProps: { loading: busy } };
    } else if (step === "credentials") {
        body = (
            <>
                <FSelect
                    label="Bank"
                    placeholder="Pick a bank"
                    value={bankKey}
                    onChange={(key) => {
                        setBankKey(key);
                        setSelection(standard);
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
                        bank's terms — use it at your own risk. Credentials are stored encrypted on
                        this server and used only by it to log in to the bank as you.
                    </Txt>
                )}
                {connector && existingLogins.length > 0 && (
                    <FSelect
                        label="Bank login"
                        value={loginChoice}
                        onChange={setLoginChoice}
                        data={[
                            { value: NEW_LOGIN, label: "New login…" },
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
                {connector != null &&
                    connector.accountParams.map((p) => (
                        <FTextInput
                            key={p.name}
                            label={p.label}
                            placeholder={p.help}
                            title={p.help}
                            value={accountFields[p.name] ?? ""}
                            onChange={(e) =>
                                setAccountFields((prev) => ({
                                    ...prev,
                                    [p.name]: e.target.value,
                                }))
                            }
                        />
                    ))}
            </>
        );
        footer = {
            apply: "Connect & sync",
            onApply: connect,
            applyProps: {
                loading: busy,
                disabled:
                    connector == null ||
                    (needsCredentials && !credentialsComplete) ||
                    !accountComplete(connector),
            },
        };
    } else if (step === "ready") {
        if (connection == null) return null;
        body = (
            <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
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
                    ? readyConnector.accountParams.map((p) => (
                          <FTextInput
                              key={p.name}
                              label={p.label}
                              placeholder={p.help}
                              title={p.help}
                              value={accountFields[p.name] ?? ""}
                              onChange={(e) =>
                                  setAccountFields((prev) => ({
                                      ...prev,
                                      [p.name]: e.target.value,
                                  }))
                              }
                          />
                      ))
                    : liveAccount.bankRef != null &&
                      liveAccount.bankRef !== "" && (
                          <div style={{ display: "flex", justifyContent: "space-between" }}>
                              <Txt tone="secondary">Bank account</Txt>
                              <span className="num">{liveAccount.bankRef}</span>
                          </div>
                      )}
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
                {connection.lastError != null && connection.lastError !== "" && (
                    <Txt tone="danger" caption>
                        {connection.lastError}
                    </Txt>
                )}
                <div style={{ display: "flex", gap: 8 }}>
                    <Button variant="subtle" size="s" onClick={() => void unlink()} loading={busy}>
                        Unlink account
                    </Button>
                    <Button
                        variant="subtle"
                        data-tone="danger"
                        size="s"
                        onClick={() => void disconnect()}
                        loading={busy}
                    >
                        Disconnect bank
                    </Button>
                </div>
            </div>
        );
        footer =
            needsPreview && !preview
                ? {
                      apply: "Preview dates",
                      onApply: async () => {
                          if (refDirty || !range) return;
                          setError("");
                          setBusy(true);
                          try {
                              setPreview(await api.previewSync(connection.id, range));
                          } catch (e) {
                              setError(String(e));
                          } finally {
                              setBusy(false);
                          }
                      },
                      applyProps: {
                          loading: busy,
                          disabled: refDirty || !accountComplete(readyConnector),
                      },
                  }
                : {
                      apply: "Sync now",
                      onApply: async () => {
                          if (refDirty && !(await saveRef())) return;
                          await runSync(connection.id);
                      },
                      applyProps: { loading: busy, disabled: !accountComplete(readyConnector) },
                  };
    } else if (step === "sms" && isAccount) {
        body = (
            <Radio.Group label={challenge.prompt} value={code} onChange={setCode}>
                {challenge.accounts.map((name, index) => (
                    <Radio mt="sm" key={index} value={String(index + 1)} label={name} />
                ))}
            </Radio.Group>
        );
        footer = {
            apply: "Continue",
            onApply: () => confirmSms(),
            applyProps: { loading: busy, disabled: !codeComplete },
        };
    } else if (step === "sms") {
        body = (
            <>
                <Txt tone="secondary" caption>
                    {isCaptcha
                        ? "Enter the characters exactly as shown, including hyphens and punctuation."
                        : isCodeChallenge || isPin
                          ? challenge.prompt
                          : "Enter the code the bank sent to your phone."}
                </Txt>
                {isCaptcha && captchaUrl !== "" && (
                    <img
                        key={captchaUrl}
                        src={captchaUrl}
                        alt="Yandex CAPTCHA"
                        style={{ maxWidth: "100%" }}
                    />
                )}
                {error !== "" && (
                    <Txt tone="danger" caption>
                        {error}
                    </Txt>
                )}
                <FTextInput
                    type={isPin ? "password" : "text"}
                    autoComplete={isPin ? "off" : undefined}
                    label={
                        isPin
                            ? "Yandex Pay PIN"
                            : isCaptcha
                              ? "CAPTCHA"
                              : yandexCodeLength === 4
                                ? "Yandex Pay code"
                                : "SMS code"
                    }
                    value={code}
                    onChange={(e) => {
                        if (isCaptcha) setError("");
                        setCode(
                            numericCode
                                ? formatYandexCode(e.target.value, yandexCodeLength)
                                : e.target.value,
                        );
                    }}
                    inputMode={numericCode ? "numeric" : undefined}
                    placeholder={
                        numericCode
                            ? yandexCodeLength === 6
                                ? "000-000"
                                : "0".repeat(yandexCodeLength)
                            : undefined
                    }
                    maxLength={
                        numericCode ? (yandexCodeLength === 6 ? 7 : yandexCodeLength) : undefined
                    }
                    autoFocus
                />
                {isCaptcha && (
                    <Button
                        variant="subtle"
                        size="s"
                        loading={busy}
                        onClick={() => void confirmSms(CAPTCHA_REFRESH)}
                    >
                        Show another CAPTCHA
                    </Button>
                )}
                {isCodeChallenge && challenge.canResend && (
                    <Button
                        variant="subtle"
                        size="s"
                        loading={busy}
                        disabled={resendSeconds > 0}
                        onClick={() => void confirmSms(CODE_RESEND)}
                    >
                        {resendSeconds > 0
                            ? `Resend SMS (${formatCountdown(resendSeconds)})`
                            : "Resend SMS"}
                    </Button>
                )}
            </>
        );
        footer = {
            apply: "Confirm",
            onApply: () => confirmSms(),
            applyProps: { loading: busy, disabled: !codeComplete },
        };
    } else if (step === "syncing") {
        body = <Txt tone="secondary">Syncing…</Txt>;
        footer = { apply: "Close", onApply: onClose, applyProps: { disabled: true } };
    } else if (step === "done") {
        if (result == null) return null;
        const unmappedTails = result.unmappedTails ?? [];
        body = (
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
                        Source #{accountId} · {requested.start} — {requested.end}:{" "}
                        {outcome === "partial"
                            ? "Partial — some transactions may be missing"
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
                        {unmappedTails.map((u) => `*${u.tail} (${u.rows} rows)`).join(", ")}. Their
                        rows landed on this account — add each tail to its account (Accounts → Edit
                        → Card tails) to route them automatically.
                    </Txt>
                )}
            </div>
        );
    } else {
        body = (
            <Txt tone="danger" caption>
                {error}
            </Txt>
        );
        footer = {
            apply: "Retry",
            onApply: () => (connId == null ? setStep("credentials") : runSync(connId)),
            applyProps: { loading: busy },
        };
    }

    return (
        <AppDialog
            title={<span style={{ overflowWrap: "anywhere" }}>Bank sync — {account.name}</span>}
            onClose={handleClose}
            applyText={footer.apply}
            onApply={() => void footer.onApply()}
            applyLoading={footer.applyProps.loading ?? false}
            applyDisabled={
                footer.applyProps.disabled === true ||
                (!active && step !== "progress" && range === null) ||
                (!active && step === "ready" && needsPreview && refDirty)
            }
            cancelText={active || parkedQuestion ? "Close" : "Cancel"}
            applyDanger={active && tracking}
            onCancel={handleClose}
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
                {progress && (step === "progress" || step === "ready") && (
                    <SyncRunProgress
                        run={progress}
                        busy={busy || (step === "ready" && !active && refDirty)}
                        onResume={() => {
                            if (connId != null) void dispatch(connId, { runId: progress.runId });
                        }}
                    />
                )}
                {pollError && step !== "error" && <div role="alert">{pollError}</div>}
                {body}
                {step === "ready" && connection && readyConnector?.scheduleSync !== undefined && (
                    <SyncSchedule
                        key={`${connection.id}:${progress?.stage ?? "idle"}`}
                        id={connection.id}
                        available={readyConnector.scheduleSync}
                        disabled={busy || refDirty || active}
                    />
                )}
                {!active && calendar && (step === "credentials" || step === "ready") && (
                    <SyncPeriodPicker
                        calendar={calendar}
                        selection={selection}
                        archiveSync={archiveSync}
                        verifiedRefresh={
                            step === "ready" && readyConnector?.verifiedRefresh === true
                        }
                        onChange={(value) => {
                            setSelection(value);
                            setPreview(undefined);
                            setError("");
                        }}
                        disabled={busy}
                    />
                )}
                {!active && needsPreview && step === "ready" && refDirty && (
                    <Txt>Save the bank account before previewing dates.</Txt>
                )}
                {!active && needsPreview && step === "ready" && error && (
                    <div role="alert">{error}</div>
                )}
                {!active && preview && step !== "done" && !refDirty && (
                    <div aria-live="polite">
                        <Txt block>
                            Preview ({calendar?.timezone}). Dates may change before sync starts.
                        </Txt>
                        {preview.map(({ accountId, requested }) => (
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
            </div>
        </AppDialog>
    );
}
