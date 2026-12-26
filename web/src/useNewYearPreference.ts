import { useLocalStorage } from "@mantine/hooks";

export function useNewYearPreference() {
    return useLocalStorage<boolean>({
        key: "monori.newYearDecorations",
        defaultValue: true,
        getInitialValueInEffect: false,
    });
}
