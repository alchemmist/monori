import type { Id } from "./types.js";
interface WorkbookSlot {
    key: string;
    marker: string | null;
    currency: string;
    transactions?: number;
}

export interface WorkbookPreview {
    groups: number;
    categories: number;
    transactions: number;
    budgetCells: number;
    budgetConflicts: number;
    errors: Array<string | { line: number; error?: string; raw?: string }>;
    warnings: string[];
    accountSlots: WorkbookSlot[];
}

export interface WorkbookResult {
    groupsCreated: number;
    categoriesCreated: number;
    inserted: number;
    skipped: number;
    batches?: Array<{ accountId: Id; batchId: Id; inserted: number }>;
    budgetsWritten: number;
    budgetsSkipped?: number;
    cardTailsBound?: number;
    warnings?: string[];
    errors?: Array<{ line: number; error: string; raw?: string }>;
}
