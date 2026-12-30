import { CAPTCHA_REFRESH, RESEND_DELAY_SECONDS, type SignIn } from "./SyncCode.jsx";
import { useEffect } from "react";
import { standard, submission } from "./syncPeriod.js";
import { RUN_CHANGED, type TrackedRun } from "./useSyncProgress.js";
import { ApiConflict } from "../apiTransport.js";
import { api } from "../api.js";
import type { Id, SyncResult, SyncCommand } from "../types.js";

import {
    type ConnectionSummary,
    type ConnectionAccount,
    type useConnectionForm,
} from "./useConnectionForm.js";
export function useConnectionActions(
    form: ReturnType<typeof useConnectionForm>,
    account: ConnectionAccount | null,
    connection: ConnectionSummary | null | undefined,
    onClose: () => void,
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
        isFns,
        liveAccount,
        credentials,
        accountFields,
        step,
        setStep,
        rememberPin,
        setCode,
        setChallenge,
        challenge,
        setResendSeconds,
        setBusy,
        setResult,
        setError,
        pendingLink,
        setPendingLink,
        setPreviewEpoch,
        setConnId,
        connector,
        masked,
        canRememberPin,
        submittedCode,
        loginChoice,
        payLogin,
        needsCredentials,
        scoped,
        target,
        setSelection,
        range,
        setPreview,
        requestKey,
        previews,
        setPreviewRequestKey,
        background,
        progress,
        setProgress,
        setPollError,
    } = form;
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

    const reenterFns = () => {
        form.renewRequestKey();
        form.setCredentials({});
        setError("");
        setStep("credentials");
    };
    const syncFailed = (error: unknown) => {
        if (
            isFns &&
            error instanceof ApiConflict &&
            error.message.startsWith("Saved connection data cannot be decrypted.")
        ) {
            setCode("");
            reenterFns();
            return;
        }
        setError(String(error));
        setStep("error");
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
            syncFailed(e);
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
    async function saveLogin(source: NonNullable<typeof connector>): Promise<Id> {
        const { bank, kind, connectionParams } = source;
        if (fnsCredentials) {
            const conn =
                form.connId === null
                    ? await createConnection({ bank, kind, credentials: fnsCredentials })
                    : await updateCredentials(form.connId, fnsCredentials);
            form.setCredentials({});
            return conn.id;
        }
        const conn = await createConnection({
            bank,
            kind,
            credentials: Object.fromEntries(
                connectionParams.map((p) => [p.name, String(credentials[p.name] ?? "").trim()]),
            ),
        });
        return conn.id;
    }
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
                id = await saveLogin(connector);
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
            syncFailed(e);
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
    return {
        dispatch,
        stop,
        runSync,
        fnsCredentials,
        reenterFns,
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
    };
}
