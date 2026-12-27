import { beforeEach, describe, expect, it, vi } from "vitest";
import { api } from "../api.js";
import { renderUI, resetStore, screen, seed } from "../test/render.jsx";
import { useStore } from "../store.js";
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

describe("ConnectionDialog", () => {
    beforeEach(() => {
        resetStore();
        seed({ accounts: [account] });
        vi.clearAllMocks();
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
});
