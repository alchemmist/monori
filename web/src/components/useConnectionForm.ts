import { type SignIn } from "./SyncCode.jsx";
import { useEffect, useState } from "react";
import { useStore } from "../store.js";
import { standard, selectedRange, tbankCalendar } from "./syncPeriod.js";
import { useSyncProgress } from "./useSyncProgress.js";
import { api } from "../api.js";
import type {
    Account,
    AvailableConnector,
    Connection,
    Id,
    SyncChallenge,
    SyncResult,
} from "../types.js";

export const NEW_LOGIN = "new";
type DialogStep = "credentials" | "ready" | "syncing" | "progress" | SignIn | "done" | "error";
export type ConnectionAccount = Pick<Account, "id" | "name"> & Partial<Pick<Account, "bankRef">>;
export type ConnectionSummary = Pick<Connection, "id" | "bank" | "kind" | "status" | "lastSync"> &
    Partial<Pick<Connection, "lastError">>;

export function useConnectionForm(
    account: ConnectionAccount | null,
    connection: ConnectionSummary | null | undefined,
) {
    const {
        createConnection,
        updateCredentials,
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
    const newRequestKey = () =>
        typeof crypto.randomUUID === "function" ? crypto.randomUUID() : undefined;
    const [requestKey, setRequestKey] = useState(newRequestKey);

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
    return {
        createConnection,
        updateCredentials,
        syncConnection,
        backgroundSync,
        submitConnectionSms,
        cancelConnectionSync,
        deleteConnection,
        patchAccount,
        notify,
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
        setChallenge,
        challenge,
        resendSeconds,
        setResendSeconds,
        busy,
        setBusy,
        result,
        setResult,
        error,
        setError,
        pendingLink,
        setPendingLink,
        previewEpoch,
        setPreviewEpoch,
        connId,
        setConnId,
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
        submittedCode,
        codeComplete,
        existingLogins,
        payLogins,
        loginChoice,
        payLogin,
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
        requestKey,
        renewRequestKey: () => setRequestKey(newRequestKey()),
        previews,
        previewRequestKey,
        setPreviewRequestKey,
        background,
        progress,
        setProgress,
        activeRun,
        pollError,
        setPollError,
        active,
        tracking,
    };
}
