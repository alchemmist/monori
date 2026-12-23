import { expect, it, vi } from "vitest";
import type { DatePickerProps } from "@mantine/dates";
import { renderUI, screen } from "../test/render.jsx";
import TransactionDateFilter from "./TransactionDateFilter.jsx";

vi.mock("./TransactionCalendar.jsx", () => ({
    default: ({ onChange }: Pick<DatePickerProps<"range">, "onChange">) => (
        <>
            <button onClick={() => onChange?.([null, null])}>Clear null endpoints</button>
            <button onClick={() => onChange?.(["", ""])}>Clear empty endpoints</button>
        </>
    ),
}));

it.each(["null", "empty"])(
    "clears calendar %s endpoints without formatting a missing date",
    async (kind) => {
        const onChange = vi.fn();
        const { user } = renderUI(
            <TransactionDateFilter
                value={["2026-03-01", "2026-03-20"]}
                onChange={onChange}
                latestDate="2026-03-20"
            />,
        );
        await user.click(screen.getByRole("button", { name: /01\.03\.2026/ }));
        expect(screen.getByLabelText("From date")).toHaveValue("01.03.2026");
        expect(screen.getByLabelText("To date")).toHaveValue("20.03.2026");
        await user.click(await screen.findByRole("button", { name: `Clear ${kind} endpoints` }));
        expect(screen.getByLabelText("From date")).toHaveValue("");
        expect(screen.getByLabelText("To date")).toHaveValue("");
        expect(screen.getByRole("button", { name: "Apply dates" })).toBeDisabled();
        expect(onChange).not.toHaveBeenCalled();
    },
);
