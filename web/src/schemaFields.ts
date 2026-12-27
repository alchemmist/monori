import { z } from "zod";

export const id = z.number().int().positive();

export const nullableId = id.nullable();

export const connectionStatusSchema = z.enum([
    "disconnected",
    "awaiting_sms",
    "connected",
    "error",
    "pending",
]);

export const count = z.int().nonnegative();
