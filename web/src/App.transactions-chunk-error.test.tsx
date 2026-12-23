import { act, Component, type ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import App from "./App.jsx";
import { useStore } from "./store.js";
import { renderUI, resetStore, screen, seed, setPath, waitFor } from "./test/render.jsx";

const chunk = vi.hoisted(() => {
    let reject!: (error: Error) => void;
    const pending = new Promise<never>((_, fail) => {
        reject = fail;
    });
    const error = new Error("Transaction route download failed");
    return { pending, reject, error };
});
vi.mock("./pages/TransactionsPage.jsx", () => chunk.pending);
vi.mock("./components/TabHost.jsx", () => ({ default: () => null }));
const caught = vi.fn<(error: unknown) => void>();

class Boundary extends Component<{ children: ReactNode }, { failed: boolean }> {
    override state = { failed: false };
    static getDerivedStateFromError() {
        return { failed: true };
    }
    override componentDidCatch(error: Error) {
        caught(error);
    }
    override render() {
        return this.state.failed ? <div role="alert">Route unavailable</div> : this.props.children;
    }
}

function renderRoute(path = "/budget") {
    return renderUI(
        <MemoryRouter initialEntries={[path]}>
            <Boundary>
                <App theme="light" onThemeChange={() => {}} />
            </Boundary>
        </MemoryRouter>,
    );
}

beforeEach(() => {
    resetStore();
    localStorage.clear();
    setPath("/budget");
    seed();
    caught.mockClear();
    vi.spyOn(console, "error").mockImplementation(() => {});
    useStore.setState({
        user: { id: 1, email: "ledger@example.com" },
        authChecked: true,
        checkAuth: vi.fn(async () => {}),
        load: vi.fn(async () => null),
    });
});
afterEach(() => {
    setPath("/");
    vi.restoreAllMocks();
});

it("forwards a chunk failure only on its authenticated route, including after remount", async () => {
    const { user, unmount } = renderRoute();
    await user.click(screen.getByRole("link", { name: "Transactions" }));
    await user.click(screen.getByRole("link", { name: "Budget" }));
    await waitFor(() => expect(document.querySelector(".year-grid")).not.toBeNull());
    await act(async () => {
        chunk.reject(chunk.error);
        await vi.dynamicImportSettled();
    });
    expect(caught).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(screen.getByRole("link", { name: "Transactions" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Route unavailable");
    expect(caught).toHaveBeenCalledWith(expect.objectContaining({ cause: chunk.error }));
    unmount();
    caught.mockClear();
    useStore.setState({ user: null, authChecked: false });
    setPath("/transactions");
    renderRoute("/transactions");
    await act(async () => {
        await vi.dynamicImportSettled();
    });
    expect(caught).not.toHaveBeenCalled();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    act(() =>
        useStore.setState({ user: { id: 1, email: "ledger@example.com" }, authChecked: true }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Route unavailable");
    expect(caught).toHaveBeenCalledWith(expect.objectContaining({ cause: chunk.error }));
});
