import { Ledger } from "../../mfk/mfk_wasm.js";
import { nativeSnapshot } from "../engine/ledger.js";
import { act } from "../test/render.jsx";
import { vi } from "vitest";
import { useStore } from "../store.js";
import { beforeEach, expect, it } from "vitest";
import { fireEvent, renderUI, resetStore, screen, seed, tx, within } from "../test/render.jsx";
import TransactionsPage from "./TransactionsPage.jsx";

beforeEach(() => {
    window.history.replaceState({}, "", "/transactions");
    resetStore();
    seed({
        transactions: [
            tx(1, { description: "Outgoing", amount: -12345, date: "2025-12-31" }),
            tx(2, { description: "Zero", amount: 0, date: "2026-01-01" }),
            tx(3, { description: "Incoming", amount: 12345, date: "2026-01-02" }),
        ],
    });
});

it("filters by exact signed amounts entered with the keyboard", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    await user.type(screen.getByLabelText("Minimum amount"), "-123,45");
    await user.type(screen.getByLabelText("Maximum amount"), "-123.45");
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.queryByText("Zero")).not.toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
});

it.each([
    ["70368744177664.01", 7036874417766401],
    ["-70368744177664.01", -7036874417766401],
    ["90071992547409.91", Number.MAX_SAFE_INTEGER],
    ["-90071992547409.91", Number.MIN_SAFE_INTEGER],
])("preserves every kopeck when entering and reopening %s", async (text, amount) => {
    seed({ transactions: [tx(1, { description: "Exact row", amount }), tx(2, { amount: 0 })] });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: text } });
    fireEvent.change(screen.getByLabelText("Maximum amount"), { target: { value: text } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Exact row")).toBeInTheDocument();
    expect(screen.queryByText("tx 2")).not.toBeInTheDocument();
    await user.keyboard("{Escape}");
    await user.click(screen.getByTitle("Filter by amount"));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue(text);
    expect(screen.getByLabelText("Maximum amount")).toHaveValue(text);
});

it("uses inclusive presets and releases the sign when a handle crosses zero", async () => {
    seed({
        transactions: [
            tx(1, { description: "Outgoing", amount: -100 }),
            tx(2, { description: "Zero", amount: 0 }),
            tx(3, { description: "Incoming", amount: 12345 }),
        ],
    });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    await user.click(screen.getByRole("button", { name: "Positive" }));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("0.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("123.45");
    expect(screen.getByRole("slider", { name: "Minimum amount slider" })).toHaveAttribute(
        "aria-valuenow",
        "0",
    );
    expect(screen.getByRole("slider", { name: "Maximum amount slider" })).toHaveAttribute(
        "aria-valuenow",
        "12345",
    );
    expect(screen.getByText("Incoming")).toBeInTheDocument();
    expect(screen.getByText("Zero")).toBeInTheDocument();
    expect(screen.queryByText("Outgoing")).not.toBeInTheDocument();
    screen.getByRole("slider", { name: "Minimum amount slider" }).focus();
    await user.keyboard("{ArrowLeft}");
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Negative" }));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("-1.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("0.00");
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.getByText("Zero")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("");
    expect(screen.getByText("Incoming")).toBeInTheDocument();
});

it("filters an inclusive period across years", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2025-12-31" } });
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2026-01-01" } });
    fireEvent.keyDown(screen.getByLabelText("To date"), { key: "Enter" });
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.getByText("Zero")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
});

it("keeps exact limits when other filters no longer overlap and can reset an empty result", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: "200" } });
    expect(screen.getByText("Nothing found")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search description or comment"), {
        target: { value: "Outgoing" },
    });
    expect(screen.getByText("Nothing found")).toBeInTheDocument();
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("200");
    await user.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("");
});

it("rejects malformed, unsafe and reversed amounts without silently clearing the last valid filter", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    const minimum = screen.getByLabelText("Minimum amount");
    const maximum = screen.getByLabelText("Maximum amount");
    fireEvent.change(minimum, { target: { value: "0" } });
    for (const invalid of ["oops", "1.234", "9007199254740992"]) {
        fireEvent.change(minimum, { target: { value: invalid } });
        expect(screen.getByRole("alert")).toHaveTextContent("Enter an amount");
        expect(screen.getByLabelText("Minimum amount")).toHaveAccessibleErrorMessage(
            /Enter an amount/,
        );
        expect(screen.getByLabelText("Maximum amount")).toHaveAccessibleErrorMessage(
            /Enter an amount/,
        );
        expect(screen.queryByText("Outgoing")).not.toBeInTheDocument();
        expect(screen.getByText("Zero")).toBeInTheDocument();
    }
    expect(screen.getByRole("alert")).toHaveTextContent(
        "Very large amounts are not supported; use a smaller value.",
    );
    fireEvent.change(minimum, { target: { value: "0" } });
    fireEvent.change(maximum, { target: { value: "-1" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Minimum must not exceed maximum");
    expect(screen.getByLabelText("Maximum amount")).toHaveAccessibleErrorMessage(
        /Minimum must not exceed maximum/,
    );
    expect(screen.getByText("Incoming")).toBeInTheDocument();
    fireEvent.change(maximum, { target: { value: "0" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(minimum).not.toHaveAttribute("aria-errormessage");
    expect(maximum).not.toHaveAttribute("aria-errormessage");
    expect(screen.getByText("Zero")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
});

it("synchronizes keyboard slider movement with exact input values", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    const lower = screen.getByRole("slider", { name: "Minimum amount slider" });
    lower.focus();
    await user.keyboard("{ArrowRight}");
    expect(within(lower).getByText("-122.45 ₽")).toBeInTheDocument();
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("-122.45");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("123.45");
    expect(screen.queryByText("Outgoing")).not.toBeInTheDocument();
});

it.each([
    [99, "0.01"],
    [100, "1.00"],
    [1_000_000, "10.00"],
    [10_000_000, "100.00"],
])("uses a practical keyboard step across a %i kopeck range", async (amount, expected) => {
    seed({ transactions: [tx(1, { amount: 0 }), tx(2, { amount })] });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    screen.getByRole("slider", { name: "Minimum amount slider" }).focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByLabelText("Minimum amount")).toHaveValue(expected);
    await user.keyboard("{ArrowLeft}");
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("0.00");
});

it.each([{ transactions: [] }, { transactions: [tx(1, { description: "Only row", amount: 0 })] }])(
    "keeps filters accessible with empty or single-value data",
    async ({ transactions }) => {
        seed({ transactions });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByTitle("Filter by amount"));
        expect(screen.getByLabelText("Minimum amount")).toBeEnabled();
        expect(screen.queryByRole("slider")).not.toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "Positive" }));
        expect(screen.getByLabelText("Minimum amount")).toHaveValue("0.00");
        expect(screen.getByLabelText("Maximum amount")).toHaveValue("0.00");
        await user.click(screen.getByRole("button", { name: "Negative" }));
        expect(
            screen.getByText(transactions.length ? "Only row" : "Nothing found"),
        ).toBeInTheDocument();
        await user.click(screen.getByRole("button", { name: "All" }));
        expect(screen.getByLabelText("Minimum amount")).toHaveValue("");
        expect(screen.getByLabelText("Maximum amount")).toHaveValue("");
    },
);

it("selects and resets a single day in the actual calendar", async () => {
    const { user } = renderUI(<TransactionsPage />);
    expect(screen.getByRole("button", { name: "Date range" })).toHaveAttribute(
        "data-variant",
        "default",
    );
    await user.click(screen.getByRole("button", { name: "Date range" }));
    expect(screen.getByRole("button", { name: "Apply dates" })).toBeDisabled();
    await user.click(await screen.findByRole("button", { name: "1 January 2026" }));
    expect(screen.getByRole("button", { name: "Apply dates" })).toBeDisabled();
    await user.click(await screen.findByRole("button", { name: "1 January 2026" }));
    await user.click(screen.getByRole("button", { name: "Apply dates" }));
    expect(screen.getByText("Zero")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    expect(screen.queryByText("Outgoing")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "01.01.2026 – 01.01.2026" })).toHaveAttribute(
        "data-variant",
        "light",
    );
    await user.click(screen.getByRole("button", { name: "01.01.2026 – 01.01.2026" }));
    await user.click(screen.getByRole("button", { name: "Reset dates" }));
    expect(screen.getByRole("button", { name: "Date range" })).toHaveAttribute(
        "data-variant",
        "default",
    );
    expect(screen.getByText("Incoming")).toBeInTheDocument();
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
});

it("disables reversed dates and discards an unfinished period when dismissed", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2026-02-01" } });
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2026-01-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Start date must not be after end date");
    expect(screen.getByRole("button", { name: "Apply dates" })).toBeDisabled();
    await user.keyboard("{Escape}");
    expect(screen.getByText("3 transactions")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Date range" }));
    expect(screen.getByLabelText("From date")).toHaveValue("");
    expect(screen.getByLabelText("To date")).toHaveValue("");
});

it("presets replace previous limits while typed limits preserve kopecks around zero", async () => {
    seed({
        transactions: [
            tx(1, { amount: -1 }),
            tx(2, { amount: 0 }),
            tx(3, { amount: 1 }),
            tx(4, { amount: 2 }),
        ],
    });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Maximum amount"), { target: { value: ".01" } });
    await user.click(screen.getByRole("button", { name: "Positive" }));
    expect(screen.getByText("tx 2")).toBeInTheDocument();
    expect(screen.getByText("tx 3")).toBeInTheDocument();
    expect(screen.getByText("tx 4")).toBeInTheDocument();
    expect(screen.queryByText("tx 1")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: "0,02" } });
    expect(screen.queryByText("tx 3")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Negative" }));
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("-0.01");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("0.00");
    expect(screen.getByText("tx 1")).toBeInTheDocument();
    expect(screen.getByText("tx 2")).toBeInTheDocument();
    expect(screen.queryByText("tx 4")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "All" }));
    expect(screen.getByText("4 transactions")).toBeInTheDocument();
    expect(screen.getByTitle("Filter by amount")).toHaveAttribute("data-variant", "default");
});

it("navigates months and selects calendar endpoints inclusively", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    await user.click(await screen.findByRole("button", { name: "Previous month" }));
    await user.click(await screen.findByRole("button", { name: "31 December 2025" }));
    await user.click(await screen.findByRole("button", { name: "Next month" }));
    await user.click(await screen.findByRole("button", { name: "1 January 2026" }));
    expect(screen.getByLabelText("From date")).toHaveValue("31.12.2025");
    expect(screen.getByLabelText("To date")).toHaveValue("01.01.2026");
    expect(await screen.findByRole("button", { name: "1 January 2026" })).toHaveAttribute(
        "data-last-in-range",
    );
    await user.click(screen.getByRole("button", { name: "Apply dates" }));
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.getByText("Zero")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
});

it("allows clearing either date and reopening an empty ledger calendar", async () => {
    seed({ transactions: [] });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2026-01-01" } });
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2026-01-02" } });
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "" } });
    expect(screen.getByRole("button", { name: "Apply dates" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "" } });
    expect(screen.getByLabelText("To date")).toHaveValue("");
    await user.click(screen.getByRole("button", { name: "Date range" }));
    expect(screen.queryByLabelText("From date")).not.toBeInTheDocument();
});

it("keeps the toolbar label compact while accepting grouped numbers and empty bounds", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    const minimum = screen.getByLabelText("Minimum amount");
    const maximum = screen.getByLabelText("Maximum amount");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(minimum, { target: { value: "-1 234,50" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByTitle("Filter by amount")).toHaveTextContent(/^Amount$/);
    expect(screen.getByTitle("Filter by amount")).toHaveAttribute("data-variant", "light");
    fireEvent.change(minimum, { target: { value: " " } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("3 transactions")).toBeInTheDocument();
    fireEvent.change(maximum, { target: { value: "-100" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByTitle("Filter by amount")).toHaveTextContent(/^Amount$/);
    expect(screen.getByTitle("Filter by amount")).toHaveAttribute("data-variant", "light");
    fireEvent.change(maximum, { target: { value: " " } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByText("Incoming")).toBeInTheDocument();
    fireEvent.change(maximum, { target: { value: "-100" } });
    fireEvent.change(maximum, { target: { value: "invalid" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Enter an amount");
    expect(screen.getByLabelText("Minimum amount")).toHaveAccessibleErrorMessage(/Enter an amount/);
    expect(screen.getByLabelText("Maximum amount")).toHaveAccessibleErrorMessage(/Enter an amount/);
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "All" }));
    await user.click(screen.getByRole("button", { name: "Positive" }));
    expect(screen.getByTitle("Filter by amount")).toHaveTextContent(/^Amount$/);
    expect(screen.getByTitle("Filter by amount")).toHaveAttribute("data-variant", "light");
    await user.click(screen.getByRole("button", { name: "Negative" }));
    expect(screen.getByTitle("Filter by amount")).toHaveTextContent(/^Amount$/);
    expect(screen.getByTitle("Filter by amount")).toHaveAttribute("data-variant", "light");
    await user.click(screen.getByRole("button", { name: "All" }));
    fireEvent.change(minimum, { target: { value: "invalid" } });
    await user.click(screen.getByRole("button", { name: "All" }));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(minimum).toHaveValue("");
    expect(maximum).toHaveValue("");
    expect(screen.getByText("3 transactions")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reset amount" })).not.toBeInTheDocument();
});

it.each([
    { field: "Minimum amount", value: "-200", min: "-20000", max: "12345" },
    { field: "Maximum amount", value: "-200", min: "-20000", max: "12345" },
    { field: "Minimum amount", value: "200", min: "-12345", max: "20000" },
    { field: "Maximum amount", value: "200", min: "-12345", max: "20000" },
])("keeps a typed $field of $value reachable on the slider", async ({ field, value, min, max }) => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText(field), { target: { value } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    for (const slider of screen.getAllByRole("slider")) {
        expect(slider).toHaveAttribute("aria-valuemin", min);
        expect(slider).toHaveAttribute("aria-valuemax", max);
    }
});

it.each([
    { min: -100, max: 100, zeroMark: true },
    { min: 100, max: 200, zeroMark: false },
    { min: -200, max: -100, zeroMark: false },
    { min: 0, max: 100, zeroMark: false },
    { min: -100, max: 0, zeroMark: false },
])("marks zero only inside a range from $min to $max", async ({ min, max, zeroMark }) => {
    seed({ transactions: [tx(1, { amount: min }), tx(2, { amount: max })] });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    expect(document.querySelector(".mantine-RangeSlider-markLabel")?.textContent ?? null).toBe(
        zeroMark ? "0" : null,
    );
});

it("keeps the calendar aligned with a typed start date and does not treat an incomplete period as reversed", async () => {
    seed({
        transactions: [
            tx(1, { date: "2026-01-02" }),
            tx(2, { date: "2024-02-01" }),
            tx(3, { date: "2025-01-01" }),
        ],
    });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    expect(await screen.findByRole("button", { name: "Choose month" })).toHaveTextContent(
        "January 2026",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2025-02-20" } });
    expect(await screen.findByRole("button", { name: "Choose month" })).toHaveTextContent(
        "February 2025",
    );
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "" } });
    expect(await screen.findByRole("button", { name: "Choose month" })).toHaveTextContent(
        "February 2025",
    );
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2025-02-10" } });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2027-03-10" } });
    expect(screen.getByRole("button", { name: "Choose month" })).toHaveTextContent("March 2027");
    expect(screen.getByRole("button", { name: "Apply dates" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "" } });
    expect(screen.getByRole("button", { name: "Choose month" })).toHaveTextContent("March 2027");
    await user.click(screen.getByRole("button", { name: "Reset dates" }));
    expect(screen.queryByLabelText("To date")).not.toBeInTheDocument();
});

it("includes the full first and last calendar days for timestamped transactions", async () => {
    seed({
        transactions: [
            tx(1, { description: "Before period", date: "2025-12-30T23:59:59" }),
            tx(2, { description: "First day", date: "2025-12-31T00:00:00" }),
            tx(3, { description: "Last day", date: "2026-01-01T23:59:59+03:00" }),
            tx(4, { description: "After period", date: "2026-01-02T00:00:00" }),
        ],
    });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByRole("button", { name: "Date range" }));
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2025-12-31" } });
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2026-01-01" } });
    await user.click(screen.getByRole("button", { name: "Apply dates" }));
    expect(screen.getByText("First day")).toBeInTheDocument();
    expect(screen.getByText("Last day")).toBeInTheDocument();
    expect(screen.queryByText("Before period")).not.toBeInTheDocument();
    expect(screen.queryByText("After period")).not.toBeInTheDocument();
});

it.each(["2026-03-01T00:30:00+14:00", "2026-03-31T23:30:00-12:00"])(
    "opens the calendar in the recorded month for %s",
    async (date) => {
        seed({ transactions: [tx(1, { date })] });
        const { user } = renderUI(<TransactionsPage />);
        await user.click(screen.getByRole("button", { name: "Date range" }));
        expect(await screen.findByRole("button", { name: "Choose month" })).toHaveTextContent(
            "March 2026",
        );
    },
);

it("restores the applied amount bounds when reopening after an invalid edit", async () => {
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByTitle("Filter by amount"));
    fireEvent.change(screen.getByLabelText("Minimum amount"), { target: { value: "-200" } });
    fireEvent.change(screen.getByLabelText("Maximum amount"), { target: { value: "-100" } });
    fireEvent.change(screen.getByLabelText("Maximum amount"), { target: { value: "-300" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Minimum must not exceed maximum");
    expect(screen.getByLabelText("Maximum amount")).toHaveAccessibleErrorMessage(
        /Minimum must not exceed maximum/,
    );
    await user.keyboard("{Escape}");
    await user.click(screen.getByTitle("Filter by amount"));
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByLabelText("Minimum amount")).toHaveValue("-200.00");
    expect(screen.getByLabelText("Maximum amount")).toHaveValue("-100.00");
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
});

it("restores exact amount and search from the saved URL", async () => {
    const { user, unmount } = renderUI(<TransactionsPage />);
    await user.type(screen.getByPlaceholderText("Search description or comment"), "go");
    await user.click(screen.getByTitle("Filter by amount"));
    await user.click(screen.getByText("Exact"));
    await user.type(screen.getByLabelText("Exact amount"), "-123,45");
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    unmount();
    renderUI(<TransactionsPage />);
    expect(screen.getByPlaceholderText("Search description or comment")).toHaveValue("go");
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    await user.click(screen.getByTitle("Filter by amount"));
    expect(screen.getByLabelText("Exact amount")).toHaveValue("-123.45");
});

it("keeps SQL matches independent of search and clears only SQL", async () => {
    useStore.setState({
        sqlFilter: { sql: "SELECT id FROM transactions WHERE amount < 0", ids: new Set([1]) },
    });
    const { user } = renderUI(<TransactionsPage />);
    expect(screen.getByText("Outgoing")).toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    await user.type(screen.getByLabelText("Search description or comment"), "Incoming");
    expect(screen.queryByText("Outgoing")).not.toBeInTheDocument();
    expect(screen.queryByText("Incoming")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "SQL · 1" })).toHaveAttribute(
        "data-variant",
        "light",
    );
    await user.click(screen.getByLabelText("Clear SQL filter"));
    expect(screen.getByRole("button", { name: "SQL" })).toHaveAttribute("data-variant", "default");
    expect(screen.queryByText("Outgoing")).not.toBeInTheDocument();
    expect(screen.getByText("Incoming")).toBeInTheDocument();
});
it("replaces native windows and clears selection when applying SQL", async () => {
    const state = useStore.getState().snapshot!;
    const ledger = new Ledger(
        state.transactions.map((t) => ({
            ...t,
            hidden: false,
            currency: "RUB",
            card: "",
            splits: [],
            refundIds: [],
            refundAmounts: {},
        })),
    );
    useStore.setState({ snapshot: nativeSnapshot(state, ledger, 3) });
    const { user } = renderUI(<TransactionsPage />);
    await user.click(screen.getByLabelText("Select all transactions"));
    const scroll = vi.spyOn(window, "scrollTo");
    scroll.mockClear();
    act(() =>
        useStore.setState({
            sqlFilter: { sql: "select id from transactions where id=1", ids: new Set([1]) },
        }),
    );
    expect(scroll).toHaveBeenCalledWith({ top: 0 });
    scroll.mockRestore();
    expect(screen.getByLabelText("Select all transactions")).not.toBeChecked();
    expect(screen.queryByText("Incoming")).toBeNull();
    expect(screen.getByText("Outgoing")).toBeVisible();
    expect(screen.getByRole("button", { name: /SQL · 1/ })).toHaveAttribute("aria-pressed", "true");
});
