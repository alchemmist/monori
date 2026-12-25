import { lazy, Suspense, useEffect, useRef, useState, type ReactNode } from "react";
import { Button, Checkbox, Radio } from "@mantine/core";
import { useStore } from "../store.js";
import { previewRequest, standard, selectedRange, submission } from "./syncPeriod.js";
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
const CAPTCHA_REFRESH = "__refresh_captcha__";
const CODE_RESEND = "__resend_yandex_code__";
const RESEND_DELAY_SECONDS = 60;

const formatYandexCode = (value: string, length: number) => {
    const digits = value.replace(/\D/g, "").slice(0, length);
    return length === 6 && digits.length > 3 ? `${digits.slice(0, 3)}-${digits.slice(3)}` : digits;
};

const formatCountdown = (seconds: number) =>
    `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;

type SignIn = { connectionId: Id } & (
    | { background: true; challengeId: string }
    | { background: false; challengeId: string | undefined; cancelRunId: string | undefined }
);
type DialogStep = "credentials" | "ready" | "syncing" | "progress" | SignIn | "done" | "error";
interface DialogFooter {
    apply: string;
    onApply: (() => void | Promise<void>) | null;
    applyProps: { loading?: boolean; disabled?: boolean };
}

type ConnectionAccount = Pick<Account, "id" | "name"> & Partial<Pick<Account, "bankRef">>;
type ConnectionSummary = Pick<Connection, "id" | "bank" | "kind" | "status" | "lastSync"> &
    Partial<Pick<Connection, "lastError">>;

function focusChallenge(input: HTMLInputElement | null) {
    if (document.activeElement === document.body) input?.focus();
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
    const {
        user,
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
    const pinAttempt = useRef<SignIn | null>(null);
    const [code, setCode] = useState("");
    const [reportedChallenge, setReportedChallenge] = useState<SyncChallenge | null>(null);
    const [codeMode, setCodeMode] = useState<"id" | "pay">("id");
    const usePayCode = codeMode === "pay";
    const setChallenge = (next: SyncChallenge | null) => {
        setCodeMode("id");
        setRememberPin(true);
        setReportedChallenge(next);
    };
    const challenge =
        usePayCode && reportedChallenge
            ? {
                  ...reportedChallenge,
                  codeLength: 4,
                  canResend: false,
                  prompt: "Enter the 4-digit code sent by Yandex Pay.",
              }
            : reportedChallenge;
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

    const connector = connectors.find((c) => `${c.bank}/${c.kind}` === bankKey) ?? null;
    const bank = connection?.bank ?? connector?.bank;
    const isYandexPay = bank === "yandex_pay" || bank === "split";
    const isPin = challenge?.kind === "pin";
    const isPhrase = challenge?.kind === "phrase";
    const masked = isPin || isPhrase;
    const canRememberPin =
        isYandexPay &&
        isPin &&
        ["Enter your Yandex Pay PIN.", "Create a Yandex Pay PIN."].includes(challenge.prompt);
    const isChoice = challenge?.kind === "account" || challenge?.kind === "year";
    const isCaptcha = challenge?.kind === "captcha";
    const isCodeChallenge = challenge?.kind === "code";
    const yandexCodeLength = challenge?.codeLength ?? 6;
    const captchaUrl = challenge?.imageUrl ?? "";
    const numericCode = isYandexPay && !isCaptcha && !isChoice;
    const submittedCode = isPhrase ? code : numericCode ? code.replace(/\D/g, "") : code.trim();
    const codeComplete = numericCode
        ? submittedCode.length === yandexCodeLength
        : submittedCode.trim() !== "";
    const existingLogins =
        connector != null
            ? connections.filter((c) => c.bank === connector.bank && c.kind === connector.kind)
            : [];
    const payLogins =
        connector?.bank === "split"
            ? connections.filter(
                  (c) => c.bank === "yandex_pay" && c.kind === connector.kind && c.hasCredentials,
              )
            : [];
    const loginChoice =
        selectedLogin ??
        (existingLogins.length === 0 && payLogins.length === 1
            ? `pay:${payLogins[0]!.id}`
            : NEW_LOGIN);
    const payLogin = payLogins.find((c) => `pay:${c.id}` === loginChoice);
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
    const scoped = account !== null && (connection?.bank ?? source?.bank) === "tbank";
    const target: [] | [Id] = scoped ? [account.id] : [];
    const archiveSync = source?.archiveSync === true;
    const [draftPeriod, setSelection] = useState<typeof standard>();
    const selection =
        (scoped && draftPeriod?.choice === "standard" ? undefined : draftPeriod) ??
        (calendar
            ? { choice: "custom" as const, start: calendar.today, end: calendar.today }
            : standard);
    const range = scoped && !calendar ? null : selectedRange(calendar, selection, archiveSync);
    const [preview, setPreview] = useState<{
        timezone: string;
        rows: Awaited<ReturnType<typeof api.previewSync>>;
    }>();
    const needsPreview = selection.choice === "incremental" || selection.choice === "next_gap";
    const [requestKey] = useState(() =>
        typeof crypto.randomUUID === "function" ? crypto.randomUUID() : undefined,
    );

    const previews = !isFns && (localPreview || source?.browserPreview === true);
    const [previewRequestKey, setPreviewRequestKey] = useState<string>();
    const background = source?.backgroundSync === true;
    const { progress, setProgress, activeRun, pollError, setPollError } = useSyncProgress(
        background && !busy && (step === "ready" || step === "progress") ? connId : null,
    );
    const active = activeRun !== undefined;
    const tracking = step === "progress" || (step === "ready" && active);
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
                ...(scoped ? { accountId: account.id } : {}),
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

    const phone = credentials["phone"]?.trim() ?? "";
    const fnsCredentials =
        isFns && phone !== "" && credentials["consent"] === "yes"
            ? { phone, consent: "yes", auto_link: credentials["auto_link"] ?? "no" }
            : null;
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

    const pinKey = (id: Id) => `yandex-pin:${user?.id}:${bank}:${id}`;
    const confirmSms = async (
        { connectionId, challengeId, background: parked }: SignIn,
        overrideCode?: string,
    ) => {
        const value = overrideCode ?? submittedCode;
        if (canRememberPin && overrideCode === undefined) {
            pinAttempt.current = signIn;
            try {
                if (rememberPin) localStorage.setItem(pinKey(connectionId), value);
                else localStorage.removeItem(pinKey(connectionId));
            } catch {
                // Storage may be disabled; manual sign-in still works.
            }
        }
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
                setError(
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
                            : res.message,
                );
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

    const refDirty = String(accountFields["account"] ?? "").trim() !== (liveAccount?.bankRef ?? "");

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
    const signIn = typeof step === "object" ? step : null;
    const isCaptchaCheckbox = signIn !== null && challenge?.kind === "captcha_checkbox";
    useEffect(() => {
        if (!signIn || !canRememberPin || busy || pinAttempt.current === signIn) return;
        const key = pinKey(signIn.connectionId);
        try {
            // Never retry a rejected PIN or use an old PIN to create a new one.
            if (pinAttempt.current || challenge.prompt !== "Enter your Yandex Pay PIN.") {
                localStorage.removeItem(key);
                return;
            }
            const saved = localStorage.getItem(key);
            if (saved !== null && /^\d{4}$/.test(saved)) {
                pinAttempt.current = signIn;
                void confirmSms(signIn, saved);
            }
        } catch {
            // Fall back to the manual PIN prompt.
        }
    });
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

    if (tracking) {
        body = null;
        if (active)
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
                disabled: !connector || !fnsCredentials,
            },
        };
    } else if (step === "credentials") {
        body = (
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
                    range === null ||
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
                    : liveAccount?.bankRef != null &&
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
        const request = previewRequest(range, calendar, refDirty);
        footer =
            needsPreview && !preview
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
    } else if (
        signIn &&
        isYandexPay &&
        isCodeChallenge &&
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
                    {challenge.prompt}
                </Txt>
                <FnsCaptcha
                    imageUrl={captchaUrl}
                    answer={(value) => {
                        if (!busy) void confirmSms(signIn, value);
                    }}
                />
            </>
        );
    } else if (signIn && isChoice) {
        body = (
            <Radio.Group label={challenge.prompt} value={code} onChange={setCode}>
                {challenge.accounts.map((name, index) => (
                    <Radio mt="sm" key={index} value={String(index + 1)} label={name} />
                ))}
            </Radio.Group>
        );
        footer = {
            apply: "Continue",
            onApply: () => confirmSms(signIn),
            applyProps: { loading: busy, disabled: !codeComplete },
        };
    } else if (signIn) {
        body = (
            <>
                <Txt tone="secondary" caption>
                    {isFns
                        ? (challenge?.prompt ?? "Enter the code FNS sent to your phone.")
                        : isCaptcha
                          ? "Enter the characters exactly as shown, including hyphens and punctuation."
                          : isCodeChallenge || masked
                            ? challenge.prompt
                            : "Enter the code the bank sent to your phone."}
                </Txt>
                {isCaptcha && captchaUrl !== "" && (
                    <img
                        key={captchaUrl}
                        src={captchaUrl}
                        alt={isFns ? "FNS CAPTCHA" : "Yandex CAPTCHA"}
                        style={{ maxWidth: "100%" }}
                    />
                )}
                {error !== "" && (
                    <Txt tone="danger" caption>
                        {error}
                    </Txt>
                )}
                <FTextInput
                    type={masked ? "password" : "text"}
                    autoComplete={masked ? "off" : undefined}
                    label={
                        isPhrase
                            ? "T-Bank security phrase"
                            : isPin
                              ? "Yandex Pay PIN"
                              : isCaptcha
                                ? "CAPTCHA"
                                : !isFns && yandexCodeLength === 4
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
                    ref={focusChallenge}
                />
                {canRememberPin && (
                    <Checkbox
                        label="Remember PIN for future syncs (unencrypted in this browser)"
                        checked={rememberPin}
                        onChange={(event) => setRememberPin(event.currentTarget.checked)}
                        disabled={busy}
                    />
                )}
                {isCaptcha && (
                    <Button
                        variant="subtle"
                        size="s"
                        loading={busy}
                        onClick={() => void confirmSms(signIn, CAPTCHA_REFRESH)}
                    >
                        Show another CAPTCHA
                    </Button>
                )}
                {isYandexPay &&
                    reportedChallenge?.kind === "code" &&
                    reportedChallenge.codeLength === 6 && (
                        <Button
                            variant="subtle"
                            size="s"
                            disabled={busy}
                            onClick={() => {
                                setCode("");
                                setCodeMode(usePayCode ? "id" : "pay");
                            }}
                        >
                            {usePayCode
                                ? "Use 6-digit Yandex ID code"
                                : "Use 4-digit Yandex Pay code"}
                        </Button>
                    )}
                {!isFns && isCodeChallenge && challenge.canResend && (
                    <Button
                        variant="subtle"
                        size="s"
                        loading={busy}
                        disabled={resendSeconds > 0}
                        onClick={() => void confirmSms(signIn, CODE_RESEND)}
                    >
                        {resendSeconds > 0
                            ? `Resend SMS (${formatCountdown(resendSeconds)})`
                            : "Resend SMS"}
                    </Button>
                )}
            </>
        );
        footer = {
            apply: isPhrase ? "Continue" : "Confirm",
            onApply: () => confirmSms(signIn),
            applyProps: { loading: busy, disabled: !codeComplete },
        };
    } else if (step === "done" && isFns && result) {
        body = <FnsSyncResult result={result} />;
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
                        {scoped && accountId === account.id ? account.name : `Source #${accountId}`}{" "}
                        · {requested.start} — {requested.end}:{" "}
                        {outcome === "partial"
                            ? result.inserted === 0 && result.skipped === 0
                                ? "Partial — no transactions were imported. The bank did not confirm an empty period."
                                : "Partial — some transactions may be missing"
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
            onApply: () => {
                if (pendingLink !== null) return connect();
                setError("");
                return connId == null ? setStep("credentials") : runSync(connId);
            },
            applyProps: { loading: busy },
        };
    }

    const apply = footer.onApply;
    const foreground = step === "syncing" || signIn?.background === false;
    const previewRun =
        foreground && previewRequestKey !== undefined
            ? `request:${previewRequestKey}`
            : signIn && !signIn.background
              ? signIn.cancelRunId
              : activeRun?.runId;
    return (
        <Tab
            title={isFns ? "FNS receipts" : `Bank sync — ${account.name}`}
            strip={isFns ? "FNS receipts" : "Bank sync"}
            persistKey={isFns ? "fns-sync" : `bank-sync:${account.id}`}
            onClose={handleClose}
            footer={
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
                    {!isCaptchaCheckbox && (
                        <Button
                            data-enter-submit={!(active && tracking) || undefined}
                            variant={active && tracking ? "outline" : "filled"}
                            data-tone={active && tracking ? "danger" : undefined}
                            loading={footer.applyProps.loading ?? false}
                            disabled={!apply || footer.applyProps.disabled === true}
                            onClick={apply ? () => void apply() : undefined}
                        >
                            {footer.apply}
                        </Button>
                    )}
                </div>
            }
        >
            <div style={{ display: "flex", flexDirection: "column", gap: 12, paddingTop: 4 }}>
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
                {body}
                {step === "ready" && connection && readyConnector?.scheduleSync !== undefined && (
                    <SyncSchedule
                        key={`${connection.id}:${progress?.stage ?? "idle"}`}
                        id={connection.id}
                        available={readyConnector.scheduleSync}
                        receipts={isFns}
                        disabled={busy || refDirty || active}
                    />
                )}
                {scoped && (step === "credentials" || step === "ready") && (
                    <Txt caption>
                        {calendar
                            ? `Only ${account.name} will sync.`
                            : "Waiting for T-Bank period settings. Sync requires a date range."}
                    </Txt>
                )}
                {!active && calendar && (step === "credentials" || step === "ready") && (
                    <SyncPeriodPicker
                        calendar={calendar}
                        selection={selection}
                        longHistory={
                            source.bank === "tbank" ||
                            source.bank === "yandex_pay" ||
                            source.bank === "split"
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
                {previews && connId != null && progress?.stage !== "cancelled" && (
                    <Suspense fallback={null}>
                        <BrowserPreview
                            key={`${connId}:${previewEpoch}`}
                            id={connId}
                            runId={previewRun}
                        />
                    </Suspense>
                )}
            </div>
        </Tab>
    );
}
