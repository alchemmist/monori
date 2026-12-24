import assert from "node:assert/strict";
import test from "node:test";
import { scan } from "../quality_graph/checks/shared-controls.mjs";

const path = "web/src/pages/Example.tsx";
const cases = {
    select: [
        "<select multiple />",
        '<input list="choices" /><datalist id="choices" />',
        'import { NativeSelect as Field } from "@mantine/core";',
        'export { MultiSelect as Field } from "@mantine/core";',
        'import Dropdown from "react-select";',
        "<UI.Combobox />",
        '<div role={"listbox"} />',
        'React.createElement("select")',
        "const AccountSelect = () => <button />;",
    ],
    calendar: [
        '<FTextInput type="date" />',
        '<input type={"datetime-local"} />',
        'import { DatePicker as Widget } from "@mantine/dates";',
        'import("react-day-picker")',
        'React.createElement("input", {type: "date"})',
        "function CustomCalendar() { return <table/>; }",
    ],
};
for (const [kind, sources] of Object.entries(cases)) {
    test(`${kind}: reports source locations and keeps the checks independent`, () => {
        const other = kind === "calendar" ? "select" : "calendar";
        for (const source of sources) {
            const errors = scan(kind, path, `\n${source}`);
            assert.ok(errors[0]?.startsWith(`${path}:2:`), source);
            assert.deepEqual(scan(other, path, source), [], source);
        }
    });
    test(`${kind}: allows shared wrappers, icons, menus, types and unrelated strings`, () => {
        assert.deepEqual(
            scan(
                kind,
                path,
                `
            import { Calendar } from "@gravity-ui/icons";
            import type { DatePickerProps } from "@mantine/dates";
            const description = '<select>';
            const Menu = () => <div role="menu"><Calendar /></div>;
            function AccountSelect() { return <FSelect searchable={false} />; }
            const YearSelect = () => <InlineSelect multiple />;
            function PeriodPicker() { return <TransactionCalendar type="range"/>; }
        `,
            ),
            [],
        );
    });
}

test("only canonical engines may use the underlying library", () => {
    for (const [kind, owner, source] of [
        [
            "select",
            "web/src/ui/InlineSelect.tsx",
            'import { Combobox, useCombobox } from "@mantine/core"; const view = <Combobox />;',
        ],
        [
            "calendar",
            "web/src/components/TransactionCalendar.tsx",
            'import { DatePicker } from "@mantine/dates"; const view = <DatePicker />;',
        ],
    ]) {
        assert.deepEqual(scan(kind, owner, source), []);
        assert.ok(scan(kind, path, source).length);
        assert.ok(scan(kind, owner, cases[kind][0]).length);
    }
});
