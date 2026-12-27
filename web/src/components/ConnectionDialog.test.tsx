import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, fireEvent } from "@testing-library/react";
import { api } from "../api.js";
import { renderUI, resetStore, screen, seed, waitFor } from "../test/render.jsx";
import { useStore } from "../store.js";
import type { SyncResult } from "../types.js";
import BrowserPreview from "./BrowserPreview.jsx";
import ConnectionDialog from "./ConnectionDialog.jsx";

const account = { id: 1, name: "Card", bankRef: "old-ref" };
const connector = {
    bank: "demo",
    kind: "web",
    label: "Demo Bank",
    connectionParams: [{ name: "login", label: "Login", required: true }],
    accountParams: [{ name: "account", label: "Bank account", help: "IBAN", required: true }],
};
const smsChallenge = {
    kind: "code" as const,
    prompt: "Enter the code sent by Yandex via SMS.",
    codeLength: 6,
    imageUrl: null,
    accounts: [],
    canResend: true,
};
const payChallenge = {
    kind: "code" as const,
    prompt: "Enter the 4-digit code sent by Yandex Pay.",
    codeLength: 4,
    imageUrl: null,
    accounts: [],
    canResend: false,
};
const captchaChallenge = (imageUrl: string | null) => ({
    kind: "captcha" as const,
    prompt: "Enter the characters exactly as shown.",
    codeLength: null,
    imageUrl,
    accounts: [],
    canResend: false,
});

describe("ConnectionDialog", () => {
    beforeEach(() => {
        resetStore();
        seed({ accounts: [account] });
        vi.clearAllMocks();
    });

    it("offers the only Pay login for a separate Split connection", async () => {
        seed({
            accounts: [account],
            connections: [{ id: 12, bank: "yandex_pay", kind: "web", hasCredentials: true }],
        });
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank: "split", label: "Split", accountParams: [] },
        ]);
        const create = vi
            .spyOn(useStore.getState(), "createConnection")
            .mockResolvedValue({ id: 13 });
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
        });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await screen.findByText(/Connects to Split/);
        expect(screen.queryByLabelText("Login")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        expect(create).toHaveBeenCalledWith({
            bank: "split",
            kind: "web",
            credentials: {},
            payLoginId: 12,
        });
        expect(patch).toHaveBeenCalledWith(1, expect.objectContaining({ connectionId: 13 }));
    });

    it("does not reuse another login while the snapshot is unavailable", async () => {
        useStore.setState({ snapshot: null });
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        expect(await screen.findByLabelText("Login")).toHaveValue("");
        expect(screen.getByRole("button", { name: "Connect & sync" })).toBeDisabled();
    });

    it("creates a login, links the account and enters the SMS confirmation step", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            {
                ...connector,
                connectionParams: [
                    ...connector.connectionParams,
                    { name: "alias", label: "Alias", required: false },
                ],
            },
        ]);
        const create = vi
            .spyOn(useStore.getState(), "createConnection")
            .mockResolvedValue({ id: 7 });
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
        });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        expect(await screen.findByText(/Connects to Demo Bank/)).toBeInTheDocument();
        const connect = screen.getByRole("button", { name: "Connect & sync" });
        expect(connect).toBeDisabled();
        await user.type(screen.getByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), " 40817 ");
        await user.click(connect);
        await waitFor(() =>
            expect(create).toHaveBeenCalledWith({
                bank: "demo",
                kind: "web",
                credentials: { login: "alice", alias: "" },
            }),
        );
        expect(patch).toHaveBeenCalledWith(1, { connectionId: 7, bankRef: "40817" });
        expect(await screen.findByLabelText("SMS code")).toBeInTheDocument();
    });

    it("retries linking before syncing and reuses the linked login after a read failure", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        const create = vi
            .spyOn(useStore.getState(), "createConnection")
            .mockResolvedValue({ id: 7 });
        const patch = vi
            .spyOn(useStore.getState(), "patchAccount")
            .mockRejectedValueOnce(new Error("link failed"))
            .mockResolvedValue();
        const sync = vi
            .spyOn(useStore.getState(), "syncConnection")
            .mockRejectedValueOnce(new Error("read failed"))
            .mockResolvedValue({ status: "awaiting_sms" });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), " 40817 ");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        expect(await screen.findByText("Error: link failed")).toBeVisible();
        expect(sync).not.toHaveBeenCalled();
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByText("Error: read failed")).toBeVisible();
        expect(patch).toHaveBeenNthCalledWith(2, 1, { connectionId: 7, bankRef: "40817" });
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByLabelText("SMS code")).toBeVisible();
        expect(create).toHaveBeenCalledTimes(1);
        expect(patch).toHaveBeenCalledTimes(2);
        expect(sync.mock.calls).toEqual([[7], [7]]);
    });

    it.each(["success", "error"])(
        "keeps the local screenshot through %s until the tab closes",
        async (outcome) => {
            vi.stubEnv("VITE_LOCAL_BANK_PREVIEW", outcome === "success" ? "1" : "0");
            const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
            const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:local");
            try {
                vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
                    { ...connector, browserPreview: outcome === "error" },
                ]);
                vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
                vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
                vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
                    status: "awaiting_sms",
                    cancelRunId: "current-run",
                });
                const sms = vi.spyOn(useStore.getState(), "submitConnectionSms");
                if (outcome === "success")
                    sms.mockResolvedValue({ status: "connected", inserted: 2, skipped: 0 });
                else sms.mockRejectedValue(new Error("Sync failed"));
                vi.spyOn(api, "browserPreview")
                    .mockResolvedValueOnce(new Blob())
                    .mockRejectedValueOnce(new Error("Unavailable"));
                const { user, unmount } = renderUI(
                    <ConnectionDialog account={account} onClose={vi.fn()} />,
                );
                await user.type(await screen.findByLabelText("Login"), "alice");
                await user.click(screen.getByRole("button", { name: "Connect & sync" }));
                await user.click(await screen.findByRole("button", { name: "Take screenshot" }));
                const image = await screen.findByAltText("Bank browser screenshot");
                const zoom = vi.spyOn(image, "click").mockImplementation(() => {});
                await user.click(
                    screen.getByRole("button", { name: "Enlarge browser screenshot" }),
                );
                expect(zoom).toHaveBeenCalledOnce();
                zoom.mockRestore();
                await user.click(screen.getByRole("button", { name: "Refresh screenshot" }));
                expect(await screen.findByText(/Browser not available/)).toBeVisible();
                expect(image).toHaveAttribute("src", "blob:local");
                await user.type(screen.getByLabelText("SMS code"), "1234");
                await user.click(screen.getByRole("button", { name: "Confirm" }));
                expect(await screen.findByText(/Last screenshot/)).toBeVisible();
                expect(screen.getByAltText("Bank browser screenshot")).toBe(image);
                expect(screen.queryByRole("button", { name: "Refresh screenshot" })).toBeNull();
                expect(revoke).not.toHaveBeenCalled();
                unmount();
                expect(revoke).toHaveBeenCalledWith("blob:local");
            } finally {
                revoke.mockRestore();
                create.mockRestore();
                vi.unstubAllEnvs();
            }
        },
    );

    it.each(["demo", "split"])(
        "captures %s before the first foreground answer and retains it through the prompt",
        async (bank) => {
            vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
                { ...connector, bank, browserPreview: true, manualPeriods },
            ]);
            let resolveSync: (result: SyncResult) => void = () => undefined;
            const pending = new Promise<SyncResult>((resolve) => {
                resolveSync = resolve;
            });
            const sync = vi.spyOn(useStore.getState(), "syncConnection").mockReturnValue(pending);
            const preview = vi.spyOn(api, "browserPreview").mockResolvedValue(new Blob());
            const { user } = renderUI(
                <ConnectionDialog
                    account={account}
                    connection={{
                        id: 7,
                        bank,
                        kind: "web",
                        status: "connected",
                        lastSync: null,
                    }}
                    onClose={vi.fn()}
                />,
            );
            await screen.findByLabelText("Sync period");
            await user.click(screen.getByRole("button", { name: "Sync now" }));
            await user.click(await screen.findByRole("button", { name: "Take screenshot" }));
            const key = sync.mock.calls[0]![2];
            expect(key).toBeTruthy();
            expect(preview).toHaveBeenCalledWith(7, `request:${key}`, expect.any(AbortSignal));
            const image = await screen.findByAltText("Bank browser screenshot");
            resolveSync({ status: "awaiting_sms", cancelRunId: "issued" });
            await screen.findByLabelText("SMS code");
            expect(screen.getByAltText("Bank browser screenshot")).toBe(image);
        },
    );

    it("aborts an in-flight screenshot before capturing a successor run", async () => {
        const preview = vi
            .spyOn(api, "browserPreview")
            .mockImplementationOnce(
                (_id, _run, signal) =>
                    new Promise<Blob>((_resolve, reject) => {
                        signal.addEventListener("abort", () => reject(new Error("aborted")));
                    }),
            )
            .mockRejectedValueOnce(new Error("Unavailable"));
        const { user, rerender } = renderUI(<BrowserPreview id={7} runId="first" />);
        await user.click(screen.getByRole("button", { name: "Take screenshot" }));
        const first = preview.mock.calls[0]![2];
        expect(first.aborted).toBe(false);
        rerender(<BrowserPreview id={7} runId="second" />);
        expect(first.aborted).toBe(true);
        await user.click(screen.getByRole("button", { name: "Take screenshot" }));
        expect(preview).toHaveBeenLastCalledWith(7, "second", expect.any(AbortSignal));
        expect(await screen.findByText(/Browser not available/)).toBeVisible();
    });

    it("submits an SMS code and displays sync results", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
        });
        let finishSync: (result: SyncResult) => void = () => undefined;
        const pendingSync = new Promise<SyncResult>((resolve) => {
            finishSync = resolve;
        });
        const sms = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockReturnValue(pendingSync);
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await waitFor(() => expect(api.connectionsAvailable).toHaveBeenCalled());
        await user.type(screen.getByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        const input = await screen.findByLabelText("SMS code");
        expect(input).not.toHaveAttribute("inputmode");
        expect(input).not.toHaveAttribute("maxlength");
        expect(input).not.toHaveAttribute("placeholder");
        expect(screen.queryByRole("button", { name: /Resend SMS/ })).not.toBeInTheDocument();
        const confirm = screen.getByRole("button", { name: "Confirm" });
        expect(confirm).toBeDisabled();
        expect(sms).not.toHaveBeenCalled();
        fireEvent.change(input, { target: { value: "  1234  " } });
        expect(confirm).toBeEnabled();
        const confirmation = user.click(confirm);
        expect(await screen.findByText("Syncing…")).toBeInTheDocument();
        expect(
            screen.getByRole("progressbar", { name: "Bank sync in progress" }),
        ).not.toHaveAttribute("aria-valuenow");
        finishSync({
            status: "connected",
            inserted: 3,
            skipped: 1,
            dateFrom: "2026-07-01",
            dateTo: "2026-07-02",
        });
        await confirmation;
        await waitFor(() => expect(sms).toHaveBeenCalledWith(7, "1234"));
        expect(await screen.findByText(/3 new, 1 duplicates skipped/)).toBeInTheDocument();
        expect(screen.queryByRole("progressbar")).toBeNull();
    });

    it("selects a Yandex account between two code challenges", async () => {
        const yandexPay = { ...connector, bank: "yandex_pay" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([yandexPay]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: smsChallenge,
        });
        const sms = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: {
                    ...smsChallenge,
                    kind: "account",
                    prompt: "Select your Yandex account.",
                    accounts: ["First", "Second"],
                    canResend: false,
                },
            })
            .mockResolvedValueOnce({ status: "awaiting_sms", challenge: payChallenge });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        await user.type(await screen.findByLabelText("SMS code"), "123456");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        const next = await screen.findByRole("button", { name: "Continue" });
        expect(next).toBeDisabled();
        await user.click(screen.getByRole("radio", { name: "Second" }));
        await user.click(next);
        expect(sms).toHaveBeenLastCalledWith(7, "2");
        expect(await screen.findByLabelText("Yandex Pay code")).toHaveValue("");
    });

    it("returns to an empty code field when retrying a failed account selection", async () => {
        const yandexPay = { ...connector, bank: "yandex_pay" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([yandexPay]);
        vi.spyOn(useStore.getState(), "syncConnection")
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: {
                    ...smsChallenge,
                    kind: "account",
                    prompt: "Select your Yandex account.",
                    accounts: ["First", "Second"],
                    canResend: false,
                },
            })
            .mockResolvedValueOnce({ status: "awaiting_sms", challenge: smsChallenge });
        vi.spyOn(useStore.getState(), "submitConnectionSms").mockRejectedValue(
            new Error("Account list changed"),
        );
        const connection = {
            id: 7,
            bank: "yandex_pay",
            kind: "web",
            status: "connected" as const,
            lastSync: null,
        };
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Sync now" }));
        await user.click(await screen.findByRole("radio", { name: "Second" }));
        await user.click(screen.getByRole("button", { name: "Continue" }));
        expect(await screen.findByText(/Account list changed/)).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByLabelText("SMS code")).toHaveValue("");
    });

    it("formats Yandex Pay SMS codes and submits digits only", async () => {
        const yandexPay = { ...connector, bank: "yandex_pay" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([yandexPay]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: smsChallenge,
        });
        const sms = vi.spyOn(useStore.getState(), "submitConnectionSms").mockResolvedValue({
            status: "awaiting_sms",
            challenge: payChallenge,
        });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        const input = await screen.findByLabelText("SMS code");
        expect(input).toHaveAttribute("inputmode", "numeric");
        expect(input).toHaveAttribute("maxlength", "7");
        expect(input).toHaveAttribute("placeholder", "000-000");
        expect(screen.getByRole("button", { name: "Resend SMS (01:00)" })).toBeDisabled();
        await user.type(input, "90a1");
        expect(input).toHaveValue("901");
        await user.type(input, "05");
        expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();
        await user.type(input, "37");
        expect(input).toHaveValue("901-053");
        expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled();
        fireEvent.change(input, { target: { value: "1234567" } });
        expect(input).toHaveValue("123-456");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        await waitFor(() => expect(sms).toHaveBeenCalledWith(7, "123456"));
    });

    it.each([
        { bank: "demo", challenge: smsChallenge, label: "SMS code" },
        { bank: "yandex_pay", challenge: undefined, label: "SMS code" },
        { bank: "yandex_pay", challenge: payChallenge, label: "Yandex Pay code" },
        { bank: "split", challenge: payChallenge, label: "Yandex Pay code" },
        {
            bank: "yandex_pay",
            challenge: { ...smsChallenge, kind: "pin" as const },
            label: "Yandex Pay PIN",
        },
    ])(
        "does not offer an ID-to-Pay switch for $bank / $label",
        async ({ bank, challenge, label }) => {
            vi.spyOn(api, "connectionsAvailable").mockResolvedValue([{ ...connector, bank }]);
            vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
                status: "awaiting_sms",
                ...(challenge && { challenge }),
            });
            const { user } = renderUI(
                <ConnectionDialog
                    account={account}
                    connection={{ id: 7, bank, kind: "web", status: "connected", lastSync: null }}
                    onClose={vi.fn()}
                />,
            );
            await user.click(await screen.findByText("Sync now"));
            const input = await screen.findByLabelText(label);
            expect(input).toBeVisible();
            expect(input.inputMode).toBe(bank === "demo" ? "" : "numeric");
            expect(
                screen.queryByRole("button", { name: /Use [46]-digit/ }),
            ).not.toBeInTheDocument();
        },
    );

    it("switches a repeated ID prompt to a four-digit Pay code without changing challenge identity", async () => {
        const bank = { ...connector, bank: "yandex_pay" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([bank]);
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: smsChallenge,
            challengeId: "id",
        });
        const sms = vi.spyOn(useStore.getState(), "submitConnectionSms").mockResolvedValue({
            status: "awaiting_sms",
            challenge: smsChallenge,
            challengeId: "pay",
        });
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 7,
                    bank: bank.bank,
                    kind: "web",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        await user.click(await screen.findByText("Sync now"));
        const confirm = () => screen.getByRole("button", { name: "Confirm" });
        await user.type(await screen.findByLabelText("SMS code"), "1234");
        expect(confirm()).toBeDisabled();
        await user.type(screen.getByLabelText("SMS code"), "56");
        await user.click(confirm());
        expect(sms).toHaveBeenCalledWith(7, "123456", "id");
        const pay = () => screen.getByRole("button", { name: "Use 4-digit Yandex Pay code" });
        await user.click(pay());
        expect(screen.getByText(payChallenge.prompt)).toBeVisible();
        expect(screen.queryByText(/Resend SMS/)).toBeNull();
        await user.type(screen.getByLabelText("Yandex Pay code"), "012");
        expect(confirm()).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Use 6-digit Yandex ID code" }));
        expect(screen.getByLabelText("SMS code")).toHaveValue("");
        await user.click(pay());
        const field = screen.getByLabelText("Yandex Pay code");
        expect(field).toHaveAttribute("maxlength", "4");
        await user.type(field, "0123");
        expect(field).toHaveValue("0123");
        await user.click(confirm());
        expect(sms).toHaveBeenLastCalledWith(7, "0123", "pay");
        expect(await screen.findByLabelText("SMS code")).toHaveValue("");
    });

    it("requires a separate year choice before continuing a Pay feed", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank: "yandex_pay" },
        ]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challengeId: "year-choice",
            challenge: {
                ...payChallenge,
                kind: "year",
                codeLength: null,
                prompt: "Check the year",
                accounts: ["Use 2026", "Stop"],
            },
        });
        const submit = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValue({ status: "connected", inserted: 2, skipped: 0 });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        const next = await screen.findByRole("button", { name: "Continue" });
        expect(next).toBeDisabled();
        expect(screen.queryByLabelText("SMS code")).toBeNull();
        await user.click(screen.getByRole("radio", { name: "Use 2026" }));
        await user.click(next);
        expect(submit).toHaveBeenCalledWith(7, "1", "year-choice");
    });

    it("requests a new Pay SMS only on explicit action and rotates the challenge", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank: "yandex_pay" },
        ]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: payChallenge,
            challengeId: "initial",
        });
        const prompt = "Your Yandex Pay code expired. Select Resend SMS to request a new code.";
        const sms = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: { ...payChallenge, prompt, canResend: true },
                challengeId: "expired",
            })
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: payChallenge,
                challengeId: "fresh",
            })
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: { ...payChallenge, kind: "pin" },
            });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        await user.type(await screen.findByLabelText("Yandex Pay code"), "1234");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(await screen.findByText(prompt)).toBeVisible();
        expect(sms).toHaveBeenCalledTimes(1);
        expect(screen.queryByLabelText("Yandex Pay code")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Resend SMS" }));
        expect(sms).toHaveBeenLastCalledWith(7, "__resend_yandex_code__", "expired");
        const next = await screen.findByLabelText("Yandex Pay code");
        expect(next).toHaveValue("");
        await user.type(next, "0123");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(sms).toHaveBeenLastCalledWith(7, "0123", "fresh");
    });

    it.each([true, false, "saved"])(
        "keeps SMS separate from PIN retention (%s)",
        async (remember) => {
            const key = `yandex-pin:${useStore.getState().user?.id}:yandex_pay:7`;
            if (remember === "saved") localStorage.setItem(key, "0987");
            const yandexPay = { ...connector, bank: "yandex_pay" };
            vi.spyOn(api, "connectionsAvailable").mockResolvedValue([yandexPay]);
            vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
            vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
            vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
                status: "awaiting_sms",
                challenge: payChallenge,
            });
            const sms = vi.spyOn(useStore.getState(), "submitConnectionSms").mockResolvedValue({
                status: "awaiting_sms",
                challenge: { ...payChallenge, kind: "pin", prompt: "Enter your Yandex Pay PIN." },
            });
            const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
            await user.type(await screen.findByLabelText("Login"), "alice");
            await user.clear(screen.getByLabelText("Bank account"));
            await user.type(screen.getByLabelText("Bank account"), "40817");
            await user.click(screen.getByRole("button", { name: "Connect & sync" }));

            expect(
                await screen.findByText("Enter the 4-digit code sent by Yandex Pay."),
            ).toBeVisible();
            const input = screen.getByLabelText("Yandex Pay code");
            expect(input).toHaveAttribute("maxlength", "4");
            expect(input).toHaveAttribute("placeholder", "0000");
            await user.type(input, "123");
            expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();
            await user.type(input, "4");
            expect(input).toHaveValue("1234");
            expect(screen.queryByRole("button", { name: /Resend SMS/ })).not.toBeInTheDocument();
            const timer = vi.spyOn(window, "setTimeout");
            try {
                await user.click(screen.getByRole("button", { name: "Confirm" }));
                await waitFor(() => expect(sms).toHaveBeenCalledWith(7, "1234"));
                expect(sms).toHaveBeenCalledTimes(1);
                expect(localStorage.getItem(key)).toBeNull();
                expect(await screen.findByText("Enter your Yandex Pay PIN.")).toBeVisible();
                const pin = screen.getByLabelText("Yandex Pay PIN");
                expect(pin).toHaveValue("");
                expect(pin).toHaveAttribute("type", "password");
                expect(pin).toHaveAttribute("maxlength", "4");
                expect(
                    timer.mock.calls.filter((call) => String(call[0]).includes("setResendSeconds")),
                ).toHaveLength(0);
                const choice = screen.getByRole("checkbox", {
                    name: "Remember PIN for future syncs (encrypted on the server)",
                });
                expect(choice).toBeChecked();
                if (remember === false) await user.click(choice);
                await user.type(pin, "0123");
                await user.click(screen.getByRole("button", { name: "Confirm" }));
                await waitFor(() =>
                    expect(sms).toHaveBeenLastCalledWith(
                        7,
                        remember === false ? "0123" : "remember:0123",
                    ),
                );
                expect(localStorage.getItem(key)).toBeNull();
                await waitFor(() => expect(screen.getByRole("checkbox")).toBeChecked());
            } finally {
                timer.mockRestore();
            }
        },
    );

    it("removes CAPTCHA controls until the refresh completes", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank: "yandex_pay" },
        ]);
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: captchaChallenge(null),
        });
        let finishSync: (result: SyncResult) => void = () => undefined;
        const pending = new Promise<SyncResult>((resolve) => {
            finishSync = resolve;
        });
        const submit = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockReturnValue(pending);
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 7,
                    bank: "yandex_pay",
                    kind: "web",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        await user.click(await screen.findByRole("button", { name: "Sync now" }));
        await user.dblClick(await screen.findByRole("button", { name: "Show another CAPTCHA" }));
        expect(submit).toHaveBeenCalledTimes(1);
        expect(screen.getByText("Syncing…")).toBeVisible();
        expect(screen.queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
        finishSync({ status: "awaiting_sms", challenge: smsChallenge });
        expect(await screen.findByLabelText("SMS code")).toBeVisible();
    });

    it("renders a Yandex CAPTCHA challenge", async () => {
        const yandexPay = { ...connector, bank: "yandex_pay" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([yandexPay]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: captchaChallenge("https://ext.captcha.yandex.net/image?key=test"),
        });
        vi.spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: captchaChallenge("https://ext.captcha.yandex.net/image?key=next"),
            })
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challenge: captchaChallenge(null),
            });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        expect(await screen.findByRole("img", { name: "Yandex CAPTCHA" })).toHaveAttribute(
            "src",
            "https://ext.captcha.yandex.net/image?key=test",
        );
        expect(screen.getByRole("button", { name: "Confirm" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Show another CAPTCHA" }));
        await waitFor(() =>
            expect(useStore.getState().submitConnectionSms).toHaveBeenLastCalledWith(
                7,
                "__refresh_captcha__",
            ),
        );
        expect(await screen.findByText("A new CAPTCHA is shown.")).toBeInTheDocument();
        await user.type(screen.getByLabelText("CAPTCHA"), "wrong");
        expect(screen.getByRole("button", { name: "Confirm" })).toBeEnabled();
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(await screen.findByText(/Yandex issued a new CAPTCHA/)).toBeInTheDocument();
        expect(screen.queryByText(/captcha:https:/)).not.toBeInTheDocument();
        expect(screen.queryByRole("img", { name: "Yandex CAPTCHA" })).not.toBeInTheDocument();
        expect(screen.getByLabelText("CAPTCHA")).toHaveValue("");
        await user.type(screen.getByLabelText("CAPTCHA"), "next answer");
        expect(screen.queryByText(/Yandex issued a new CAPTCHA/)).not.toBeInTheDocument();
    });

    it("moves from CAPTCHA to a Yandex code challenge without a rejection error", async () => {
        const yandexPay = { ...connector, bank: "yandex_pay" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([yandexPay]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challenge: captchaChallenge("https://ext.captcha.yandex.net/image?key=test"),
        });
        vi.spyOn(useStore.getState(), "submitConnectionSms").mockResolvedValue({
            status: "awaiting_sms",
            challenge: smsChallenge,
        });
        const { container, unmount, user } = renderUI(
            <ConnectionDialog account={account} onClose={vi.fn()} />,
        );
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        await user.type(await screen.findByLabelText("CAPTCHA"), "answer");
        vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"] });
        try {
            const clearTimer = vi.spyOn(window, "clearTimeout");
            await act(async () => fireEvent.click(screen.getByRole("button", { name: "Confirm" })));
            expect(screen.getByText("Enter the code sent by Yandex via SMS.")).toBeInTheDocument();
            expect(screen.getByLabelText("SMS code")).toBeInTheDocument();
            expect(screen.queryByText(/rejected/)).not.toBeInTheDocument();
            expect(container.querySelector(".t-danger")).toBeNull();
            expect(screen.getByRole("button", { name: "Resend SMS (01:00)" })).toBeDisabled();
            await act(() => vi.advanceTimersByTimeAsync(1000));
            expect(clearTimer).toHaveBeenCalled();
            expect(screen.getByRole("button", { name: "Resend SMS (00:59)" })).toBeDisabled();
            for (let second = 0; second < 59; second += 1) {
                await act(() => vi.advanceTimersByTimeAsync(1000));
            }
            expect(vi.getTimerCount()).toBe(0);
            const enabledResend = screen.getByRole("button", { name: "Resend SMS" });
            expect(enabledResend).toBeEnabled();
            await act(async () => fireEvent.click(enabledResend));
            expect(useStore.getState().submitConnectionSms).toHaveBeenLastCalledWith(
                7,
                "__resend_yandex_code__",
            );
            expect(screen.queryByText(/rejected/)).not.toBeInTheDocument();
            expect(screen.queryByText(/code:Enter/)).not.toBeInTheDocument();
            expect(screen.getByRole("button", { name: "Resend SMS (01:00)" })).toBeDisabled();
            const timersBeforeUnmount = vi.getTimerCount();
            expect(timersBeforeUnmount).toBeGreaterThan(0);
            unmount();
            expect(vi.getTimerCount()).toBe(timersBeforeUnmount - 1);
        } finally {
            vi.useRealTimers();
        }
    });

    it("saves a changed bank reference and unlinks an existing connection", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 9,
                    bank: "demo",
                    kind: "web",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={close}
            />,
        );
        await screen.findByText("connected");
        await user.clear(await screen.findByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "new-ref");
        await user.click(screen.getByRole("button", { name: "Save bank account" }));
        await waitFor(() => expect(patch).toHaveBeenCalledWith(1, { bankRef: "new-ref" }));
        await user.click(screen.getByRole("button", { name: "Unlink account" }));
        await waitFor(() => expect(patch).toHaveBeenCalledWith(1, { connectionId: 0 }));
        expect(close).toHaveBeenCalled();
    });

    it("saves a dirty bank reference before syncing an existing connection", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const sync = vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "connected",
            inserted: 0,
            skipped: 0,
        });
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 9,
                    bank: "demo",
                    kind: "web",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        await screen.findByLabelText("Bank account");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "new-ref");
        await user.click(screen.getByRole("button", { name: "Sync now" }));

        await waitFor(() => expect(patch).toHaveBeenCalledWith(1, { bankRef: "new-ref" }));
        expect(sync).toHaveBeenCalledWith(9);
    });

    it("reuses an existing login and shows the full sync outcome", async () => {
        seed({
            accounts: [account],
            connections: [{ id: 12, bank: "demo", kind: "web" }],
        });
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        const create = vi.spyOn(useStore.getState(), "createConnection");
        const patch = vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "connected",
            inserted: 2,
            skipped: 3,
            accounts: [
                {
                    accountId: 1,
                    inserted: 1,
                    skipped: 1,
                    batchId: null,
                    dateFrom: null,
                    dateTo: null,
                },
                {
                    accountId: 2,
                    inserted: 1,
                    skipped: 2,
                    batchId: null,
                    dateFrom: null,
                    dateTo: null,
                },
            ],
            unmappedTails: [{ tail: "9999", rows: 2 }],
        });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await screen.findByText(/Connects to Demo Bank/);
        await user.click(screen.getByRole("button", { name: /Bank login/ }));
        await user.click(await screen.findByText("Demo Bank login #12"));
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "new-ref");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        await screen.findByText(/2 new, 3 duplicates skipped across 2 accounts/);
        expect(create).not.toHaveBeenCalled();
        expect(patch).toHaveBeenCalledWith(1, { connectionId: 12, bankRef: "new-ref" });
        expect(screen.getByText(/Cards not bound to any account: \*9999/)).toBeInTheDocument();
    });

    it("only offers logins made with the very same connector", async () => {
        seed({
            accounts: [account],
            connections: [
                { id: 12, bank: "demo", kind: "web" },
                { id: 13, bank: "demo", kind: "api" },
                { id: 14, bank: "other", kind: "web" },
            ],
        });
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await screen.findByText(/Connects to Demo Bank/);
        await user.click(screen.getByRole("button", { name: /Bank login/ }));
        const offered = (await screen.findAllByRole("option")).map((o) => o.textContent);
        expect(offered).toEqual(["New login…", "Demo Bank login #12"]);
    });

    it("makes the user pick a bank when several connectors are available", async () => {
        const other = { ...connector, bank: "other", kind: "web", label: "Other Bank" };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector, other]);
        renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await waitFor(() => expect(api.connectionsAvailable).toHaveBeenCalled());
        // nothing preselected: no connector blurb, no credential fields, nothing to submit
        expect(screen.queryByText(/Connects to/)).not.toBeInTheDocument();
        expect(screen.queryByLabelText("Login")).not.toBeInTheDocument();
        expect(screen.getByRole("button", { name: "Connect & sync" })).toBeDisabled();
        expect(screen.getByText("Pick a bank")).toBeInTheDocument();
    });

    it("does not treat whitespace-only credentials or bank references as complete", async () => {
        const twoAccountFields = {
            ...connector,
            accountParams: [
                ...connector.accountParams,
                { name: "routing", label: "Routing", required: true },
            ],
        };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([twoAccountFields]);
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await screen.findByLabelText("Login");
        const connect = screen.getByRole("button", { name: "Connect & sync" });
        await user.type(screen.getByLabelText("Login"), "   ");
        expect(connect).toBeDisabled();
        await user.clear(screen.getByLabelText("Login"));
        await user.type(screen.getByLabelText("Login"), "alice");
        expect(connect).toBeDisabled();
        await user.type(screen.getByLabelText("Routing"), "route");
        expect(connect).not.toBeDisabled();
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "   ");
        expect(connect).toBeDisabled();
    });

    it("keeps a usable saved bank reference visible when its connector is unavailable", async () => {
        seed({ accounts: [{ ...account, bankRef: "40817" }] });
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([]);
        renderUI(
            <ConnectionDialog
                account={{ ...account, bankRef: "40817" }}
                connection={{
                    id: 9,
                    bank: "removed-bank",
                    kind: "api",
                    status: "disconnected",
                    lastSync: null,
                    lastError: "Connector was removed",
                }}
                onClose={vi.fn()}
            />,
        );
        expect(await screen.findByText("40817")).toBeInTheDocument();
        expect(screen.queryByLabelText("Bank account")).not.toBeInTheDocument();
        expect(screen.getByText("Connector was removed")).toBeInTheDocument();
    });

    it("keeps OTP open after rejection, cancels it on close, and retries sync errors", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const sync = vi
            .spyOn(useStore.getState(), "syncConnection")
            .mockResolvedValueOnce({ status: "awaiting_sms" })
            .mockRejectedValueOnce(new Error("network"));
        vi.spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValueOnce({ status: "awaiting_sms" })
            .mockResolvedValueOnce({ status: "awaiting_sms", message: "" })
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                message: "Wrong code",
                cancelRunId: "rotated",
            });
        const cancel = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await screen.findByLabelText("Login");
        await user.type(screen.getByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "ref");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        await user.type(await screen.findByLabelText("SMS code"), "bad");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(
            await screen.findByText("The bank rejected the code — try again."),
        ).toBeInTheDocument();
        await user.type(screen.getByLabelText("SMS code"), "next");
        expect(screen.getByText("The bank rejected the code — try again.")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(
            await screen.findByText("The bank rejected the code — try again."),
        ).toBeInTheDocument();
        await user.type(screen.getByLabelText("SMS code"), "final");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(await screen.findByText("Wrong code")).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Cancel" }));
        await waitFor(() => expect(cancel).toHaveBeenCalledWith(7, "rotated"));

        const ready = renderUI(
            <ConnectionDialog
                account={account}
                connection={{ id: 9, bank: "demo", kind: "web", status: "error", lastSync: null }}
                onClose={vi.fn()}
            />,
        );
        await screen.findByText("error");
        await ready.user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(await screen.findByText("Error: network")).toBeInTheDocument();
        await ready.user.click(screen.getByRole("button", { name: "Retry" }));
        await waitFor(() => expect(sync).toHaveBeenCalledWith(9));
    });

    it("reports loading, saving, unlinking, and disconnecting failures", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        const patch = vi
            .spyOn(useStore.getState(), "patchAccount")
            .mockRejectedValue(new Error("offline"));
        vi.spyOn(useStore.getState(), "deleteConnection").mockRejectedValue(new Error("offline"));
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 9,
                    bank: "demo",
                    kind: "web",
                    status: "disconnected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        await screen.findByText("disconnected");
        await screen.findByLabelText("Bank account");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "changed");
        await user.click(screen.getByRole("button", { name: "Save bank account" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to save bank account" }),
            ),
        );
        await user.click(screen.getByRole("button", { name: "Unlink account" }));
        await user.click(screen.getByRole("button", { name: "Disconnect bank" }));
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to disconnect" }),
            ),
        );
        expect(patch).toHaveBeenCalledWith(1, { connectionId: 0 });
    });

    it("notifies when the bank list cannot be loaded", async () => {
        const notify = vi.spyOn(useStore.getState(), "notify");
        vi.spyOn(api, "connectionsAvailable").mockRejectedValue(new Error("unavailable"));
        renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await waitFor(() =>
            expect(notify).toHaveBeenCalledWith(
                expect.objectContaining({ title: "Failed to load banks" }),
            ),
        );
    });

    it("shows connection creation failures and stops the busy state", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([connector]);
        vi.spyOn(useStore.getState(), "createConnection").mockRejectedValue(
            new Error("credentials rejected"),
        );
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));

        expect(await screen.findByText("Error: credentials rejected")).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByLabelText("Login")).toHaveValue("alice");
    });
});

const manualPeriods = {
    today: "2024-03-06",
    timezone: "Europe/Moscow",
    last_7_days: "2024-02-29",
    last_30_days: "2024-02-06",
    this_month: "2024-03-01",
    last_month: "2024-02-01",
    last_month_end: "2024-02-29",
    last_3_months: "2024-01-01",
    this_year: "2024-01-01",
};

describe("Manual sync", () => {
    beforeEach(() => {
        resetStore();
        seed({ accounts: [account] });
        vi.clearAllMocks();
    });
    it.each([
        [18, "Piggy"],
        [1, "Checking"],
    ] as const)("keeps T-Bank account %i selected after Reset", async (id, name) => {
        const bank = "tbank";
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank, manualPeriods },
        ]);
        const sync = vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "connected",
            inserted: 1,
            skipped: 0,
            periods: [
                {
                    accountId: id,
                    requested: { start: manualPeriods.today, end: manualPeriods.today },
                    outcome: "partial",
                },
            ],
        });
        const { user } = renderUI(
            <ConnectionDialog
                account={{ ...account, id, name }}
                connection={{ id: 7, bank, kind: "web", status: "connected", lastSync: null }}
                onClose={vi.fn()}
            />,
        );
        expect(await screen.findByText(`Only ${name} will sync.`)).toBeVisible();
        await user.click(screen.getByRole("button", { name: "All time" }));
        await user.click(screen.getByRole("button", { name: "Reset" }));
        expect(screen.getByLabelText("Sync period")).toHaveValue("06.03.2024 — 06.03.2024");
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(sync).toHaveBeenCalledWith(
            7,
            { kind: "custom", start: manualPeriods.today, end: manualPeriods.today },
            expect.any(String),
            id,
        );
        expect(await screen.findByText(new RegExp(`${name} · 2024-03-06`))).toBeVisible();
    });
    it("allows editing the T-Bank period before connector capabilities arrive", async () => {
        const bank = "tbank";
        let resolve!: (value: Awaited<ReturnType<typeof api.connectionsAvailable>>) => void;
        vi.spyOn(api, "connectionsAvailable").mockReturnValue(
            new Promise((done) => {
                resolve = done;
            }),
        );
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{ id: 7, bank, kind: "web", status: "connected", lastSync: null }}
                onClose={vi.fn()}
            />,
        );
        const submit = screen.getByRole("button", { name: "Sync now" });
        expect(submit).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "Last week" }));
        await act(async () => resolve([{ ...connector, bank, manualPeriods }]));
        expect(screen.getByLabelText("Sync period")).toHaveValue("29.02.2024 — 06.03.2024");
        expect(submit).toBeEnabled();
    });
    it("never falls back to a connection-wide T-Bank request without a calendar", async () => {
        const bank = "tbank";
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([{ ...connector, bank }]);
        const sync = vi.spyOn(useStore.getState(), "syncConnection");
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{ id: 7, bank, kind: "web", status: "connected", lastSync: null }}
                onClose={vi.fn()}
            />,
        );
        expect(await screen.findByText(/does not support account-specific sync/)).toBeVisible();
        const submit = screen.getByRole("button", { name: "Sync now" });
        expect(submit).toBeDisabled();
        await user.click(submit);
        expect(sync).not.toHaveBeenCalled();
    });
    it("edits digits in place and applies shortcuts without starting a sync", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([{ ...connector, manualPeriods }]);
        const sync = vi.spyOn(useStore.getState(), "syncConnection");
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        const input = await screen.findByLabelText<HTMLInputElement>("Sync period");
        const shortcut = (name: string) => screen.getByRole("button", { name });
        expect(shortcut("Last day")).toHaveAttribute("aria-pressed", "true");
        expect(screen.queryByRole("button", { name: "Last hour" })).toBeNull();
        await user.click(shortcut("Last year"));
        expect(input).toHaveValue("07.03.2023 — 06.03.2024");
        await user.click(shortcut("Last day"));
        expect(input).toHaveValue("06.03.2024 — 06.03.2024");
        await user.click(input);
        input.setSelectionRange(6, 10);
        await user.keyboard("2023");
        input.setSelectionRange(3, 5);
        await user.keyboard("12");
        expect(input).toHaveValue("06.12.2023 — 06.03.2024");
        await user.keyboard("{Backspace}");
        expect(input).toHaveValue("06.1.2023 — 06.03.2024");
        input.setSelectionRange(3, 3);
        await user.keyboard("{Delete}");
        expect(input).toHaveValue("06..2023 — 06.03.2024");
        await user.clear(input);
        await user.paste("01.01.2024 — 05.03.2024");
        expect(input).toHaveValue("01.01.2024 — 05.03.2024");
        await user.click(shortcut("Reset"));
        expect(input).toHaveValue("");
        expect(sync).not.toHaveBeenCalled();
    });
    const fns = { ...connector, bank: "fns", kind: "playwright", manualPeriods, accountParams: [] };
    it.each(["Standard", "All time"])("submits FNS %s without an account", async (choice) => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([fns]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 8 });
        const sync = vi
            .spyOn(useStore.getState(), "syncConnection")
            .mockResolvedValue({ status: "awaiting_sms" });
        const { user } = renderUI(<ConnectionDialog account={null} onClose={vi.fn()} />);
        const input = await screen.findByLabelText("Sync period");
        expect(input).toHaveValue("");
        await user.type(screen.getByLabelText("Phone number"), "+70000000000");
        await user.click(screen.getByRole("checkbox", { name: /I consent/ }));
        const connect = screen.getByRole("button", { name: "Connect & sync" });
        if (choice === "Standard") {
            await user.click(connect);
            expect(sync).toHaveBeenCalledExactlyOnceWith(8);
            return;
        }
        await user.type(input, "0101");
        expect(connect).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "All time" }));
        await user.click(connect);
        expect(sync).toHaveBeenCalledExactlyOnceWith(
            8,
            { kind: "custom", start: "2000-01-01", end: manualPeriods.today },
            expect.any(String),
        );
    });
    it("sends both custom boundaries when syncing an existing FNS connection", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([fns]);
        const sync = vi
            .spyOn(useStore.getState(), "syncConnection")
            .mockResolvedValue({ status: "awaiting_sms" });
        const { user } = renderUI(
            <ConnectionDialog
                account={null}
                connection={{
                    id: 8,
                    bank: "fns",
                    kind: "playwright",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        const input = await screen.findByLabelText("Sync period");
        await user.click(input);
        await user.paste("28.02.2024 — 01.03.2024");
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(sync).toHaveBeenCalledExactlyOnceWith(
            8,
            { kind: "custom", start: "2024-02-28", end: "2024-03-01" },
            expect.any(String),
        );
    });
    it.each(["tbank", "yandex_pay", "split"])(
        "sets a broad explicit range for %s without claiming coverage",
        async (bank) => {
            vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
                { ...connector, bank, manualPeriods },
            ]);
            vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
            vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
            const sync = vi
                .spyOn(useStore.getState(), "syncConnection")
                .mockResolvedValue({ status: "awaiting_sms" });
            const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
            await user.type(await screen.findByLabelText("Login"), "test");
            await user.click(screen.getByRole("button", { name: "All time" }));
            expect(screen.getByLabelText("Sync period")).toHaveValue("01.01.2000 — 06.03.2024");
            expect(screen.getByText(/only part of its history/)).toBeVisible();
            expect(screen.queryByText(`Only ${account.name} will sync.`) !== null).toBe(
                bank === "tbank",
            );
            expect(sync).not.toHaveBeenCalled();
            await user.click(screen.getByRole("button", { name: "Connect & sync" }));
            expect(sync).toHaveBeenCalledWith(
                7,
                { kind: "custom", start: "2000-01-01", end: manualPeriods.today },
                expect.any(String),
                ...(bank === "tbank" ? [account.id] : []),
            );
        },
    );
    it("resets manual dates when the user changes banks", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods },
            { ...connector, manualPeriods, bank: "other", label: "Other Bank" },
        ]);
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.click(await screen.findByText("Pick a bank"));
        await user.click(await screen.findByRole("option", { name: "Demo Bank" }));
        const picker = await screen.findByLabelText("Sync period");
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        expect(screen.queryByLabelText("From")).toBeNull();
        expect(screen.queryByText(/Find the first gap/)).toBeNull();
        expect(picker).toHaveValue("01.02.2024 — 29.02.2024");
        await user.click(screen.getByRole("button", { name: /Bank.*Demo Bank/ }));
        await user.click(await screen.findByRole("option", { name: "Other Bank" }));
        expect(screen.getByLabelText("Sync period")).toHaveValue("06.03.2024 — 06.03.2024");
    });
    it("sends an archive intent without dates or preview on repeat sync", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, archiveSync: true },
        ]);
        const preview = vi.spyOn(api, "previewSync");
        const sync = vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "connected",
            inserted: 1,
            skipped: 0,
            dateFrom: "2024-01-31",
            dateTo: "2024-01-31",
            periods: [
                {
                    accountId: 1,
                    requested: { start: "2018-01-01", end: "2024-03-06" },
                    outcome: "complete",
                },
            ],
        });
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 7,
                    bank: "demo",
                    kind: "web",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        const picker = await screen.findByLabelText("Sync period");
        expect(picker).toHaveValue("06.03.2024 — 06.03.2024");
        await user.click(await screen.findByRole("button", { name: "All time" }));
        expect(screen.getByText(/confirm the start/)).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(sync).toHaveBeenCalledWith(7, { kind: "all_available" }, expect.any(String));
        expect(preview).not.toHaveBeenCalled();
        expect(await screen.findByText(/2018-01-01 — 2024-03-06: Complete/)).toHaveClass(
            "t-secondary",
        );
        expect(screen.getByText(/Transaction dates:/)).toBeVisible();
        expect(screen.getByText(/Source #1 · 2018/)).toBeVisible();
    });
    it("asks for an optional masked T-Bank phrase after SMS", async () => {
        const tbank = { ...connector, bank: "tbank", manualPeriods };
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([tbank]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challengeId: "first",
        });
        const sms = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challengeId: "second",
                challenge: {
                    ...smsChallenge,
                    kind: "phrase",
                    prompt: "Enter your T-Bank security phrase.",
                    codeLength: null,
                    canResend: false,
                },
            })
            .mockResolvedValueOnce({ status: "awaiting_sms", challengeId: "retry" });
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "alice");
        await user.clear(screen.getByLabelText("Bank account"));
        await user.type(screen.getByLabelText("Bank account"), "40817");
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        await user.type(await screen.findByLabelText("SMS code"), "123456");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        const phrase = await screen.findByLabelText("T-Bank security phrase");
        expect(phrase).toHaveAttribute("type", "password");
        expect(phrase).toHaveValue("");
        expect(screen.queryByText(/Resend SMS/)).toBeNull();
        const next = screen.getByRole("button", { name: "Continue" });
        expect(next).toBeDisabled();
        await user.type(phrase, "Мой ответ 42");
        await user.click(next);
        expect(sms).toHaveBeenLastCalledWith(7, "Мой ответ 42", "second");
    });

    it.each([0, 1])(
        "freezes an initial T-Bank week through rotating questions (%i inserted)",
        async (inserted) => {
            vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
                { ...connector, bank: "tbank", manualPeriods },
            ]);
            vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({ id: 7 });
            vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
            const sync = vi
                .spyOn(useStore.getState(), "syncConnection")
                .mockResolvedValue({ status: "awaiting_sms", challengeId: "first" });
            const requested = { start: "2024-02-29", end: "2024-03-06" };
            const sms = vi
                .spyOn(useStore.getState(), "submitConnectionSms")
                .mockResolvedValueOnce({ status: "awaiting_sms", challengeId: "second" })
                .mockResolvedValueOnce({
                    status: "connected",
                    inserted,
                    skipped: 0,
                    periods: [
                        { accountId: 1, requested, outcome: "partial" },
                        { accountId: 2, requested, outcome: "empty" },
                    ],
                });
            const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
            await user.type(await screen.findByLabelText("Login"), "test");
            expect(screen.getByRole("button", { name: "All time" })).toBeEnabled();
            await user.click(await screen.findByRole("button", { name: "Last week" }));
            expect(screen.getByLabelText("Sync period")).toHaveValue("29.02.2024 — 06.03.2024");
            await user.click(screen.getByRole("button", { name: "Connect & sync" }));
            expect(sync).toHaveBeenCalledWith(
                7,
                { kind: "custom", ...requested },
                expect.any(String),
                account.id,
            );
            for (const id of ["first", "second"]) {
                await user.type(await screen.findByLabelText("SMS code"), "1234");
                expect(screen.getByText(/Requested: 2024-02-29/)).toBeVisible();
                await user.click(screen.getByRole("button", { name: "Confirm" }));
                expect(sms).toHaveBeenLastCalledWith(7, "1234", id);
            }
            expect(
                await screen.findByText(
                    inserted
                        ? /Partial — some transactions may be missing/
                        : /Partial — no transactions were imported. The bank did not confirm an empty period./,
                ),
            ).toHaveClass("t-warning");
            expect(screen.queryByText(/Requested:/)).toBeNull();
            expect(screen.getByText(/No transactions in this period/)).toHaveClass("t-secondary");
            expect(screen.getByText(/Source #2 · 2024/)).toBeVisible();
            expect(screen.queryByText(`Only ${account.name} will sync.`)).toBeNull();
        },
    );
    it("previews linked sources before sync and invalidates dates on edits", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, verifiedRefresh: true },
        ]);
        const preview = vi
            .spyOn(api, "previewSync")
            .mockRejectedValueOnce(new Error("No verified baseline for #2"))
            .mockResolvedValue([
                { accountId: 1, requested: null },
                { accountId: 2, requested: { start: "2024-03-02", end: "2024-03-04" } },
            ]);
        const sync = vi
            .spyOn(useStore.getState(), "syncConnection")
            .mockResolvedValue({ status: "connected", inserted: 0, skipped: 0 });
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{
                    id: 7,
                    bank: "demo",
                    kind: "web",
                    status: "connected",
                    lastSync: null,
                }}
                onClose={vi.fn()}
            />,
        );
        const picker = await screen.findByLabelText("Sync period");
        await user.click(await screen.findByRole("button", { name: "Incremental refresh" }));
        expect(screen.getByText(/Recheck recent verified days/)).toBeVisible();
        await user.type(screen.getByLabelText("Bank account"), "1");
        expect(screen.getByText(/Save the bank account before previewing dates/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Preview dates" })).toBeDisabled();
        await user.type(screen.getByLabelText("Bank account"), "{Backspace}");
        const show = () => screen.getByRole("button", { name: "Preview dates" });
        await user.click(show());
        expect(preview).toHaveBeenCalledWith(7, { kind: "incremental" });
        expect(await screen.findByRole("alert")).toHaveTextContent("No verified baseline for #2");
        await user.click(await screen.findByRole("button", { name: "Fill next gap" }));
        expect(screen.queryByRole("alert")).toBeNull();
        expect(show()).toBeDisabled();
        expect(screen.getByText(/Choose both dates/)).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Open calendar" }));
        expect(await screen.findByRole("button", { name: "7 March 2024" })).toBeDisabled();
        await user.click(screen.getByRole("button", { name: "1 March 2024" }));
        await user.click(screen.getByRole("button", { name: "6 March 2024" }));
        expect(picker).toHaveValue("01.03.2024 — 06.03.2024");
        expect(screen.getByText(/Find the first gap within/)).toBeVisible();
        await user.click(show());
        expect(await screen.findByText(/Source #1: Already covered/)).toBeVisible();
        expect(screen.getByText(/Preview \(Europe\/Moscow\)/)).toBeVisible();
        expect(screen.getByText(/Source #2: 2024-03-02 — 2024-03-04/)).toBeVisible();
        await user.clear(picker);
        await user.keyboard("0103202405032024");
        expect(screen.queryByText(/Already covered/)).toBeNull();
        await user.click(show());
        expect(sync).not.toHaveBeenCalled();
        await user.click(await screen.findByRole("button", { name: "Sync now" }));
        expect(screen.queryByText(/Already covered/)).toBeNull();
        expect(sync).toHaveBeenCalledWith(
            7,
            { kind: "next_gap", start: "2024-03-01", end: "2024-03-05" },
            expect.any(String),
        );
    });
    it("validates custom Yandex dates and retries the same day", async () => {
        const bank = "yandex_pay";
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank, manualPeriods },
        ]);
        const sync = vi
            .spyOn(useStore.getState(), "syncConnection")
            .mockRejectedValueOnce(new Error("Bank unavailable"))
            .mockResolvedValueOnce({ status: "connected", inserted: 0, skipped: 0 });
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{ id: 7, bank, kind: "web", status: "connected", lastSync: null }}
                onClose={vi.fn()}
            />,
        );
        const picker = await screen.findByLabelText("Sync period");
        expect(picker).toHaveValue("06.03.2024 — 06.03.2024");
        expect(screen.queryByText("Incremental refresh")).toBeNull();
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        expect(picker).toHaveValue("01.02.2024 — 29.02.2024");
        const submit = screen.getByRole("button", { name: "Sync now" });
        for (const value of ["", "2902202428022024", "2902202407032024", "3102202401032024"]) {
            await user.clear(picker);
            if (value) await user.keyboard(value);
            expect(submit).toBeDisabled();
        }
        expect(screen.queryByRole("button", { name: "Previous month" })).toBeNull();
        await user.click(screen.getByRole("button", { name: "Open calendar" }));
        await user.click(await screen.findByRole("button", { name: "Previous month" }));
        const leapDay = await screen.findByRole("button", { name: "29 February 2024" });
        await user.click(leapDay);
        expect(picker).toHaveValue("29.02.2024");
        expect(submit).toBeDisabled();
        await user.click(leapDay);
        expect(picker).toHaveValue("29.02.2024 — 29.02.2024");
        await user.click(submit);
        expect(await screen.findByText(/Bank unavailable/)).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(sync).toHaveBeenCalledTimes(2);
        const key = sync.mock.calls[0]![2];
        expect(key).toMatch(/^[a-f0-9-]{36}$/);
        expect(sync).toHaveBeenLastCalledWith(
            7,
            {
                kind: "custom",
                start: "2024-02-29",
                end: "2024-02-29",
            },
            key,
        );
    });
});

describe("Background manual sync", () => {
    const connection = {
        id: 7,
        bank: "demo",
        kind: "web",
        status: "connected",
        lastSync: null,
    } as const;
    const run = {
        runId: "saved",
        stage: "running",
        sourceCount: 1,
        committedSources: 0,
        inserted: 3,
        skipped: 2,
        windows: { total: 3, committed: 1, last: null },
    } as const;
    beforeEach(() => {
        resetStore();
        seed({ accounts: [account] });
        vi.clearAllMocks();
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, backgroundSync: true },
        ]);
        vi.spyOn(useStore.getState(), "load").mockResolvedValue(null);
    });
    it("keeps the selected T-Bank account in background requests", async () => {
        const bank = "tbank";
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, bank, manualPeriods, backgroundSync: true },
        ]);
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        const send = vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue(run);
        const { user } = renderUI(
            <ConnectionDialog
                account={account}
                connection={{ ...connection, bank }}
                onClose={vi.fn()}
            />,
        );
        await user.click(await screen.findByRole("button", { name: "All time" }));
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(send).toHaveBeenCalledWith(
            7,
            expect.objectContaining({
                accountId: account.id,
                period: { kind: "custom", start: "2000-01-01", end: manualPeriods.today },
            }),
        );
    });
    it("requires explicit consent and keeps interval changes separate from manual sync", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, scheduleSync: true },
        ]);
        vi.spyOn(api, "syncSchedule").mockResolvedValue(null);
        const set = vi.spyOn(api, "setSyncSchedule").mockResolvedValue({
            hours: 6,
            timezone: "UTC",
            enabled: true,
            outcome: "scheduled",
            nextAt: "2026-03-01T12:00:00Z",
        });
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        const interval = await screen.findByRole("button", { name: /Automatic sync interval/ });
        await user.click(interval);
        await user.click(screen.getByRole("option", { name: "Every 6 hours" }));
        expect(set).not.toHaveBeenCalled();
        await user.click(screen.getByRole("button", { name: "Enable schedule" }));
        expect(set).toHaveBeenCalledWith(7, 6);
        expect(await screen.findByText(/Every 6 hours · Next/)).toBeVisible();
        const update = screen.getByRole("button", { name: "Update interval" });
        expect(update).toBeDisabled();
        await user.click(interval);
        await user.click(screen.getByRole("option", { name: "Every 24 hours" }));
        expect(update).toBeEnabled();
        set.mockRejectedValueOnce(new Error("private provider detail"));
        await user.click(update);
        expect(await screen.findByRole("alert")).toHaveTextContent("Schedule not confirmed");
        expect(screen.queryByText(/private provider/)).toBeNull();
        expect(screen.queryByText(/Every 6 hours · Next/)).toBeNull();
        expect(update).toBeDisabled();
        expect(screen.getByLabelText("Sync period")).toHaveValue("06.03.2024 — 06.03.2024");
    });
    it("shows a deferred slot without offering a second login", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, scheduleSync: true, backgroundSync: true },
        ]);
        vi.spyOn(api, "syncSchedule").mockResolvedValue({
            hours: 12,
            timezone: "UTC",
            enabled: true,
            outcome: "retry_wait",
            nextAt: "2026-03-01T12:00:00Z",
        });
        vi.spyOn(api, "syncProgress").mockResolvedValue({ ...run, stage: "retry_wait" });
        renderUI(<ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />);
        expect(await screen.findByText(/Check the automatic sync schedule/)).toBeVisible();
        expect(screen.queryByRole("progressbar")).toBeNull();
        expect(await screen.findByText(/Temporary read failure · Retry/)).toBeVisible();
        expect(screen.queryByRole("button", { name: "Resume sync" })).toBeNull();
        expect(screen.getByRole("button", { name: "Remove schedule" })).toBeEnabled();
    });
    it("does not claim scheduling is off after a lost response", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, scheduleSync: true },
        ]);
        vi.spyOn(api, "syncSchedule").mockResolvedValue(null);
        vi.spyOn(api, "setSyncSchedule").mockRejectedValue(new Error("timeout"));
        const remove = vi.spyOn(api, "deleteSyncSchedule").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Enable schedule" }));
        expect(await screen.findByText("Automatic sync status unknown.")).toBeVisible();
        expect(screen.queryByText("Automatic sync is off.")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Remove schedule" }));
        expect(remove).toHaveBeenCalledWith(7);
        expect(await screen.findByText("Automatic sync is off.")).toBeVisible();
    });
    it("keeps paused consent revocable even with scheduling disabled", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, scheduleSync: false },
        ]);
        vi.spyOn(api, "syncSchedule").mockResolvedValue({
            hours: 12,
            timezone: "UTC",
            enabled: false,
            outcome: "confirmation_required",
            nextAt: null,
        });
        const remove = vi
            .spyOn(api, "deleteSyncSchedule")
            .mockRejectedValueOnce(new Error("private"))
            .mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        expect(await screen.findByText(/Confirm access in Monori/)).toBeVisible();
        expect(screen.queryByRole("button", { name: /Automatic sync interval/ })).toBeNull();
        const button = screen.getByRole("button", { name: "Remove schedule" });
        await user.click(button);
        expect(await screen.findByRole("alert")).toHaveTextContent("Removal not confirmed");
        await user.click(button);
        expect(remove).toHaveBeenCalledWith(7);
        await waitFor(() =>
            expect(screen.queryByRole("region", { name: "Automatic sync" })).toBeNull(),
        );
    });
    it("reports a schedule load failure without assuming the timer is disabled", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, scheduleSync: true },
        ]);
        vi.spyOn(api, "syncSchedule").mockRejectedValue(new Error("internal failure"));
        renderUI(
            <ConnectionDialog
                account={account}
                connection={{ ...connection, status: "unrecognized" }}
                onClose={vi.fn()}
            />,
        );
        expect(await screen.findByRole("alert")).toHaveTextContent(
            "Could not check automatic sync",
        );
        expect(screen.getByText("unrecognized")).toHaveClass("tag_unknown");
        expect(screen.queryByText("Enable schedule")).toBeNull();
    });
    it("preserves saved windows on resume and stop failures", async () => {
        const last = {
            accountId: 1,
            requested: { start: "2024-02-01", end: "2024-02-29" },
            outcome: "complete",
        } as const;
        vi.spyOn(api, "syncProgress").mockResolvedValue({
            ...run,
            stage: "awaiting_user",
            windows: { ...run.windows, last },
        });
        const resume = vi
            .spyOn(useStore.getState(), "backgroundSync")
            .mockRejectedValue(new Error("Resume unavailable"));
        vi.spyOn(useStore.getState(), "cancelConnectionSync").mockRejectedValue(
            new Error("Cannot stop"),
        );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByText("Continue sign-in"));
        expect(await screen.findByText(/Resume unavailable/)).toBeVisible();
        expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
        await user.click(screen.getByText("Continue sign-in"));
        expect(resume.mock.calls).toEqual([
            [7, { runId: run.runId }],
            [7, { runId: run.runId }],
        ]);
        await user.click(screen.getByText("Stop sync"));
        expect(await screen.findByText(/Cannot stop/)).toBeVisible();
        expect(screen.getByText(/Last window: 2024-02-01 — 2024-02-29/)).toBeVisible();
    });
    it("starts a frozen period and polls until the terminal counters arrive", async () => {
        const key = crypto.randomUUID();
        vi.spyOn(crypto, "randomUUID").mockReturnValueOnce(key);
        const poll = vi
            .spyOn(api, "syncProgress")
            .mockResolvedValueOnce(null)
            .mockResolvedValue({ ...run, stage: "partial", committedSources: 1, inserted: 8 });
        const send = vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue(run);
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last week" }));
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(send).toHaveBeenCalledWith(7, {
            period: { kind: "custom", start: "2024-02-29", end: "2024-03-06" },
            key,
        });
        expect(await screen.findByText("Windows saved: 1 of 3")).toBeVisible();
        expect(screen.queryByText("Sync now")).toBeNull();
        expect(await screen.findByText(/8 saved/, {}, { timeout: 3000 })).toBeVisible();
        expect(screen.getByText(/Partial sync/)).toBeVisible();
        expect(poll).toHaveBeenCalledTimes(2);
        expect(screen.queryByText("Resume sync")).toBeNull();
    });
    it("sends a checkbox challenge once and restores Retry if the answer fails", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        const send = vi
            .spyOn(useStore.getState(), "backgroundSync")
            .mockResolvedValueOnce({
                status: "awaiting_sms",
                challengeId: "checkbox",
                challenge: {
                    kind: "captcha_checkbox",
                    prompt: "Click the FNS CAPTCHA checkbox.",
                    imageUrl: "data:image/png;base64,AAAA",
                    accounts: [],
                    codeLength: null,
                    canResend: false,
                },
            })
            .mockRejectedValue(new Error("Challenge expired"));
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await screen.findByRole("button", { name: "Last month" });
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        const image = await screen.findByRole("img", { name: "FNS CAPTCHA" });
        Object.defineProperties(image, {
            naturalWidth: { value: 80 },
            naturalHeight: { value: 40 },
        });
        vi.spyOn(image, "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 80, 40));
        fireEvent.click(image, { clientX: 10, clientY: 10 });
        fireEvent.click(image, { clientX: 10, clientY: 10 });
        expect(send).toHaveBeenCalledTimes(2);
        expect(send).toHaveBeenLastCalledWith(7, { challengeId: "checkbox", code: "click:10:10" });
        expect(await screen.findByRole("button", { name: "Retry" })).toBeEnabled();
        expect(screen.queryByRole("img", { name: "FNS CAPTCHA" })).toBeNull();
    });
    it("reopens a question, submits the rotating ID and leaves it running on close", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue({ ...run, stage: "awaiting_user" });
        const send = vi
            .spyOn(useStore.getState(), "backgroundSync")
            .mockResolvedValueOnce({ status: "awaiting_sms", challengeId: "otp" })
            .mockResolvedValue(run);
        const cancel = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={close} />,
        );
        expect(await screen.findByText(/Closing this tab does not stop/)).toBeVisible();
        await user.click(screen.getByText("Continue sign-in"));
        expect(send).toHaveBeenCalledWith(7, { runId: "saved" });
        await user.type(await screen.findByLabelText("SMS code"), "1234{Enter}");
        expect(send).toHaveBeenLastCalledWith(7, { code: "1234", challengeId: "otp" });
        await user.click(await screen.findByText("Close"));
        expect(close).toHaveBeenCalled();
        expect(cancel).not.toHaveBeenCalled();
    });
    it("offers a new sync rather than resume for a completed single-window request", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue({
            runId: "completed",
            stage: "completed",
            sourceCount: 1,
            committedSources: 1,
            inserted: 5,
            skipped: 0,
        });
        renderUI(<ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />);
        expect(await screen.findByText("Sync finished")).toBeVisible();
        expect(screen.getByText("Sources finished: 1 of 1")).toBeVisible();
        expect(screen.queryByText(/Windows saved/)).toBeNull();
        expect(screen.queryByText(/Closing this tab/)).toBeNull();
        expect(screen.queryByText("Resume sync")).toBeNull();
        expect(screen.getByRole("button", { name: "Sync now" })).toBeEnabled();
    });
    it("does not replace a tracked run with a different tab's counters", async () => {
        vi.spyOn(api, "syncProgress")
            .mockResolvedValueOnce(run)
            .mockResolvedValue({ ...run, runId: "other", inserted: 99 });
        renderUI(<ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />);
        expect(await screen.findByText(/Sync changed/, {}, { timeout: 3000 })).toBeVisible();
        expect(screen.queryByText(/99 saved/)).toBeNull();
    });
    it("stops only the displayed run and retains committed counters", async () => {
        vi.spyOn(api, "syncProgress")
            .mockResolvedValueOnce(run)
            .mockResolvedValue({ ...run, stage: "cancelled" });
        const stop = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByText("Stop sync"));
        expect(stop).toHaveBeenCalledWith(7, "saved");
        expect(await screen.findByText(/Sync stopped/)).toBeVisible();
        expect(screen.getByText(/3 saved/)).toBeVisible();
        expect(screen.getByText("Resume sync")).toBeVisible();
    });
    it("only uses capabilities of the exact bank and connector kind", async () => {
        const poll = vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            {
                ...connector,
                bank: "other",
                manualPeriods,
                backgroundSync: true,
                verifiedRefresh: true,
            },
            {
                ...connector,
                kind: "api",
                manualPeriods,
                backgroundSync: true,
                archiveSync: true,
            },
            { ...connector, manualPeriods },
        ]);
        renderUI(<ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />);
        expect(await screen.findByLabelText("Sync period")).toHaveValue("06.03.2024 — 06.03.2024");
        expect(screen.queryByRole("button", { name: "Incremental refresh" })).toBeNull();
        expect(screen.queryByRole("button", { name: "Fill next gap" })).toBeNull();
        expect(screen.getByRole("button", { name: "All time" })).toBeDisabled();
        expect(screen.getByText("connected")).toHaveClass("tag_success");
        expect(poll).not.toHaveBeenCalled();
    });
    it("starts the first linked period in the background without enabling verified refresh", async () => {
        const key = crypto.randomUUID();
        vi.spyOn(crypto, "randomUUID").mockReturnValueOnce(key);
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            {
                ...connector,
                manualPeriods,
                backgroundSync: true,
                verifiedRefresh: true,
            },
        ]);
        vi.spyOn(useStore.getState(), "createConnection").mockResolvedValue({
            id: 7,
        });
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const send = vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue(run);
        const { user } = renderUI(<ConnectionDialog account={account} onClose={vi.fn()} />);
        await user.type(await screen.findByLabelText("Login"), "test");
        expect(screen.queryByRole("button", { name: "Incremental refresh" })).toBeNull();
        await user.type(screen.getByLabelText("Sync period"), "1");
        expect(screen.getByRole("button", { name: "Connect & sync" })).toBeDisabled();
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        expect(screen.queryByText(/Requested:/)).toBeNull();
        await user.click(screen.getByRole("button", { name: "Connect & sync" }));
        expect(await screen.findByText("Sync in progress")).toBeVisible();
        expect(
            screen.getByRole("progressbar", { name: "Bank sync in progress" }),
        ).not.toHaveAttribute("aria-valuenow");
        expect(send).toHaveBeenCalledWith(7, {
            period: { kind: "custom", start: "2024-02-01", end: "2024-02-29" },
            key,
        });
        expect(screen.getByText(/Requested: 2024-02-01/)).toBeVisible();
        expect(screen.getByText(/Closing this tab/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Stop sync" })).not.toHaveAttribute(
            "data-enter-submit",
        );
        expect(screen.getByRole("button", { name: "Stop sync" })).toHaveAttribute(
            "data-variant",
            "outline",
        );
        expect(screen.getByRole("button", { name: "Stop sync" })).toHaveAttribute(
            "data-tone",
            "danger",
        );
        expect(screen.queryByRole("button", { name: "Resume sync" })).toBeNull();
    });
    it("cancels the original foreground login when closed during code submission", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            cancelRunId: "original",
        });
        let settle!: () => void;
        vi.spyOn(useStore.getState(), "submitConnectionSms").mockImplementation(
            () =>
                new Promise((resolve) => {
                    settle = () => resolve({ status: "awaiting_sms" });
                }),
        );
        const cancel = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={close} />,
        );
        await user.click(await screen.findByRole("button", { name: "Reset" }));
        fireEvent.click(screen.getByRole("button", { name: "Sync now" }));
        expect(await screen.findByLabelText("SMS code")).toHaveFocus();
        await user.type(await screen.findByLabelText("SMS code"), "0123");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(await screen.findByText("Syncing…")).toBeVisible();
        expect(screen.getByRole("button", { name: "Close" })).toBeDisabled();
        expect(screen.getByRole("button", { name: "Cancel" })).toBeEnabled();
        await user.click(screen.getByRole("button", { name: "Close Bank sync" }));
        expect(cancel).toHaveBeenCalledExactlyOnceWith(7, "original");
        expect(close).toHaveBeenCalledOnce();
        await act(async () => settle());
    });
    it("keeps standard sign-in on the legacy route even with background support", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
        });
        const answer = vi
            .spyOn(useStore.getState(), "submitConnectionSms")
            .mockResolvedValue({ status: "awaiting_sms" });
        const cancel = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await screen.findByLabelText("Sync period");
        await user.click(screen.getByRole("button", { name: "Reset" }));
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        await user.type(await screen.findByLabelText("SMS code"), "0123");
        await user.click(screen.getByRole("button", { name: "Confirm" }));
        expect(answer).toHaveBeenCalledWith(7, "0123");
        expect(screen.getByRole("button", { name: "Cancel" })).toBeVisible();
        await user.click(screen.getByRole("button", { name: "Close Bank sync" }));
        expect(cancel).not.toHaveBeenCalled();
    });
    it("keeps Stop and Close usable when an active run supersedes unfinished gap edits", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, verifiedRefresh: true, backgroundSync: true },
        ]);
        let discover!: () => void;
        vi.spyOn(api, "syncProgress")
            .mockImplementationOnce(
                () =>
                    new Promise((resolve) => {
                        discover = () => resolve({ ...run, stage: "awaiting_user" });
                    }),
            )
            .mockResolvedValue({ ...run, stage: "cancelled", inserted: 8 });
        const stop = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={close} />,
        );
        await user.click(await screen.findByRole("button", { name: "Fill next gap" }));
        await user.type(screen.getByLabelText("Bank account"), "x");
        expect(screen.getByRole("button", { name: "Preview dates" })).toBeDisabled();
        await act(async () => discover());
        expect(screen.getByRole("button", { name: "Continue sign-in" })).toBeEnabled();
        expect(screen.queryByText(/before previewing dates/)).toBeNull();
        await user.click(screen.getByText("Stop sync"));
        expect(stop).toHaveBeenCalledWith(7, "saved");
        expect(await screen.findByText(/8 saved/)).toBeVisible();
        expect(screen.getByRole("button", { name: "Resume sync" })).toBeEnabled();
        await user.click(screen.getByRole("button", { name: "Close" }));
        expect(close).toHaveBeenCalledOnce();
    });
    it("does not cancel a parked background question when closing its input", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue({ ...run, stage: "awaiting_user" });
        vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue({
            status: "awaiting_sms",
            challengeId: "otp",
        });
        const cancel = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const close = vi.fn();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={close} />,
        );
        await user.click(await screen.findByText("Continue sign-in"));
        await screen.findByLabelText("SMS code");
        expect(screen.queryByText(/3 saved/)).toBeNull();
        await user.click(screen.getByRole("button", { name: "Close" }));
        expect(close).toHaveBeenCalledOnce();
        expect(cancel).not.toHaveBeenCalled();
    });
    it("can start a manual period in a browser without a UUID generator", async () => {
        vi.stubGlobal("crypto", {});
        try {
            vi.spyOn(api, "syncProgress").mockResolvedValue(null);
            const send = vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue(run);
            const { user } = renderUI(
                <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
            );
            await user.click(await screen.findByRole("button", { name: "Last week" }));
            await user.dblClick(screen.getByText("Sync now"));
            expect(send).toHaveBeenCalledOnce();
            expect(send).toHaveBeenCalledWith(7, {
                period: { kind: "custom", start: "2024-02-29", end: "2024-03-06" },
                key: undefined,
            });
        } finally {
            vi.unstubAllGlobals();
        }
    });
    it("does not report unsent dates as part of a run discovered while editing", async () => {
        let discover!: () => void;
        vi.spyOn(api, "syncProgress")
            .mockImplementationOnce(
                () =>
                    new Promise((resolve) => {
                        discover = () => resolve(run);
                    }),
            )
            .mockResolvedValue({ ...run, stage: "cancelled" });
        vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last week" }));
        await act(async () => discover());
        await user.click(screen.getByText("Stop sync"));
        expect(await screen.findByText(/Sync stopped/)).toBeVisible();
        expect(screen.queryByText(/Requested:/)).toBeNull();
    });
    it("keeps submitted dates while stopping the current run, even if progress vanishes", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue(run);
        vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        await user.click(screen.getByText("Sync now"));
        await user.click(await screen.findByText("Stop sync"));
        expect(await screen.findByRole("alert")).toHaveTextContent("Sync changed");
        expect(screen.getByText(/Requested: 2024-02-01/)).toBeVisible();
    });
    it("clears a previous run before starting a new request and retries only the new request", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue({ ...run, stage: "failed" });
        let rejectStart!: () => void;
        const send = vi
            .spyOn(useStore.getState(), "backgroundSync")
            .mockImplementationOnce(
                () =>
                    new Promise((_, reject) => {
                        rejectStart = () => reject(new Error("No capacity"));
                    }),
            )
            .mockResolvedValue({ ...run, runId: "new", inserted: 9 });
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await screen.findByText("Resume sync");
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        await user.click(screen.getByText("Sync now"));
        expect(screen.queryByText("Resume sync")).toBeNull();
        expect(screen.queryByText(/3 saved/)).toBeNull();
        await act(async () => rejectStart());
        await user.click(await screen.findByText("Retry"));
        expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
        expect(await screen.findByText(/9 saved/)).toBeVisible();
    });
    it("clears the submitted code while the background answer is pending", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        let finish!: () => void;
        vi.spyOn(useStore.getState(), "backgroundSync")
            .mockResolvedValueOnce({ status: "awaiting_sms", challengeId: "otp" })
            .mockImplementationOnce(
                () =>
                    new Promise((resolve) => {
                        finish = () => resolve(run);
                    }),
            );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        await user.click(screen.getByText("Sync now"));
        const code = await screen.findByLabelText("SMS code");
        expect(screen.getByRole("button", { name: "Close" })).toBeEnabled();
        expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
        await user.type(code, "1234");
        await user.click(screen.getByText("Confirm"));
        expect(code).toHaveValue("");
        await act(async () => finish());
        expect(await screen.findByText(/Requested: 2024-02-01/)).toBeVisible();
    });
    it("clears failed preview guidance on saving a new reference", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, verifiedRefresh: true },
        ]);
        vi.spyOn(api, "previewSync").mockRejectedValue(new Error("No baseline"));
        vi.spyOn(useStore.getState(), "patchAccount").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Incremental refresh" }));
        await user.click(screen.getByText("Preview dates"));
        expect(await screen.findByRole("alert")).toHaveTextContent("No baseline");
        await user.type(screen.getByLabelText("Bank account"), "2");
        await user.click(screen.getByText("Save bank account"));
        expect(screen.queryByRole("alert")).toBeNull();
    });
    it("suspends progress reads while an initial request is pending", async () => {
        let discovered!: () => void;
        const poll = vi.spyOn(api, "syncProgress").mockImplementation(
            () =>
                new Promise((resolve) => {
                    discovered = () => resolve({ ...run, runId: "previous", inserted: 99 });
                }),
        );
        let finish!: () => void;
        vi.spyOn(useStore.getState(), "backgroundSync").mockImplementation(
            () =>
                new Promise((resolve) => {
                    finish = () => resolve(run);
                }),
        );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        await user.click(screen.getByText("Sync now"));
        await act(async () => discovered());
        expect(screen.queryByText(/99 saved/)).toBeNull();
        expect(poll).toHaveBeenCalledOnce();
        await act(async () => finish());
        expect(await screen.findByText("Sync in progress")).toBeVisible();
    });
    it.each([{}, { challengeId: "" }])(
        "rejects an unscoped background question %o instead of a legacy prompt",
        async (fields) => {
            vi.spyOn(api, "syncProgress").mockResolvedValue(null);
            vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue({
                status: "awaiting_sms",
                ...fields,
            });
            const cancel = vi
                .spyOn(useStore.getState(), "cancelConnectionSync")
                .mockResolvedValue();
            const { user } = renderUI(
                <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
            );
            await user.click(await screen.findByRole("button", { name: "Last month" }));
            await user.click(screen.getByText("Sync now"));
            expect(
                await screen.findByText(/Missing background challenge identifier/),
            ).toBeVisible();
            expect(screen.queryByLabelText("SMS code")).toBeNull();
            await user.click(screen.getByRole("button", { name: "Close Bank sync" }));
            expect(cancel).not.toHaveBeenCalled();
        },
    );
    it("only polls in the ready and progress views, not while signing in", async () => {
        let fail!: () => void;
        const poll = vi.spyOn(api, "syncProgress").mockImplementation(
            () =>
                new Promise((_, reject) => {
                    fail = () => reject(new Error("Offline"));
                }),
        );
        const send = vi
            .spyOn(useStore.getState(), "backgroundSync")
            .mockResolvedValue({ status: "awaiting_sms", challengeId: "otp" });
        let settle!: () => void;
        vi.spyOn(useStore.getState(), "syncConnection").mockImplementation(
            () =>
                new Promise((resolve) => {
                    settle = () => resolve({ status: "awaiting_sms" });
                }),
        );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Reset" }));
        await user.click(screen.getByText("Sync now"));
        expect(screen.getByText("Syncing…")).toBeVisible();
        await act(async () => settle());
        await screen.findByLabelText("SMS code");
        await act(async () => fail());
        expect(screen.queryByRole("alert")).toBeNull();
        expect(poll).toHaveBeenCalledOnce();
        expect(send).not.toHaveBeenCalled();
    });
    it("retains the submitted window through another sign-in after a stop", async () => {
        vi.spyOn(api, "syncProgress")
            .mockResolvedValueOnce(null)
            .mockResolvedValue({ ...run, stage: "cancelled" });
        vi.spyOn(useStore.getState(), "backgroundSync")
            .mockResolvedValueOnce(run)
            .mockResolvedValueOnce({ status: "awaiting_sms", challengeId: "otp" })
            .mockResolvedValueOnce({ ...run, stage: "completed" });
        vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        await user.click(screen.getByText("Sync now"));
        await user.click(await screen.findByText("Stop sync"));
        await user.click(await screen.findByText("Resume sync"));
        await user.type(await screen.findByLabelText("SMS code"), "1234");
        expect(screen.getByText(/Requested: 2024-02-01/)).toBeVisible();
        await user.click(screen.getByText("Confirm"));
        await screen.findByText("Sync finished");
        expect(screen.getByRole("button", { name: "Close" })).toBeEnabled();
    });
    it("drops an unsent preview before resuming the journaled run", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, verifiedRefresh: true, backgroundSync: true },
        ]);
        vi.spyOn(api, "syncProgress").mockResolvedValue({ ...run, stage: "interrupted" });
        vi.spyOn(api, "previewSync").mockResolvedValue([
            { accountId: 1, requested: { start: "2024-03-05", end: "2024-03-06" } },
        ]);
        vi.spyOn(useStore.getState(), "backgroundSync").mockResolvedValue({
            status: "awaiting_sms",
            challengeId: "otp",
        });
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Incremental refresh" }));
        await user.click(screen.getByText("Preview dates"));
        expect(await screen.findByText(/Source #1: 2024/)).toBeVisible();
        await user.click(screen.getByText("Resume sync"));
        await screen.findByLabelText("SMS code");
        expect(screen.queryByText(/Source #1: 2024/)).toBeNull();
    });
    it("refreshes the saved schedule when a running slot finishes in the open dialog", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, backgroundSync: true, scheduleSync: true },
        ]);
        vi.spyOn(api, "syncProgress")
            .mockResolvedValueOnce(run)
            .mockResolvedValue({ ...run, stage: "completed" });
        const check = vi.spyOn(api, "syncSchedule").mockResolvedValue({
            hours: 6,
            timezone: "UTC",
            enabled: false,
            outcome: "running",
            nextAt: null,
        });
        renderUI(<ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />);
        await screen.findByText("Sync in progress");
        await screen.findByText(/Automatic sync is running/);
        check.mockResolvedValue({
            hours: 12,
            timezone: "UTC",
            enabled: true,
            outcome: "completed",
            nextAt: "2026-03-01T10:00:00Z",
        });
        expect(
            await screen.findByText(/Every 12 hours · Next/, {}, { timeout: 3000 }),
        ).toBeVisible();
        expect(screen.getByRole("button", { name: /Automatic sync interval/ })).toHaveTextContent(
            "Every 12 hours",
        );
    });
    it("locks resume and scheduling during edits and an outstanding resume", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            {
                ...connector,
                manualPeriods,
                backgroundSync: true,
                scheduleSync: true,
                verifiedRefresh: true,
            },
        ]);
        vi.spyOn(api, "syncProgress").mockResolvedValue({
            ...run,
            stage: "interrupted",
        });
        vi.spyOn(api, "syncSchedule").mockResolvedValue(null);
        let finish!: () => void;
        const send = vi.spyOn(useStore.getState(), "backgroundSync").mockImplementation(
            () =>
                new Promise((resolve) => {
                    finish = () => resolve(run);
                }),
        );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        const resume = await screen.findByRole("button", { name: "Resume sync" });
        const enable = await screen.findByRole("button", {
            name: "Enable schedule",
        });
        expect(resume).toBeEnabled();
        expect(enable).toBeEnabled();
        expect(screen.queryByText(/Closing this tab/)).toBeNull();
        await user.type(screen.getByLabelText("Bank account"), "x");
        expect(resume).toBeDisabled();
        expect(enable).toBeDisabled();
        expect(screen.queryByText(/before previewing dates/)).toBeNull();
        await user.type(screen.getByLabelText("Bank account"), "{Backspace}");
        await user.click(await screen.findByRole("button", { name: "Last month" }));
        expect(screen.queryByText(/Requested:/)).toBeNull();
        await user.dblClick(resume);
        expect(send).toHaveBeenCalledExactlyOnceWith(7, { runId: "saved" });
        expect(resume).toBeDisabled();
        expect(enable).toBeDisabled();
        expect(screen.getByLabelText("Sync period")).toBeDisabled();
        await act(async () => finish());
        expect(await screen.findByText("Sync in progress")).toBeVisible();
        expect(screen.queryByText(/Requested:/)).toBeNull();
        expect(screen.queryByRole("button", { name: /Automatic sync interval/ })).toBeNull();
    });
    it("does not adopt a newer run returned after cancellation", async () => {
        vi.spyOn(api, "syncProgress")
            .mockResolvedValueOnce(run)
            .mockResolvedValue({
                ...run,
                runId: "other",
                inserted: 99,
                stage: "completed",
            });
        vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByText("Stop sync"));
        expect(screen.getByText(/3 saved/)).toBeVisible();
        expect(screen.queryByText(/99 saved/)).toBeNull();
        expect(screen.getByRole("alert")).toHaveTextContent("Sync changed");
    });
    it("retries a rejected start with the frozen dates and clears the error", async () => {
        vi.spyOn(api, "syncProgress").mockResolvedValue(null);
        const send = vi
            .spyOn(useStore.getState(), "backgroundSync")
            .mockRejectedValueOnce(new Error("No capacity"))
            .mockResolvedValue(run);
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last week" }));
        await user.click(screen.getByRole("button", { name: "Sync now" }));
        expect(await screen.findByText(/No capacity/)).toBeVisible();
        expect(screen.queryByRole("alert")).toBeNull();
        await user.click(screen.getByRole("button", { name: "Retry" }));
        expect(await screen.findByText("Sync in progress")).toBeVisible();
        expect(send.mock.calls[1]).toEqual(send.mock.calls[0]);
        expect(screen.queryByText(/No capacity/)).toBeNull();
    });
    it("invalidates an existing preview when the linked reference is saved", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, verifiedRefresh: true },
        ]);
        vi.spyOn(api, "previewSync").mockResolvedValue([{ accountId: 1, requested: null }]);
        vi.spyOn(useStore.getState(), "patchAccount").mockImplementation(async () => {
            seed({ accounts: [{ ...account, bankRef: "old-ref2" }] });
        });
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Incremental refresh" }));
        await user.click(screen.getByText("Preview dates"));
        expect(await screen.findByText(/Already covered/)).toBeVisible();
        await user.type(screen.getByLabelText("Bank account"), "2");
        expect(screen.queryByText(/Already covered/)).toBeNull();
        expect(screen.getByRole("button", { name: "Sync now" })).toBeDisabled();
        await user.click(screen.getByText("Save bank account"));
        expect(await screen.findByRole("button", { name: "Preview dates" })).toBeEnabled();
        expect(screen.queryByText(/Already covered/)).toBeNull();
    });
    it("clears previous preview errors before sending a replacement request", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([
            { ...connector, manualPeriods, verifiedRefresh: true },
        ]);
        let finish!: () => void;
        vi.spyOn(api, "previewSync")
            .mockRejectedValueOnce(new Error("Offline"))
            .mockImplementation(
                () =>
                    new Promise((resolve) => {
                        finish = () => resolve([{ accountId: 1, requested: null }]);
                    }),
            );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Incremental refresh" }));
        await user.click(screen.getByText("Preview dates"));
        expect(await screen.findByRole("alert")).toHaveTextContent("Offline");
        await user.click(screen.getByText("Preview dates"));
        expect(screen.queryByRole("alert")).toBeNull();
        expect(screen.getByLabelText("Sync period")).toBeDisabled();
        await act(async () => finish());
        expect(await screen.findByText(/Already covered/)).toBeVisible();
    });
    it("cancels a foreground period question on close even with a challenge ID", async () => {
        vi.spyOn(api, "connectionsAvailable").mockResolvedValue([{ ...connector, manualPeriods }]);
        vi.spyOn(useStore.getState(), "syncConnection").mockResolvedValue({
            status: "awaiting_sms",
            challengeId: "challenge",
            cancelRunId: "period",
        });
        const cancel = vi.spyOn(useStore.getState(), "cancelConnectionSync").mockResolvedValue();
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByRole("button", { name: "Last week" }));
        await user.click(screen.getByText("Sync now"));
        await user.click(await screen.findByRole("button", { name: "Cancel" }));
        expect(cancel).toHaveBeenCalledExactlyOnceWith(7, "period");
    });
    it("clears a failed stop and does not send duplicate cancellation requests", async () => {
        vi.spyOn(api, "syncProgress")
            .mockResolvedValueOnce(run)
            .mockResolvedValue({ ...run, stage: "cancelled" });
        let finish!: () => void;
        const stop = vi
            .spyOn(useStore.getState(), "cancelConnectionSync")
            .mockRejectedValueOnce(new Error("Busy"))
            .mockImplementation(
                () =>
                    new Promise((resolve) => {
                        finish = () => resolve();
                    }),
            );
        const { user } = renderUI(
            <ConnectionDialog account={account} connection={connection} onClose={vi.fn()} />,
        );
        await user.click(await screen.findByText("Stop sync"));
        expect(await screen.findByRole("alert")).toHaveTextContent("Busy");
        await user.dblClick(screen.getByText("Stop sync"));
        expect(stop).toHaveBeenCalledTimes(2);
        await act(async () => finish());
        expect(await screen.findByText(/Sync stopped/)).toBeVisible();
        expect(screen.queryByRole("alert")).toBeNull();
        expect(screen.queryByLabelText("Sync period")).toBeNull();
        expect(screen.getByRole("button", { name: "Close" })).toHaveAttribute(
            "data-variant",
            "filled",
        );
        expect(screen.getByRole("button", { name: "Close" })).not.toHaveAttribute(
            "data-tone",
            "danger",
        );
    });
});
