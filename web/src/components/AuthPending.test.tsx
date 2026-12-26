import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import AuthPending from "./AuthPending";
import { api } from "../api.js";
import { useStore } from "../store.js";
import { renderUI } from "../test/render";

beforeEach(() => {
    window.history.replaceState({}, "", "/app");
    localStorage.clear();
    useStore.setState({ user: null, authChecked: false, authError: null });
});

afterEach(() => {
    window.history.replaceState({}, "", "/");
    vi.restoreAllMocks();
});

describe("AuthPending", () => {
    it("shows the page loader instead of an error prompt while the session check runs", () => {
        renderUI(<AuthPending />);
        expect(screen.getByRole("status")).toBeInTheDocument();
        expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    });

    it("explains the failure and re-runs the session check on Retry", async () => {
        vi.spyOn(api, "authMe").mockResolvedValue({ id: 3, email: "a@b.c" });
        localStorage.setItem("monori_token", "valid");
        useStore.setState({ authError: "Allow browser storage to sign in." });
        const { user } = renderUI(<AuthPending />);

        expect(screen.getByRole("alert")).toHaveTextContent(/Allow browser storage/);

        await user.click(screen.getByRole("button", { name: "Retry" }));

        expect(useStore.getState().authError).toBeNull();
        expect(useStore.getState().authChecked).toBe(true);
        expect(useStore.getState().user).toEqual({ id: 3, email: "a@b.c" });
    });
});
