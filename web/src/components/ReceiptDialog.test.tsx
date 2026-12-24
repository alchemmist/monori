import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { act, fireEvent, renderUI, screen } from "../test/render.jsx";
import ReceiptDialog from "./ReceiptDialog.jsx";

const tx = { id: 8, date: "2026-03-01", amount: -7250, description: "Card" };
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

afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
});

it("sends the CSV as multipart data and preserves the previous link on unlink", async () => {
    const request = vi
        .fn<typeof fetch>()
        .mockResolvedValueOnce(Response.json([{ receipt, linked: tx.id, manual: false }]))
        .mockResolvedValueOnce(Response.json(true))
        .mockResolvedValueOnce(Response.json([]))
        .mockResolvedValueOnce(
            Response.json({
                new: 2,
                matched: 1,
                skipped: 0,
                ambiguous: 0,
                unmatched: 1,
                windows: [1, 1, 1, 1],
                conflicts: [0, 0, 0, 0],
            }),
        );
    vi.stubGlobal("fetch", request);
    const { user } = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    await screen.findByText("Linked automatically");
    expect(request.mock.calls[0]?.[0]).toBe("/api/fns-receipts/8");
    await user.click(screen.getByText("Unlink receipt"));
    expect(request).toHaveBeenNthCalledWith(
        2,
        "/api/fns-receipts/8",
        expect.objectContaining({
            method: "PUT",
            body: JSON.stringify({ previous: "r1", key: "r1", link: false }),
        }),
    );
    await screen.findByText("Receipt excluded from automatic matching.");
    const file = new File(["csv"], "receipts.csv");
    expect(await api.importReceipts(file, false)).toMatchObject({
        new: 2,
        matched: 1,
        unmatched: 1,
    });
    expect(request.mock.calls[3]?.[0]).toBe("/api/fns-receipts?commit=false");
    const opts = request.mock.calls[3]?.[1];
    expect(opts?.method).toBe("POST");
    expect(opts?.body instanceof FormData && opts.body.get("file")).toBe(file);
});

it("keeps the refund visible if unlinking fails without an error message", async () => {
    vi.spyOn(api, "receiptChoices").mockResolvedValue([
        {
            receipt: { ...receipt, seller: "", operation: 2, amount: 7250 },
            linked: tx.id,
            manual: true,
        },
    ]);
    vi.spyOn(api, "decideReceipt").mockRejectedValue(null);
    const { user } = renderUI(<ReceiptDialog tx={{ ...tx, amount: 7250 }} onClose={vi.fn()} />);
    await user.click(await screen.findByText("Unlink receipt"));
    expect(await screen.findByRole("alert")).toHaveTextContent(
        "Could not update receipts. Please retry.",
    );
    expect(screen.getByText(/Refund/)).toHaveTextContent("INN 123");
    expect(screen.queryByText("Replace with")).toBeNull();
    expect(screen.getByText(/10:00 · Shop/)).toBeVisible();
});

it("discards stale responses and errors when switching transactions", async () => {
    let release!: () => void;
    const pending = new Promise<void>((resolve) => {
        release = resolve;
    });
    vi.spyOn(api, "receiptChoices")
        .mockImplementationOnce(async () => {
            await pending;
            return [{ receipt, linked: null, manual: false }];
        })
        .mockImplementationOnce(async () => {
            await pending;
            throw new Error("old request");
        })
        .mockResolvedValue([]);
    const { rerender } = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    expect(screen.getByText("Loading receipts…")).toBeVisible();
    expect(screen.queryByText(/No available receipts/)).toBeNull();
    rerender(<ReceiptDialog tx={{ ...tx, id: 9 }} onClose={vi.fn()} />);
    rerender(<ReceiptDialog tx={{ ...tx, id: 10 }} onClose={vi.fn()} />);
    await screen.findByText(/No available receipts/);
    await act(async () => {
        release();
        await pending;
    });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText(/No available receipts/)).toBeVisible();
});

it("suggests only unassigned automatic matches within three calendar days in either direction", async () => {
    const entry = (seller: string, issued: string, amount = tx.amount, manual = false) => ({
        receipt: { ...receipt, seller, key: seller, issued, amount },
        linked: null,
        manual,
    });
    vi.spyOn(api, "receiptChoices").mockResolvedValue([
        entry("Late", "2026-03-05"),
        entry("Early", "2026-02-25"),
        entry("Excluded", "2026-03-01", tx.amount, true),
        entry("Opposite", "2026-03-01", -tx.amount),
        entry("Before", "2026-02-26T01:00:00"),
        entry("After", "2026-03-04T23:59:59"),
    ]);
    const { user } = renderUI(
        <ReceiptDialog tx={{ ...tx, date: "2026-03-01T10:00:00" }} onClose={vi.fn()} />,
    );
    await user.click(await screen.findByText("Search by seller, date or amount"));
    expect(screen.getByText("Same amount within 3 days")).toBeVisible();
    expect(
        screen.getAllByRole("option").map((option) => option.textContent.split(" · ")[1]),
    ).toEqual([undefined, "Before", "After", "Late", "Early", "Excluded", "Opposite"]);
});

it("never suggests cash receipts for a zero-amount transaction", async () => {
    vi.spyOn(api, "receiptChoices").mockResolvedValue([
        { receipt: { ...receipt, amount: 0 }, linked: null, manual: false },
    ]);
    const { user } = renderUI(<ReceiptDialog tx={{ ...tx, amount: 0 }} onClose={vi.fn()} />);
    await user.click(await screen.findByText("Search by seller, date or amount"));
    expect(screen.getByText("Other receipts")).toBeVisible();
    expect(screen.queryByText("Same amount within 3 days")).toBeNull();
});

it("clears old feedback and prevents duplicate writes during retry", async () => {
    vi.spyOn(api, "receiptChoices").mockResolvedValue([{ receipt, linked: tx.id, manual: false }]);
    let release!: () => void;
    const pending = new Promise<boolean>((resolve) => {
        release = () => resolve(true);
    });
    const decide = vi
        .spyOn(api, "decideReceipt")
        .mockRejectedValueOnce(new Error("Retry unlink"))
        .mockReturnValueOnce(pending);
    const { user } = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    await user.click(await screen.findByText("Unlink receipt"));
    await screen.findByText("Retry unlink");
    await user.click(screen.getByText("Unlink receipt"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole("button", { name: "Unlink receipt" })).toBeDisabled();
    await act(async () => {
        release();
        await pending;
    });
    expect(screen.getByRole("status")).toHaveTextContent(
        "Receipt excluded from automatic matching.",
    );
    decide.mockRejectedValueOnce(new Error("Offline"));
    await user.click(screen.getByText("Unlink receipt"));
    await screen.findByRole("alert");
    expect(screen.queryByRole("status")).toBeNull();
});

it("reports loading failures without showing a successful empty result", async () => {
    vi.spyOn(api, "receiptChoices").mockRejectedValue(new Error("offline"));
    renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not load receipts");
    expect(screen.queryByRole("status")).toBeNull();
    expect(screen.queryByText(/No available receipts/)).not.toBeInTheDocument();
});

it("allows excluding a suggestion without changing the existing receipt", async () => {
    const current = {
        receipt: { ...receipt, key: "current", seller: "Other" },
        linked: tx.id,
        manual: true,
    };
    vi.spyOn(api, "receiptChoices").mockResolvedValue([
        current,
        { receipt, linked: null, manual: false },
    ]);
    const decide = vi
        .spyOn(api, "decideReceipt")
        .mockRejectedValue(new Error("Receipt links changed."));
    const { user } = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    await user.click(await screen.findByText("Search by seller, date or amount"));
    await user.click(await screen.findByText(/Market/));
    expect(screen.getByText("Replace receipt")).toBeEnabled();
    expect(screen.queryByText("Unlink receipt")).toBeNull();
    await user.click(screen.getByText("Exclude from auto-match"));
    expect(decide).toHaveBeenCalledWith(tx.id, "current", "r1", false);
    expect(await screen.findByRole("alert")).toHaveTextContent("Receipt links changed.");
    expect(screen.getByText(/Other/)).toBeInTheDocument();
});

it("cancels preview and blocks a new upload after switching accounts", async () => {
    vi.spyOn(api, "receiptChoices").mockResolvedValue([]);
    const upload = vi.spyOn(api, "importReceipts").mockResolvedValue({
        new: 1,
        matched: 1,
        ambiguous: 0,
        unmatched: 0,
        skipped: 0,
        windows: [1, 1, 1, 1],
        conflicts: [0, 0, 0, 0],
    });
    const { user } = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    await screen.findByText(/No available receipts/);
    const chooseFile = async () => {
        const input = document.querySelector<HTMLInputElement>('input[type="file"]');
        if (!input) throw new Error("Missing file input");
        await user.upload(input, new File(["csv"], "receipts.csv", { type: "text/csv" }));
    };
    expect(screen.getByText("Preview receipts CSV")).toBeEnabled();
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [] } });
    expect(upload).not.toHaveBeenCalled();
    await chooseFile();
    await user.click(await screen.findByText("Cancel"));
    expect(screen.queryByText("Import receipts")).toBeNull();
    localStorage.setItem("monori_token", "different-session");
    await chooseFile();
    expect(await screen.findByRole("alert")).toHaveTextContent("Account changed");
    expect(upload).toHaveBeenCalledTimes(1);
});

it("previews before importing and offers delayed matches for manual linking", async () => {
    vi.spyOn(api, "receiptChoices")
        .mockResolvedValueOnce([])
        .mockResolvedValueOnce([{ receipt, linked: null, manual: false }])
        .mockResolvedValue([{ receipt, linked: tx.id, manual: true }]);
    const upload = vi.spyOn(api, "importReceipts").mockResolvedValue({
        new: 1,
        matched: 0,
        ambiguous: 1,
        unmatched: 0,
        skipped: 0,
        windows: [0, 1, 1, 1],
        conflicts: [0, 0, 0, 0],
    });
    const decide = vi.spyOn(api, "decideReceipt").mockResolvedValue(true);
    const { user } = renderUI(<ReceiptDialog tx={tx} onClose={vi.fn()} />);
    await screen.findByText(/No available receipts/);
    const file = new File(["csv"], "receipts.csv", { type: "text/csv" });
    const input = document.querySelector<HTMLInputElement>('input[type="file"]');
    if (!input) throw new Error("Missing file input");
    await user.upload(input, file);
    await screen.findByText("Import preview for all accounts");
    expect(
        screen
            .getAllByRole("row")
            .slice(1)
            .map((row) => row.firstElementChild?.textContent),
    ).toEqual(["Same day", "±1 day", "±2 days", "±3 days"]);
    expect(upload).toHaveBeenCalledExactlyOnceWith(file, false);
    await user.click(screen.getByText("Import receipts"));
    expect(upload).toHaveBeenLastCalledWith(file, true);
    expect(await screen.findByRole("status")).toHaveTextContent("1 receipts imported, 0 linked.");
    expect(screen.queryByText(/No available receipts/)).toBeNull();
    await user.click(await screen.findByText("Search by seller, date or amount"));
    await user.click(await screen.findByText(/Market/));
    await user.click(screen.getByText("Link receipt"));
    expect(decide).toHaveBeenCalledWith(tx.id, null, "r1", true);
    expect(await screen.findByText("Linked manually")).toBeInTheDocument();
    expect(screen.getByText(/Purchase/)).toBeVisible();
    expect(screen.queryByText(/receipts imported/)).toBeNull();
    expect(screen.getByText("Unlink receipt")).toBeEnabled();
    expect(screen.queryByText("Replace receipt")).toBeNull();
});
