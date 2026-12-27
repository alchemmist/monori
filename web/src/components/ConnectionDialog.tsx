import { accountInputs } from "./AccountInputs.jsx";
import { resultBody } from "./SyncOutcome.jsx";
import {
    renderCode,
    CAPTCHA_REFRESH,
    CODE_RESEND,
    RESEND_DELAY_SECONDS,
    type SignIn,
} from "./SyncCode.jsx";
import { lazy, Suspense, useEffect, useState, type ReactNode } from "react";
import { Button, Radio } from "@mantine/core";
import { useStore } from "../store.js";
import {
    previewRequest,
    standard,
    selectedRange,
    submission,
    tbankCalendar,
} from "./syncPeriod.js";
import { RUN_CHANGED, useSyncProgress, type TrackedRun } from "./useSyncProgress.js";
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
import type {
    Account,
    AvailableConnector,
    Connection,
    Id,
    SyncChallenge,
    SyncResult,
    SyncCommand,
} from "../types.js";

const BrowserPreview = lazy(() => import("./BrowserPreview.jsx"));

const STATUS_THEME: Record<string, string> = {
    connected: "success",
    awaiting_sms: "warning",
    error: "danger",
    disconnected: "unknown",
};

const NEW_LOGIN = "new";
type DialogStep = "credentials" | "ready" | "syncing" | "progress" | SignIn | "done" | "error";
interface DialogFooter {
    apply: string;
    onApply: (() => void | Promise<void>) | null;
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
    /** Only FnsSyncHost passes null: receipts span the user's accounts, even before sign-in. */
    account: ConnectionAccount | null;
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
    const isFns = account === null;
    const connections = useStore((s) => s.snapshot?.connections) ?? [];
    // the `account` prop is captured when the dialog opens; read the live row
    // from the store so a saved bankRef resets the dirty check without a reopen
    const liveAccount =
        useStore((s) => s.snapshot?.accounts.find((a) => a.id === account?.id)) ?? account;
    const [connectors, setConnectors] = useState<AvailableConnector[]>([]);
    const [bankKey, setBankKey] = useState<string | null>(null);
    const [selectedLogin, setLoginChoice] = useState<string | null>(null);
    const [credentials, setCredentials] = useState<Record<string, string>>({});
    const [accountFields, setAccountFields] = useState<Record<string, string>>({
        account: account?.bankRef ?? "",
    });
    const [step, setStep] = useState<DialogStep>(connection == null ? "credentials" : "ready");
    const [rememberPin, setRememberPin] = useState(true);
    const [code, setCode] = useState("");
    const [reportedChallenge, setReportedChallenge] = useState<SyncChallenge | null>(null);
    const [codeMode, setCodeMode] = useState<"id" | "pay">("id");
    const usePayCode = codeMode === "pay";
    const setChallenge = (next: SyncChallenge | null) => {
        setCodeMode("id");
        setRememberPin(true);
        setReportedChallenge(next);
    };
    function effectiveChallenge() {
        const challenge =
            usePayCode && reportedChallenge
                ? {
                      ...reportedChallenge,
                      codeLength: 4,
                      canResend: false,
                      prompt: "Enter the 4-digit code sent by Yandex Pay.",
                  }
                : reportedChallenge;
        return { challenge };
    }
    const { challenge } = effectiveChallenge();
    const [resendSeconds, setResendSeconds] = useState(0);
    const [busy, setBusy] = useState(false);
    const [result, setResult] = useState<SyncResult | null>(null);
    const [error, setError] = useState("");
    const [pendingLink, setPendingLink] = useState<Id | null>(null);
    const localPreview = import.meta.env.DEV && import.meta.env["VITE_LOCAL_BANK_PREVIEW"] === "1";
    const [previewEpoch, setPreviewEpoch] = useState(0);
    const [connId, setConnId] = useState<Id | null>(connection?.id ?? null);

    useEffect(() => {
        api.connectionsAvailable()
            .then((available) => {
                const list = available.filter((c) =>
                    isFns ? c.bank === "fns" && c.kind === "playwright" : c.bank !== "fns",
                );
                if (isFns && list.length === 0) setError("FNS sync is unavailable on this server.");
                setConnectors(list);
                if (list.length === 1) setBankKey(`${list[0]!.bank}/${list[0]!.kind}`);
            })
            .catch((e) => {
                if (isFns) setError("Failed to load FNS sync. Reopen this tab to retry.");
                else notify({ title: "Failed to load banks", theme: "danger", content: String(e) });
            });
    }, [isFns, notify]);

    useEffect(() => {
        if (resendSeconds === 0) return;
        const timer = window.setTimeout(() => setResendSeconds(resendSeconds - 1), 1000);
        return () => window.clearTimeout(timer);
    }, [resendSeconds]);

    function selectedBank() {
        const connector = connectors.find((c) => `${c.bank}/${c.kind}` === bankKey) ?? null;
        const bank = connection?.bank ?? connector?.bank;
        const isYandexPay = bank === "yandex_pay" || bank === "split";
        const isPin = challenge?.kind === "pin";
        const isPhrase = challenge?.kind === "phrase";
        const masked = isPin || isPhrase;
        return { connector, bank, isYandexPay, isPin, isPhrase, masked };
    }
    const { connector, bank, isYandexPay, isPin, isPhrase, masked } = selectedBank();
    function challengeOptions() {
        const canRememberPin =
            isYandexPay &&
            challenge?.kind === "pin" &&
            ["Enter your Yandex Pay PIN.", "Create a Yandex Pay PIN."].includes(challenge.prompt);
        const isChoice = challenge?.kind === "account" || challenge?.kind === "year";
        const isCaptcha = challenge?.kind === "captcha";
        const isCodeChallenge = challenge?.kind === "code";
        const yandexCodeLength = challenge?.codeLength ?? 6;
        const captchaUrl = challenge?.imageUrl ?? "";
        return {
            canRememberPin,
            isChoice,
            isCaptcha,
            isCodeChallenge,
            yandexCodeLength,
            captchaUrl,
        };
    }
    const { canRememberPin, isChoice, isCaptcha, isCodeChallenge, yandexCodeLength, captchaUrl } =
        challengeOptions();
    function codeState() {
        const numericCode = isYandexPay && !isCaptcha && !isChoice;
        const submittedCode = isPhrase ? code : numericCode ? code.replace(/\D/g, "") : code.trim();
        const codeComplete = numericCode
            ? submittedCode.length === yandexCodeLength
            : submittedCode.trim() !== "";
        return { numericCode, submittedCode, codeComplete };
    }
    const { numericCode, submittedCode, codeComplete } = codeState();
    function loginOptions() {
        const existingLogins =
            connector != null
                ? connections.filter((c) => c.bank === connector.bank && c.kind === connector.kind)
                : [];
        const payLogins =
            connector?.bank === "split"
                ? connections.filter(
                      (c) =>
                          c.bank === "yandex_pay" && c.kind === connector.kind && c.hasCredentials,
                  )
                : [];
        const loginChoice =
            selectedLogin ??
            (existingLogins.length === 0 && payLogins.length === 1
                ? `pay:${payLogins[0]!.id}`
                : NEW_LOGIN);
        const payLogin = payLogins.find((c) => `pay:${c.id}` === loginChoice);
        const needsCredentials = loginChoice === NEW_LOGIN;
        return { existingLogins, payLogins, loginChoice, payLogin, needsCredentials };
    }
    const { existingLogins, payLogins, loginChoice, payLogin, needsCredentials } = loginOptions();
    function requiredFields() {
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
        return { credentialsComplete, accountComplete };
    }
    const { credentialsComplete, accountComplete } = requiredFields();

    function syncSource() {
        // the connector of an existing connection (the credentials-step `connector`
        // is keyed on the bank picker, which is untouched in the ready step)
        const readyConnector =
            connection != null
                ? (connectors.find(
                      (c) => c.bank === connection.bank && c.kind === connection.kind,
                  ) ?? null)
                : null;
        const source = connection == null ? connector : readyConnector;
        const scoped = account !== null && (connection?.bank ?? source?.bank) === "tbank";
        return { readyConnector, source, scoped };
    }
    const { readyConnector, source, scoped } = syncSource();
    const [initialCalendar] = useState(() =>
        account !== null && connection?.bank === "tbank" ? tbankCalendar() : undefined,
    );
    const calendar = source?.manualPeriods ?? initialCalendar;
    const target: [] | [Id] = scoped && account ? [account.id] : [];
    const archiveSync = source?.archiveSync === true;
    const [draftPeriod, setSelection] = useState<typeof standard>();
    function periodChoice() {
        const selection =
            (scoped && draftPeriod?.choice === "standard" ? undefined : draftPeriod) ??
            (calendar && !isFns
                ? { choice: "custom" as const, start: calendar.today, end: calendar.today }
                : standard);
        // The local calendar enables editing, not permission to start a scoped sync.
        const range =
            scoped && !source?.manualPeriods
                ? null
                : selectedRange(calendar, selection, archiveSync);
        return { selection, range };
    }
    const { selection, range } = periodChoice();
    const [preview, setPreview] = useState<{
        timezone: string;
        rows: Awaited<ReturnType<typeof api.previewSync>>;
    }>();
    function requiresDates() {
        const needsPreview = selection.choice === "incremental" || selection.choice === "next_gap";
        return { needsPreview };
    }
    const { needsPreview } = requiresDates();
    const [requestKey] = useState(() =>
        typeof crypto.randomUUID === "function" ? crypto.randomUUID() : undefined,
    );

    function browserEnabled() {
        const previews = !isFns && (localPreview || source?.browserPreview === true);
        return { previews };
    }
    const { previews } = browserEnabled();
    const [previewRequestKey, setPreviewRequestKey] = useState<string>();
    const background = source?.backgroundSync === true;
    function pollingConnection() {
        return background && !busy && (step === "ready" || step === "progress") ? connId : null;
    }
    const { progress, setProgress, activeRun, pollError, setPollError } =
        useSyncProgress(pollingConnection());
    function progressState() {
        const active = activeRun !== undefined;
        const tracking = step === "progress" || (step === "ready" && active);
        return { active, tracking };
    }
    const { active, tracking } = progressState();
    const showResult = (res: SyncResult, id: Id, mode: "background" | "foreground") => {
        setError("");
        setCode("");
        if (res.status === "awaiting_sms") {
            setChallenge(res.challenge ?? null);
            setResendSeconds(res.challenge?.canResend === true ? RESEND_DELAY_SECONDS : 0);
            const { challengeId } = res;
            if (mode === "background") {
                if (challengeId === undefined || challengeId === "")
                    throw new Error("Missing background challenge identifier");
                setStep({ connectionId: id, challengeId, background: true });
            } else
                setStep({
                    connectionId: id,
                    challengeId,
                    background: false,
                    cancelRunId: res.cancelRunId,
                });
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
        setPollError("");
        setCode("");
        try {
            const res = await backgroundSync(id, command);
            if ("runId" in res) {
                setProgress({ ...res, connectionId: id });
                setStep("progress");
                return;
            }
            showResult(res, id, "background");
        } catch (e) {
            setPollError(String(e));
            setStep(progress && !("period" in command) ? "progress" : "error");
            setError(String(e));
        } finally {
            setBusy(false);
        }
    };

    const stop = async ({ connectionId, runId }: TrackedRun) => {
        if (step === "ready") discardDraft();
        setBusy(true);
        try {
            await cancelConnectionSync(connectionId, runId);
            setPreviewEpoch((epoch) => epoch + 1);
            const latest = await api.syncProgress(connectionId);
            if (latest?.runId === runId) {
                setProgress({ ...latest, connectionId });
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
        const captureKey = previews ? requestKey : undefined;
        setPreviewRequestKey(captureKey);
        setPreviewEpoch((epoch) => epoch + 1);
        if (background && range) {
            if (captureKey !== undefined) setStep("syncing");
            setProgress(undefined);
            return dispatch(id, {
                period: range,
                key: requestKey,
                ...(scoped && account ? { accountId: account.id } : {}),
            });
        }
        setStep("syncing");
        try {
            const period = submission(range);
            const res = period
                ? await syncConnection(id, period, requestKey, ...target)
                : captureKey !== undefined
                  ? await syncConnection(id, undefined, captureKey)
                  : await syncConnection(id);
            showResult(res, id, "foreground");
        } catch (e) {
            setError(String(e));
            setStep("error");
        } finally {
            setBusy(false);
        }
    };

    function taxLogin() {
        const phone = credentials["phone"]?.trim() ?? "";
        const fnsCredentials =
            isFns && phone !== "" && credentials["consent"] === "yes"
                ? { phone, consent: "yes", auto_link: credentials["auto_link"] ?? "no" }
                : null;
        return { fnsCredentials };
    }
    const { fnsCredentials } = taxLogin();
    const connect = async () => {
        if (!connector || (isFns && !fnsCredentials)) return;
        setBusy(true);
        setError("");
        try {
            let id: Id;
            if (pendingLink !== null) {
                id = pendingLink;
            } else if (loginChoice.startsWith("pay:")) {
                if (!payLogin) throw new Error("Select an available Yandex Pay login.");
                id = (
                    await createConnection({
                        bank: connector.bank,
                        kind: connector.kind,
                        credentials: {},
                        payLoginId: payLogin.id,
                    })
                ).id;
            } else if (needsCredentials) {
                const conn = await createConnection({
                    bank: connector.bank,
                    kind: connector.kind,
                    credentials:
                        fnsCredentials ??
                        Object.fromEntries(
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
            if (account) {
                setPendingLink(id);
                const ref = (accountFields["account"] ?? "").trim();
                await patchAccount(account.id, { connectionId: id, bankRef: ref });
                setPendingLink(null);
            }
            setConnId(id);
            await runSync(id);
        } catch (e) {
            setError(String(e));
            setStep("error");
            setBusy(false);
        }
    };

    const confirmSms = async (
        { connectionId, challengeId, background: parked }: SignIn,
        overrideCode?: string,
    ) => {
        const value =
            overrideCode ??
            (canRememberPin && rememberPin ? `remember:${submittedCode}` : submittedCode);
        if (masked) setCode("");
        if (parked) return dispatch(connectionId, { challengeId, code: value });
        setError("");
        setBusy(true);
        try {
            const res =
                challengeId === undefined
                    ? await submitConnectionSms(connectionId, value)
                    : await submitConnectionSms(connectionId, value, challengeId);
            if (res.status === "awaiting_sms") {
                setCode("");
                const nextChallenge = res.challenge ?? null;
                setChallenge(nextChallenge);
                setResendSeconds(nextChallenge?.canResend === true ? RESEND_DELAY_SECONDS : 0);
                const rejectionMessage = () =>
                    !isFns && nextChallenge?.kind === "captcha"
                        ? overrideCode === CAPTCHA_REFRESH
                            ? "A new CAPTCHA is shown."
                            : "Yandex issued a new CAPTCHA. This can also happen when automated login is challenged."
                        : nextChallenge != null
                          ? ""
                          : res.message == null || res.message === ""
                            ? isFns
                                ? "FNS rejected the code — try again."
                                : "The bank rejected the code — try again."
                            : res.message;
                setError(rejectionMessage());
                setStep({
                    connectionId,
                    challengeId: res.challengeId,
                    background: false,
                    cancelRunId: res.cancelRunId,
                });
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

    function accountChanged() {
        const refDirty =
            String(accountFields["account"] ?? "").trim() !== (liveAccount?.bankRef ?? "");
        return { refDirty };
    }
    const { refDirty } = accountChanged();

    const saveRef = async () => {
        if (!account) return false;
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
        if (!account) return;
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
            notify({ title: isFns ? "FNS disconnected" : "Bank disconnected", theme: "info" });
            onClose();
        } catch (e) {
            notify({ title: "Failed to disconnect", theme: "danger", content: String(e) });
            setBusy(false);
        }
    };

    // Background questions survive closing; legacy logins must release the browser.
    function currentChallenge() {
        const signIn = typeof step === "object" ? step : null;
        const isCaptchaCheckbox = signIn !== null && challenge?.kind === "captcha_checkbox";
        return { signIn, isCaptchaCheckbox };
    }
    const { signIn, isCaptchaCheckbox } = currentChallenge();
    useEffect(() => {
        try {
            for (let i = localStorage.length - 1; i >= 0; i--) {
                const key = localStorage.key(i);
                if (key?.startsWith("yandex-pin:") === true) localStorage.removeItem(key);
            }
        } catch {
            // Sign-in also works when browser storage is disabled.
        }
    }, []);
    const handleClose = () => {
        if (signIn && !signIn.background && signIn.cancelRunId !== undefined) {
            cancelConnectionSync(signIn.connectionId, signIn.cancelRunId).catch(() => {});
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
                {connector != null &&
                    accountInputs(connector, accountFields, setAccountFields)}{" "}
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
    function actions() {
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
                title={isFns ? "FNS receipts" : `Bank sync — ${account.name}`}
                strip={isFns ? "FNS receipts" : "Bank sync"}
                persistKey={isFns ? "fns-sync" : `bank-sync:${account.id}`}
                onClose={handleClose}
                footer={actions()}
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
