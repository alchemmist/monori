import { startTransition, useCallback, useState } from "react";

// A cold report suspends while the worker computes it. Keep the current charts
// visible instead of replacing the whole page with the route's loading fallback.
export function useReportFilter<T>(initial: T | (() => T)) {
    const [value, setValue] = useState(initial);
    const select = useCallback((next: T) => startTransition(() => setValue(next)), []);
    return [value, select] as const;
}
