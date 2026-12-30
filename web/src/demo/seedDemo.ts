import { apiFetch, json } from "../apiTransport.js";
import { z } from "zod";

const counts = z.object({ imported: z.number(), skipped: z.number(), transfers: z.number() });

export function seedDemoData() {
    return apiFetch("/api/demo-data", { method: "POST" }).then(json(counts));
}
