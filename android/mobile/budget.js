import "./budget.css";
import { useLayoutEffect } from "react";
import {
    useBudgetEditor as shared,
    useBudgetYear as sharedYear,
} from "@web/pages/useBudgetEditor.tsx";
let period;
export function useBudgetYear() {
    const model = sharedYear();
    useLayoutEffect(() => {
        if (period) model.setYear(period.year);
    }, []);
    return model;
}
export function useBudgetEditor(...args) {
    const model = shared(...args);
    useLayoutEffect(() => {
        model.setMode("month");
        if (period) {
            model.setMonth(period.month);
            model.setCollapsed(period.collapsed);
        }
    }, []);
    useLayoutEffect(() => {
        period = {
            year: args[2],
            month: model.month,
            collapsed: model.collapsed,
        };
    }, [args[2], model.month, model.collapsed]);
    useLayoutEffect(() => {
        document
            .querySelector(".budget-toolbar .toolbar-scroll [data-active]")
            ?.scrollIntoView({ block: "nearest", inline: "center" });
    }, [args[2], model.month]);
    return { ...model, mode: "month" };
}
