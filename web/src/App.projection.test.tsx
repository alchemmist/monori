import { it, expect, vi, beforeEach, afterEach } from "vitest";
import { MemoryRouter, Routes, Route } from "react-router-dom";
import App from "./App.jsx";
import { api } from "./api.js";
import { resetStore, renderUI, screen, setPath, seed } from "./test/render.jsx";
import { useStore } from "./store.js";

vi.mock("./api.js");
vi.mock("./engine/budget.js", async (importOriginal) => {
    const actual = await importOriginal<typeof import("./engine/budget.js")>();
    return {
        ...actual,
        computeRange: () => {
            throw new Error("kernel diagnostic");
        },
    };
});

function renderBudget() {
    setPath("/budget");
    return renderUI(
        <MemoryRouter initialEntries={["/budget"]}>
            <Routes>
                <Route path="*" element={<App theme="light" onThemeChange={() => {}} />} />
            </Routes>
        </MemoryRouter>,
    );
}

beforeEach(() => {
    resetStore();
    localStorage.clear();
    vi.resetAllMocks();
});

afterEach(() => {
    setPath("/");
});

it("surfaces the recovery hint when a projection fails for a non-currency reason", async () => {
    localStorage.setItem("monori_token", "session");
    const user = { id: 1, email: "test@example.com" };
    vi.mocked(api.authMe).mockResolvedValue(user);
    vi.mocked(api.recurring).mockResolvedValue({
        rows: [],
        createdTransactionIds: [],
        dueReminderIds: [],
        materializationTruncated: false,
    });
    useStore.setState({ user, authChecked: true });
    const snapshot = seed({ accounts: [{ id: 1, currency: "RUB" }] });
    vi.mocked(api.snapshot).mockResolvedValue({ ...snapshot, transactionsTotal: 0 });
    renderBudget();
    expect(
        await screen.findByText(
            /Cannot calculate this ledger\. Check the transactions and reload\./,
        ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/require accounts in one currency/)).not.toBeInTheDocument();
});
