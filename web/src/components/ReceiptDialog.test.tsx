import { afterEach, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { renderUI, screen } from "../test/render.jsx";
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

afterEach(() => vi.restoreAllMocks());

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
    expect(upload).toHaveBeenCalledExactlyOnceWith(file, false);
    await user.click(screen.getByText("Import receipts"));
    expect(upload).toHaveBeenLastCalledWith(file, true);
    await user.click(await screen.findByPlaceholderText("Search by seller, date or amount"));
    await user.click(await screen.findByText(/Market/));
    await user.click(screen.getByText("Link receipt"));
    expect(decide).toHaveBeenCalledWith(tx.id, null, "r1", true);
    expect(await screen.findByText("Linked manually")).toBeInTheDocument();
});
