import { describe, expect, it } from "vitest";
import { MemoryRouter } from "react-router-dom";
import NotFound from "./NotFound.jsx";
import { renderUI, screen } from "../test/render.jsx";

describe("NotFound", () => {
    it.each([
        ["/unknown", "/budget"],
        ["/demo", "/demo/budget"],
        ["/demo/unknown", "/demo/budget"],
    ])("links from %s to %s", (path, budget) => {
        renderUI(
            <MemoryRouter initialEntries={[path]}>
                <NotFound />
            </MemoryRouter>,
        );

        expect(screen.getByRole("heading", { name: "404" })).toBeInTheDocument();
        expect(screen.getByText("Page not found")).toBeInTheDocument();
        for (const name of ["Go to Budget", "Back to budget"]) {
            expect(screen.getByRole("link", { name })).toHaveAttribute("href", budget);
        }
    });
});
