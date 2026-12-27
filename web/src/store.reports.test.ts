import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { buildSnapshot } from "./test/render.js";
import { useStore } from "./store.js";
import { stopReports } from "./engine/reportWorker.js";

vi.mock("./engine/reportWorker.js", async (importOriginal) =>
    Object.assign({}, await importOriginal<typeof import("./engine/reportWorker.js")>(), {
        stopReports: vi.fn(),
    }),
);

beforeEach(() => {
    const user = {
        id: 1,
        email: "a@b.c",
        createdAt: "2026-01-01",
        isAdmin: false,
        lastLogin: null,
        defaultAccountId: null,
    };
    useStore.setState({ user }, false);
    vi.mocked(stopReports).mockClear();
});

afterEach(() => {
    vi.restoreAllMocks();
});

it("stops the report session when a different snapshot takes over", () => {
    useStore.setState({ snapshot: buildSnapshot() });
    expect(stopReports).toHaveBeenCalledTimes(1);
});

it("stops the report session when the signed-in user changes", () => {
    useStore.setState({
        user: {
            id: 2,
            email: "b@b.c",
            createdAt: "2026-01-01",
            isAdmin: false,
            lastLogin: null,
            defaultAccountId: null,
        },
    });
    expect(stopReports).toHaveBeenCalledTimes(1);
});

it("leaves the report session alone for ordinary state churn", () => {
    useStore.setState({ tabs: [...useStore.getState().tabs] });
    expect(stopReports).not.toHaveBeenCalled();
});
