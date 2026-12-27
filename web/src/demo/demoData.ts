import { z } from "zod";
import { snapshotSchema } from "../apiSchemas.js";
import type { Snapshot } from "../types.js";
import artifact from "./household.json" with { type: "json" };

// Validate the API wire format once, including transfer aliases, before either
// the read-only preview or the explicit import can consume it.
const data = z
    .strictObject({
        version: z.number().int().positive(),
        asOf: z.iso.date(),
        fingerprint: z.string().regex(/^[a-f0-9]{64}$/),
        snapshot: snapshotSchema,
    })
    .parse(artifact);
export const datasetRef = `monori-demo:v${data.version}:${data.fingerprint}`;
export const demoSnapshot: Snapshot = { ...data.snapshot, demoAsOf: data.asOf };

export function createDemoView(): Snapshot {
    return structuredClone(demoSnapshot);
}
