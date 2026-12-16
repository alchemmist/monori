export const emptyMask = "__.__.____ — __.__.____";

export function displayDay(day: string) {
    return day ? day.split("-").reverse().join(".") : emptyMask.slice(0, 10);
}

function isoDay(day: string) {
    return day.split(".").reverse().join("-");
}

// Keep unchanged digits in their original slots, even for mid-string deletes.
export function editMask(previous: string, value: string, caret: number, backward: boolean) {
    const slots = Array.from(previous || emptyMask);
    const removedEnd = previous.length - (value.length - caret);
    let from = 0;
    while (from < Math.min(caret, removedEnd) && previous[from] === value[from]) from++;
    const digits = value.slice(from, caret).replace(/\D/g, "");
    const editable = (index: number) => emptyMask[index] === "_";
    if (!digits && removedEnd === from + 1 && !editable(from)) {
        if (backward) while (from > 0 && !editable(from)) from--;
        else while (from < slots.length && !editable(from)) from++;
        slots[from] = "_";
    }
    for (let i = from; i < removedEnd; i++) if (editable(i)) slots[i] = "_";
    for (const digit of digits) {
        while (from < slots.length && !editable(from)) from++;
        if (from === slots.length) break;
        slots[from++] = digit;
    }
    if (digits) while (from < slots.length && !editable(from)) from++;
    const result = slots.join("");
    return { start: isoDay(result.slice(0, 10)), end: isoDay(result.slice(13)), cursor: from };
}
