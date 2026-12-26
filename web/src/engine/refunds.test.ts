import { describe, expect, it } from "vitest";
import { refundMerchantKeys } from "./refunds.js";

describe("refundMerchantKeys", () => {
    it.each([
        ["Shop REFUND", "shop"],
        ["возврат Shop 123", "shop"],
        ["RETURN100 Shop", "shop"],
        ["Shop return456", "shop"],
        ["Refundshop", "refundshop"],
        ["Ёлка-42 ВОЗВРАТ Market", "ёлка market"],
    ])("normalizes %s", (value, expected) => {
        expect(refundMerchantKeys([value])[0]).toBe(expected);
    });

    it("returns an empty key when no merchant letters remain", () => {
        expect(refundMerchantKeys(["123 REFUND 456"])[0]).toBe("");
    });
});
