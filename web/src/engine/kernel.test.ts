import { expect, it } from "vitest";
import { z } from "zod";
import { utility } from "./kernel.js";

it("rejects unsafe inputs and surfaces kernel diagnostics", () => {
    expect(() => utility(z.string(), { decimal: 2 ** 53 })).toThrow("safe integers");
    expect(() => utility(z.string(), { decimal: "1.234" })).toThrow("invalid_amount");
});
