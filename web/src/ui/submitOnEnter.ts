import type { KeyboardEvent } from "react";

// Keep submission local to the panel, even when multiple tabs are open.
export function submitOnEnter(event: KeyboardEvent<HTMLElement>) {
    const input = event.target;
    if (modified(event) || !canSubmit(event, input)) return;

    const button = event.currentTarget.querySelector<HTMLButtonElement>(
        "button[data-enter-submit]",
    );
    if (!button) return;
    event.preventDefault();
    if (!button.disabled) button.click();
}

function modified(event: KeyboardEvent<HTMLElement>) {
    return (
        event.key !== "Enter" ||
        event.defaultPrevented ||
        event.repeat ||
        event.nativeEvent.isComposing ||
        event.shiftKey ||
        event.ctrlKey ||
        event.altKey ||
        event.metaKey
    );
}

function canSubmit(event: KeyboardEvent<HTMLElement>, input: EventTarget) {
    return !(
        !(input instanceof HTMLInputElement) ||
        input.readOnly ||
        input.form ||
        !["text", "number", "email", "tel", "password", "url"].includes(input.type) ||
        input.closest('[role="combobox"]') ||
        !event.currentTarget.contains(input)
    );
}
