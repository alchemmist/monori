import { Button, Checkbox } from "@mantine/core";

import { FTextInput } from "../ui/fields.jsx";

import Txt from "../ui/Txt.jsx";
import type { Id, SyncChallenge } from "../types.js";
export const CAPTCHA_REFRESH = "__refresh_captcha__";
export const CODE_RESEND = "__resend_yandex_code__";
export const RESEND_DELAY_SECONDS = 60;

const formatYandexCode = (value: string, length: number) => {
    const digits = value.replace(/\D/g, "").slice(0, length);
    return length === 6 && digits.length > 3 ? `${digits.slice(0, 3)}-${digits.slice(3)}` : digits;
};

const formatCountdown = (seconds: number) =>
    `${String(Math.floor(seconds / 60)).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;

export type SignIn = { connectionId: Id } & (
    | { background: true; challengeId: string }
    | { background: false; challengeId: string | undefined; cancelRunId: string | undefined }
);
type CodeState = {
    challenge: SyncChallenge | null;
    reportedChallenge: SyncChallenge | null;
    confirmSms: (signIn: SignIn, code?: string) => Promise<void>;
    setError: (text: string) => void;
    setCode: (code: string) => void;
    setCodeMode: (mode: "id" | "pay") => void;
    setRememberPin: (value: boolean) => void;
    error: string;
    captchaUrl: string;
    code: string;
    yandexCodeLength: number;
    resendSeconds: number;
    isFns: boolean;
    isCaptcha: boolean;
    isCodeChallenge: boolean;
    masked: boolean;
    isPhrase: boolean;
    isPin: boolean;
    numericCode: boolean;
    isYandexPay: boolean;
    usePayCode: boolean;
    busy: boolean;
    canRememberPin: boolean;
    rememberPin: boolean;
};
export function renderCode(
    signIn: SignIn,
    {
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
    }: CodeState,
) {
    return codeChallenge(signIn);
    function codeChallenge(signIn: SignIn) {
        return (
            <>
                {promptText()}
                {challengeField()}
                {canRememberPin && (
                    <Checkbox
                        label="Remember PIN for future syncs (encrypted on the server)"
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
                {resendOptions(signIn)}
            </>
        );
    }
    function promptText() {
        return (
            <>
                <Txt tone="secondary" caption>
                    {isFns
                        ? (challenge?.prompt ?? "Enter the code FNS sent to your phone.")
                        : isCaptcha
                          ? "Enter the characters exactly as shown, including hyphens and punctuation."
                          : isCodeChallenge || masked
                            ? challenge?.prompt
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
            </>
        );
    }
    function fieldLabel() {
        return isPhrase
            ? "T-Bank security phrase"
            : isPin
              ? "Yandex Pay PIN"
              : isCaptcha
                ? "CAPTCHA"
                : !isFns && yandexCodeLength === 4
                  ? "Yandex Pay code"
                  : "SMS code";
    }
    function challengeField() {
        return (
            <>
                <FTextInput
                    type={masked ? "password" : "text"}
                    autoComplete={masked ? "off" : undefined}
                    label={fieldLabel()}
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
            </>
        );
    }
    function resendOptions(signIn: SignIn) {
        return (
            <>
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
                {!isFns && challenge?.kind === "code" && challenge.canResend && (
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
    }
}
function focusChallenge(input: HTMLInputElement | null) {
    if (document.activeElement === document.body) input?.focus();
}
