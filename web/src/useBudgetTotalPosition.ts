import { useLocalStorage } from "@mantine/hooks";

export function useBudgetTotalPosition() {
    return useLocalStorage<"left" | "right">({
        key: "monori.budget.totalPosition",
        defaultValue: "right",
        getInitialValueInEffect: false,
    });
}
