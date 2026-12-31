import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { ApiConflict } from "../apiTransport.js";
import { api } from "../api.js";
import { syncResultSchema } from "../apiSchemas.js";
import { useStore } from "../store.js";
import { fireEvent, renderUI, resetStore, screen, seed } from "../test/render.jsx";
import ConnectionDialog from "./ConnectionDialog.jsx";
import { FnsReceiptList } from "./FnsSync.jsx";
import ReceiptDialog from "./ReceiptDialog.jsx";
import TabHost from "./TabHost.jsx";
import { useConnectionActions } from "./useConnectionActions.js";
import { useConnectionForm } from "./useConnectionForm.js";

const fns = {
    bank: "fns",
    kind: "playwright",
    label: "FNS",
    browserPreview: true,
    connectionParams: [
        { name: "phone", label: "Phone number", required: true },
        { name: "consent", label: "Consent", required: true },
    ],
    accountParams: [],
};
const bank = { ...fns, bank: "bank", label: "Demo Bank", connectionParams: [] };
const connection = { id: 8, bank: fns.bank, kind: fns.kind, status: "connected", lastSync: null };
const receipt = {
    key: "r1",
    issued: "2026-03-02T10:00:00",
    seller: "Market",
    inn: "123",
    place: "Shop",
    amount: -7250,
    total: 8000,
    operation: 1,
};
const complete = {
    status: "connected",
    inserted: 2,
    skipped: 3,
    accounts: [],
    unmappedTails: [],
    dateFrom: null,
    dateTo: null,
};

beforeEach(() => {
    resetStore();
    seed({ accounts: [] });
    vi.spyOn(api, "connectionsAvailable").mockResolvedValue([bank, fns]);
    vi.spyOn(api, "outstandingReceipts").mockResolvedValue([]);
});
afterEach(() => vi.restoreAllMocks());

const unreadable = "Saved connection data cannot be decrypted.";
it.each([
    [null, new ApiConflict(unreadable), "credentials"],
    [null, new ApiConflict("Another conflict"), "error"],
    [null, new Error(unreadable), "error"],
    [{ id: 1, name: "Card", bankRef: "old-ref" }, new ApiConflict(unreadable), "error"],
] as const)(
    "limits credential recovery to unreadable FNS logins (%#)",
    async (account, error, step) => {
        vi.spyOn(useStore.getState(), "syncConnection").mockRejectedValue(error);
        const login = { ...connection, bank: account ? bank.bank : fns.bank };
        const { result } = renderHook(() => {
            const form = useConnectionForm(account, login);
            const actions = useConnectionActions(form, account, login, vi.fn());
            return { form, actions };
        });
        await waitFor(() => expect(result.current.form.connector).toBeDefined());
        act(() => result.current.form.setCode("123456"));
        const originalKey = result.current.form.requestKey;
        await act(() => result.current.actions.runSync(login.id));
        expect(result.current.form.step).toBe(step);
        if (step === "credentials") {
            expect(result.current.form.code).toBe("");
            expect(result.current.form.requestKey).not.toBe(originalKey);
        } else expect(result.current.form.requestKey).toBe(originalKey);
    },
);

it.each(["no", "yes"])(
    "requires consent without binding an account (auto_link: %s)",
    async (autoLink) => {
        const state = useStore.getState();
        const patch = vi.spyOn(state, "patchAccount").mockResolvedValue();
        const create = vi.spyOn(state, "createConnection").mockResolvedValue({ id: 8 });
        const sync = vi.spyOn(state, "syncConnection").mockResolvedValue(complete);
        state.openTab("fns-sync", {}, "fns-sync");
        const { user } = renderUI(<TabHost />);
        const phone = await screen.findByLabelText("Phone number");
        expect(screen.queryByText("Bank")).toBeNull();
        const connect = screen.getByRole("button", { name: "Connect & sync" });
        expect(connect).toBeDisabled();
        await user.type(phone, "  +70000000000  ");
        expect(connect).toBeDisabled();
        expect(screen.getByRole("link", { name: "FNS My Receipts Online" })).toHaveAttribute(
            "href",
            "https://lkdr.nalog.ru/login",
        );
        await user.click(
            screen.getByRole("checkbox", { name: /I consent to FNS processing my personal data/ }),
        );
        const automatic = screen.getByRole("checkbox", { name: /Automatically link/ });
        expect(automatic).not.toBeChecked();
        if (autoLink === "yes") await user.click(automatic);
        await user.click(connect);
        expect(create).toHaveBeenCalledExactlyOnceWith({
            bank: "fns",
            kind: "playwright",
            credentials: { phone: "+70000000000", consent: "yes", auto_link: autoLink },
        });
        expect(patch).not.toHaveBeenCalled();
        expect(sync).toHaveBeenCalledExactlyOnceWith(8);
        expect(await screen.findByText("2 new receipts · 3 skipped")).toBeVisible();
    },
);

it("does not fall back to a bank login when FNS is unavailable", async () => {
    vi.mocked(api.connectionsAvailable).mockResolvedValue([bank]);
    renderUI(<ConnectionDialog account={null} onClose={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("FNS sync is unavailable");
    expect(screen.getByRole("button", { name: "Connect & sync" })).toBeDisabled();
    expect(screen.getByText("Review unmatched receipts")).toBeEnabled();
    expect(screen.queryByLabelText("Phone number")).toBeNull();
});

it("relays the checkbox click, refreshes the CAPTCHA twice, accepts text and SMS, and reports matches", async () => {
    const captcha = (image: string) => ({
        status: "awaiting_sms",
        challenge: {
            kind: "captcha" as const,
            prompt: "Enter the characters exactly as shown.",
            imageUrl: `data:image/png;base64,${image}`,
            codeLength: null,
            canResend: false,
            accounts: [],
        },
    });
    const state = useStore.getState();
    vi.spyOn(state, "syncConnection").mockResolvedValue(
        syncResultSchema.parse({
            ...captcha("AAAA"),
            message: null,
            challenge: {
                ...captcha("AAAA").challenge,
                kind: "captcha_checkbox",
                prompt: "Click the FNS CAPTCHA checkbox.",
            },
        }),
    );
    const submit = vi
        .spyOn(state, "submitConnectionSms")
        .mockResolvedValueOnce(captcha("BBBB"))
        .mockResolvedValueOnce(captcha("CCCC"))
        .mockResolvedValueOnce(captcha("DDDD"))
        .mockResolvedValueOnce({
            status: "awaiting_sms",
            challenge: {
                ...captcha("DDDD").challenge,
                kind: "code",
                prompt: "FNS confirmation",
                imageUrl: null,
                codeLength: 4,
            },
        })
        .mockResolvedValueOnce(
            syncResultSchema.parse({
                ...complete,
                receipts: {
                    new: 2,
                    skipped: 3,
                    matched: 1,
                    ambiguous: 1,
                    unmatched: 0,
                    cash_only: 0,
                    windows: [1, 2, 2, 2],
                    conflicts: [0, 1, 1, 1],
                },
            }),
        );
    const { user } = renderUI(
        <ConnectionDialog account={null} connection={connection} onClose={vi.fn()} />,
    );
    await user.click(screen.getByText("Sync now"));
    const image = await screen.findByRole("img", { name: "FNS CAPTCHA" });
    expect(screen.queryByText("Review unmatched receipts")).toBeNull();
    Object.defineProperties(image, { naturalWidth: { value: 800 }, naturalHeight: { value: 600 } });
    vi.spyOn(image, "getBoundingClientRect").mockReturnValue(new DOMRect(10, 20, 400, 300));
    expect(submit).not.toHaveBeenCalled();
    expect(screen.queryByText("Show another CAPTCHA")).toBeNull();
    expect(screen.queryByLabelText("CAPTCHA")).toBeNull();
    fireEvent.click(image, { clientX: 85, clientY: 70 });
    expect(submit).toHaveBeenNthCalledWith(1, 8, "click:150:100");
    await user.type(await screen.findByLabelText("CAPTCHA"), "stale");
    for (const [i, next] of ["CCCC", "DDDD"].entries()) {
        await user.click(screen.getByText("Show another CAPTCHA"));
        expect(submit).toHaveBeenNthCalledWith(i + 2, 8, "__refresh_captcha__");
        expect(screen.getByRole("img", { name: "FNS CAPTCHA" })).toHaveAttribute(
            "src",
            `data:image/png;base64,${next}`,
        );
        expect(screen.getByLabelText("CAPTCHA")).toHaveValue("");
    }
    await user.type(await screen.findByLabelText("CAPTCHA"), "Ab-2{Enter}");
    expect(submit).toHaveBeenNthCalledWith(4, 8, "Ab-2");
    await user.type(await screen.findByLabelText("SMS code"), "0123");
    vi.spyOn(api, "outstandingReceipts").mockResolvedValue([
        receipt,
        { ...receipt, key: "r2", seller: "Earlier shop", issued: "2025-01-01T11:30:00" },
    ]);
    await user.click(screen.getByText("Confirm"));
    expect(submit).toHaveBeenNthCalledWith(5, 8, "0123");
    expect(await screen.findByText(/1 unique match ·/)).toHaveTextContent("1 to review");
    expect(screen.queryByRole("table")).toBeNull();
    expect(await screen.findByText("Market")).toBeVisible();
    expect(screen.getByText("Earlier shop")).toBeVisible();
    expect(screen.getByText("01.01.2025 11:30")).toBeVisible();
    expect(screen.getAllByText(/Cashless -72,50/)).toHaveLength(2);
});

it("keeps FNS instructions on a bare SMS retry and counts late matches separately", async () => {
    const state = useStore.getState();
    const pending = { status: "awaiting_sms" };
    vi.spyOn(state, "syncConnection").mockResolvedValue(pending);
    vi.spyOn(state, "submitConnectionSms")
        .mockResolvedValueOnce(pending)
        .mockResolvedValueOnce({
            ...complete,
            inserted: 1,
            receipts: {
                new: 1,
                matched: 2,
                skipped: 0,
                ambiguous: 0,
                unmatched: 0,
                cash_only: 0,
                windows: [1, 1, 1, 1],
                conflicts: [0, 0, 0, 0],
            },
        });
    const { user } = renderUI(
        <ConnectionDialog account={null} connection={connection} onClose={vi.fn()} />,
    );
    await user.click(screen.getByText("Sync now"));
    expect(await screen.findByText("Enter the code FNS sent to your phone.")).toBeVisible();
    await user.type(screen.getByLabelText("SMS code"), "123456");
    await user.click(screen.getByText("Confirm"));
    expect(await screen.findByText("FNS rejected the code — try again.")).toBeVisible();
    await user.type(screen.getByLabelText("SMS code"), "654321");
    await user.click(screen.getByText("Confirm"));
    expect(await screen.findByText("1 new receipt · 3 skipped")).toBeVisible();
    expect(screen.getByText(/2 unique matches/)).toBeVisible();
    expect(await screen.findByText("No unmatched receipts.")).toBeVisible();
});

async function expectFreshReceiptPage(outcome: "success" | "failure") {
    let finish!: () => void;
    const stale = new Promise<(typeof receipt)[]>((resolve, reject) => {
        finish = () => (outcome === "success" ? resolve([]) : reject(new Error("Offline")));
    });
    const page = Array.from({ length: 50 }, (_, i) => ({ ...receipt, key: String(i) }));
    vi.spyOn(api, "outstandingReceipts").mockReturnValueOnce(stale).mockResolvedValueOnce(page);
    renderUI(<FnsReceiptList />, { reactStrictMode: true });
    expect(await screen.findByText("Unmatched receipts (50)")).toBeVisible();
    expect(screen.queryByText("Show more receipts")).toBeNull();
    await act(async () => finish());
    expect(screen.getAllByRole("listitem")).toHaveLength(50);
}

it("ignores stale receipts after Strict Mode restarts the load", async () => {
    await expectFreshReceiptPage("success");
});

it("ignores a stale receipt error after Strict Mode restarts the load", async () => {
    await expectFreshReceiptPage("failure");
});

async function expectReceiptRefresh(action: "Link receipt" | "Exclude from auto-match") {
    const remaining = Array.from({ length: 51 }, (_, i) => ({
        ...receipt,
        key: String(i),
        seller: `Seller ${i}`,
    }));
    const load = vi
        .spyOn(api, "outstandingReceipts")
        .mockResolvedValueOnce([receipt, ...remaining])
        .mockResolvedValueOnce(remaining);
    vi.spyOn(api, "receiptChoices")
        .mockResolvedValueOnce([{ receipt, linked: null, manual: false, transaction_uid: "uid" }])
        .mockResolvedValueOnce([]);
    vi.spyOn(api, "decideReceipt")
        .mockRejectedValueOnce(new Error("Offline"))
        .mockResolvedValueOnce(true);
    const { user } = renderUI(<FnsReceiptList />);
    await user.click(await screen.findByText("Show more receipts"));
    expect(screen.getAllByRole("listitem")).toHaveLength(52);
    const tx = { id: 8, date: "2026-03-01", amount: -7250, description: "Card" };
    const dialog = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    await user.click(await screen.findByText("Search by seller, date or amount"));
    await user.click(await screen.findByRole("option", { name: /Market/ }));
    await user.click(screen.getByText(action));
    expect(await screen.findByRole("alert")).toHaveTextContent("Offline");
    expect(load).toHaveBeenCalledTimes(1);
    await user.click(screen.getByText(action));
    await screen.findByText("Unmatched receipts (51)");
    dialog.unmount();
    expect(screen.queryByText("Market")).toBeNull();
    expect(screen.getAllByRole("listitem")).toHaveLength(50);
    expect(screen.getByText("Show more receipts")).toBeVisible();
}

it("refreshes the expanded review list after a successful receipt link", async () => {
    await expectReceiptRefresh("Link receipt");
});

it("refreshes the expanded review list after a successful receipt exclusion", async () => {
    await expectReceiptRefresh("Exclude from auto-match");
});

it("reopens saved receipts without sync after closing, reloading or disconnecting", async () => {
    const rows = Array.from({ length: 51 }, (_, i) => ({
        ...receipt,
        key: String(i),
        seller: `Seller ${i}`,
    }));
    const cash = { ...receipt, key: "old", seller: "", place: "Corner shop", amount: 0 };
    vi.spyOn(api, "outstandingReceipts")
        .mockResolvedValueOnce([...rows, cash])
        .mockRejectedValueOnce(new Error("Offline"))
        .mockResolvedValueOnce([{ ...cash, place: "" }]);
    seed({ connections: [connection] });
    const sync = vi.spyOn(useStore.getState(), "syncConnection");
    useStore.getState().openTab("fns-sync", {}, "fns-sync");
    const first = renderUI(<TabHost />);
    await first.user.click(await screen.findByText("Review unmatched receipts"));
    expect(await screen.findByText("Unmatched receipts (52)")).toBeVisible();
    expect(screen.getAllByRole("listitem")).toHaveLength(50);
    await first.user.click(screen.getByText("Show more receipts"));
    expect(screen.getAllByRole("listitem")).toHaveLength(52);
    expect(screen.getByText("Corner shop")).toBeVisible();
    expect(screen.queryByText("Show more receipts")).toBeNull();
    await first.user.click(screen.getByRole("button", { name: "Close FNS receipts" }));
    expect(useStore.getState().tabs).toHaveLength(0);
    expect(sync).not.toHaveBeenCalled();
    first.unmount();

    resetStore();
    seed({ accounts: [] });
    const reconnect = vi.spyOn(useStore.getState(), "syncConnection");
    useStore.getState().openTab("fns-sync", {}, "fns-sync");
    const { user } = renderUI(<TabHost />);
    await user.click(await screen.findByText("Review unmatched receipts"));
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load unmatched receipts");
    await user.click(screen.getByText("Retry loading receipts"));
    expect(await screen.findByText("Cash only")).toBeVisible();
    expect(screen.getByText(cash.inn)).toBeVisible();
    expect(screen.getAllByRole("listitem")).toHaveLength(1);
    await user.click(screen.getByText("Back to sync"));
    expect(await screen.findByLabelText("Phone number")).toBeVisible();
    expect(reconnect).not.toHaveBeenCalled();
});

it("uses the existing FNS connection for scheduling and disconnect, not the bank login", async () => {
    seed({
        accounts: [{ id: 1, connectionId: 5 }],
        connections: [{ id: 5, bank: "bank" }, connection],
    });
    vi.mocked(api.connectionsAvailable).mockResolvedValue([{ ...fns, scheduleSync: true }]);
    vi.spyOn(api, "syncSchedule").mockResolvedValue(null);
    const schedule = vi.spyOn(api, "setSyncSchedule").mockResolvedValue({
        hours: 24,
        timezone: "UTC",
        enabled: true,
        outcome: "scheduled",
        nextAt: "2026-03-01T12:00:00Z",
    });
    const state = useStore.getState();
    const remove = vi.spyOn(state, "deleteConnection").mockResolvedValue();
    const patch = vi.spyOn(state, "patchAccount").mockResolvedValue();
    state.openTab("fns-sync", {}, "fns-sync");
    const { user } = renderUI(<TabHost />);
    await screen.findByText("Automatic sync is off.");
    expect(screen.queryByText("Unlink account")).toBeNull();
    expect(schedule).not.toHaveBeenCalled();
    await user.click(screen.getByText("Enable schedule"));
    expect(schedule).toHaveBeenCalledExactlyOnceWith(8, 24);
    await user.click(screen.getByText("Disconnect FNS"));
    expect(remove).toHaveBeenCalledExactlyOnceWith(8);
    expect(patch).not.toHaveBeenCalled();
    expect(useStore.getState().tabs).toHaveLength(0);
});

it("keeps FNS out of the bank picker and auto-selects the sole bank", async () => {
    renderUI(<ConnectionDialog account={{ id: 1, name: "Card" }} onClose={vi.fn()} />);
    expect(await screen.findByText(/Connects to Demo Bank/)).toBeVisible();
    expect(screen.queryByText("Review unmatched receipts")).toBeNull();
    expect(screen.queryByLabelText("Phone number")).toBeNull();
});

it("returns to the editable FNS form after a failed first save without resubmitting", async () => {
    const create = vi
        .spyOn(useStore.getState(), "createConnection")
        .mockRejectedValue(new Error("Create failed"));
    const { user } = renderUI(<ConnectionDialog account={null} onClose={vi.fn()} />);
    await user.type(await screen.findByLabelText("Phone number"), "+70000000000");
    expect(screen.queryByText(/turns off automatic sync/)).toBeNull();
    await user.click(screen.getByRole("checkbox", { name: /I consent to FNS/ }));
    await user.click(screen.getByText("Connect & sync"));
    expect(await screen.findByText("Error: Create failed")).toBeVisible();
    expect(screen.queryByText("Re-enter FNS credentials")).toBeNull();
    await user.click(screen.getByText("Retry"));
    expect(await screen.findByLabelText("Phone number")).toHaveValue("+70000000000");
    expect(screen.getByText("Connect & sync")).toBeEnabled();
    expect(create).toHaveBeenCalledTimes(1);
});

it("clears the failed FNS update when starting over instead of retrying", async () => {
    const state = useStore.getState();
    vi.spyOn(state, "syncConnection").mockRejectedValue(new Error("Unreadable login"));
    vi.spyOn(state, "updateCredentials").mockRejectedValue(new Error("Update failed"));
    const { user } = renderUI(
        <ConnectionDialog account={null} connection={connection} onClose={vi.fn()} />,
    );
    await user.click(screen.getByText("Sync now"));
    await user.click(await screen.findByText("Re-enter FNS credentials"));
    await user.type(await screen.findByLabelText("Phone number"), "+70000000000");
    await user.click(screen.getByRole("checkbox", { name: /I consent to FNS/ }));
    await user.click(screen.getByRole("checkbox", { name: /Automatically link/ }));
    await user.click(screen.getByText("Update & sync"));
    expect(await screen.findByText("Error: Update failed")).toBeVisible();
    await user.click(screen.getByText("Re-enter FNS credentials"));
    expect(await screen.findByLabelText("Phone number")).toHaveValue("");
    expect(screen.getByRole("checkbox", { name: /I consent to FNS/ })).not.toBeChecked();
    expect(screen.getByRole("checkbox", { name: /Automatically link/ })).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Update & sync" })).toBeDisabled();
});

it("repairs an unreadable FNS login in place with fresh consent", async () => {
    const state = useStore.getState();
    const create = vi.spyOn(state, "createConnection");
    const update = vi.spyOn(state, "updateCredentials").mockResolvedValue({ id: 8 });
    const sync = vi
        .spyOn(state, "syncConnection")
        .mockRejectedValueOnce(
            new ApiConflict(
                "Saved connection data cannot be decrypted. Re-enter your credentials and retry.",
            ),
        )
        .mockResolvedValueOnce(complete);
    const { user } = renderUI(
        <ConnectionDialog account={null} connection={connection} onClose={vi.fn()} />,
    );
    await user.click(screen.getByText("Sync now"));
    expect(await screen.findByText(/turns off automatic sync/)).toBeVisible();
    expect(screen.queryByText("Retry")).toBeNull();
    expect(update).not.toHaveBeenCalled();
    await user.type(await screen.findByLabelText("Phone number"), "+70000000000");
    const save = screen.getByRole("button", { name: "Update & sync" });
    expect(save).toBeDisabled();
    await user.click(screen.getByRole("checkbox", { name: /I consent to FNS/ }));
    await user.click(save);
    expect(await screen.findByText("2 new receipts · 3 skipped")).toBeVisible();
    expect(update).toHaveBeenCalledExactlyOnceWith(8, {
        phone: "+70000000000",
        consent: "yes",
        auto_link: "no",
    });
    expect(create).not.toHaveBeenCalled();
    expect(sync).toHaveBeenNthCalledWith(2, 8);
});

it("retries the FNS credential update until saved, then retries only sync", async () => {
    const state = useStore.getState();
    const create = vi.spyOn(state, "createConnection");
    const update = vi
        .spyOn(state, "updateCredentials")
        .mockRejectedValueOnce(new Error("Update failed"))
        .mockResolvedValue({ id: 8 });
    const sync = vi
        .spyOn(state, "syncConnection")
        .mockRejectedValueOnce(new Error("Unreadable login"))
        .mockRejectedValueOnce(new Error("Sync failed"))
        .mockResolvedValueOnce(complete);
    const { user } = renderUI(
        <ConnectionDialog account={null} connection={connection} onClose={vi.fn()} />,
    );
    await user.click(screen.getByText("Sync now"));
    await user.click(await screen.findByText("Re-enter FNS credentials"));
    await user.type(await screen.findByLabelText("Phone number"), "+70000000000");
    await user.click(screen.getByRole("checkbox", { name: /I consent to FNS/ }));
    await user.click(screen.getByText("Update & sync"));
    expect(await screen.findByText("Error: Update failed")).toBeVisible();
    expect(sync).toHaveBeenCalledExactlyOnceWith(8);

    await user.click(screen.getByText("Retry"));
    expect(update).toHaveBeenNthCalledWith(2, 8, {
        phone: "+70000000000",
        consent: "yes",
        auto_link: "no",
    });
    expect(await screen.findByText("Error: Sync failed")).toBeVisible();
    await user.click(screen.getByText("Retry"));
    expect(await screen.findByText("2 new receipts · 3 skipped")).toBeVisible();
    expect(update).toHaveBeenCalledTimes(2);
    expect(sync).toHaveBeenNthCalledWith(3, 8);
    expect(create).not.toHaveBeenCalled();
});
