import { useEffect, useState } from "react";
import { z } from "zod";

const policy = z.object({ enabled: z.boolean(), ssoOnly: z.boolean().default(false) });

export function useLoginPolicy() {
    const [value, setValue] = useState<z.infer<typeof policy> | "error" | null>(null);
    useEffect(() => {
        const controller = new AbortController();
        let timer: ReturnType<typeof setTimeout>;
        let delay = 1000;
        const refresh = async () => {
            try {
                const response = await fetch("/api/auth/oidc/status", {
                    signal: controller.signal,
                    cache: "no-store",
                });
                if (!response.ok) throw new Error("Unavailable");
                const result = policy.parse(await response.json());
                if (!controller.signal.aborted) setValue(result);
            } catch {
                if (controller.signal.aborted) return;
                setValue("error");
                timer = setTimeout(() => void refresh(), delay + Math.random() * 500);
                delay = Math.min(delay * 2, 15000);
            }
        };
        void refresh();
        return () => {
            controller.abort();
            clearTimeout(timer);
        };
    }, []);
    return value;
}
