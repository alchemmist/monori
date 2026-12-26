import type { z } from "zod";
import type { BudgetYearResult } from "./engine/budget.js";
import type {
    accountSchema,
    budgetCellSchema,
    categoryGroupSchema,
    categorySchema,
    connectionSchema,
    receiptReportSchema,
    snapshotSchema,
    transactionPageSchema,
    transactionSchema,
    transactionSplitSchema,
    transferSchema,
    userSchema,
} from "./apiSchemas.js";

export type Id = number;
declare const brand: unique symbol;
type Brand<Value, Name extends string> = Value & { readonly [brand]: Name };
export type AccountId = Brand<number, "AccountId">;
export type CategoryId = Brand<number, "CategoryId">;
export type TransactionId = Brand<number, "TransactionId">;
export type Kopecks = Brand<number, "Kopecks">;
export type IsoDate = Brand<string, "IsoDate">;
export type IsoDateTime = Brand<string, "IsoDateTime">;

export type AccountResponse = z.infer<typeof accountSchema>;
export type CategoryGroupResponse = z.infer<typeof categoryGroupSchema>;
export type CategoryResponse = z.infer<typeof categorySchema>;
export type TransactionSplitResponse = z.infer<typeof transactionSplitSchema>;
export type TransactionResponse = z.infer<typeof transactionSchema>;
export type BudgetCellResponse = z.infer<typeof budgetCellSchema>;
export type TransferResponse = z.infer<typeof transferSchema>;
export type ConnectionResponse = z.infer<typeof connectionSchema>;
export type SnapshotResponse = z.infer<typeof snapshotSchema>;
export type TransactionPageResponse = z.infer<typeof transactionPageSchema>;
export type UserResponse = z.infer<typeof userSchema>;
export type ThemeMode = "light" | "dark";
export type ThemePreference = ThemeMode | "system";

export interface Account {
    id: Id;
    name: string;
    type: string;
    offBudget?: boolean;
    icon: string;
    color: string;
    iconImage: string | null;
    currency: string;
    sort: number;
    archived: boolean;
    openingBalance?: number;
    openingBaseAmount?: number;
    openingDate?: string | null;
    connectionId?: Id | null;
    bankRef?: string | null;
    cardTails?: string[];
}

export interface CategoryGroup {
    id: Id;
    name: string;
    sort?: number;
    kind: string;
}

export interface Category {
    id: Id;
    groupId: Id;
    name: string;
    keywords: string;
    sort: number;
    archived: boolean;
    goalTarget?: number | null;
    goalStatus?: string | null;
    goalTargetDate?: string | null;
}

export interface TransactionSplit {
    uid?: string | null | undefined;
    id: Id | string;
    categoryId: Id;
    amount: number;
    comment: string;
    accountId?: Id | null;
}

export interface Transaction {
    bankUrl?: string | undefined;
    id: Id;
    date: string;
    amount: number;
    baseAmount?: number | null;
    accountAmount?: number;
    description: string;
    currency?: string | undefined;
    card?: string | undefined;
    bankCategory: string;
    mcc?: string;
    categoryId: Id | null;
    accountId: Id;
    transferId: string | null;
    comment: string;
    source?: string;
    hidden?: boolean;
    splits?: TransactionSplit[];
    refundOfId?: Id | null;
    refundPartId?: string | null | undefined;
    refundIds?: Id[];
    refundAmounts?: Record<string, number>;
}

export interface BudgetCell {
    categoryId: Id;
    year: number;
    month: number;
    amount: number;
}

export interface Transfer {
    id: string;
    outTxId: Id;
    inTxId: Id;
    origin: string;
    note: string;
    createdAt?: string | null;
    outCategoryId?: Id | null;
    inCategoryId?: Id | null;
}

export interface Connection {
    id: Id;
    bank: string;
    kind: string;
    status: string;
    lastSync: string | null;
    lastError: string | null;
    hasCredentials: boolean;
    createdAt: string;
    updatedAt: string;
}

export interface ReconcileEvent {
    id: Id;
    createdAt: string;
    actualBalance: number;
    computedBalance: number;
    delta: number;
    adjustmentTxId: Id | null;
}

export interface BudgetView {
    initial?: { year: number; results: Map<number, BudgetYearResult> };
    original: Snapshot;
    packet: Uint8Array;
    start: number;
    floor: number;
    first: number;
    last: number;
    counts: Record<string, number>;
}

export interface Snapshot {
    budgetView?: BudgetView;
    demoReconciles?: Record<Id, ReconcileEvent[]>;
    accounts: Account[];
    groups: CategoryGroup[];
    categories: Category[];
    transactions: Transaction[];
    transactionsTotal?: number;
    transfers: Transfer[];
    budgets: BudgetCell[];
    connections?: Connection[];
    baseCurrency?: string;
    rates?: ExchangeRate[];
}

export interface ExchangeRate {
    code: string;
    rate: number;
    day?: string | undefined;
    source?: string | undefined;
    stale?: boolean | undefined;
}

export interface User {
    id: Id;
    email: string;
    createdAt?: string | null;
    isAdmin?: boolean;
    lastLogin?: string | null;
    defaultAccountId?: Id | null;
    baseCurrency?: string;
}

export interface AdminOverview {
    totals: { users: number; transactions: number; accounts: number; connections: number };
    dbSizeBytes: number | null;
    newUsers7d: number;
    newUsers30d: number;
    activeUsers7d: number;
    registrations: Array<{ month: string; count: number }>;
}

export interface AdminConnectionSummary {
    status: string;
    lastSync: string | null;
    lastError: string | null;
}

export interface AdminUserSummary extends User {
    accounts: number;
    transactions: number;
    lastTransaction: string | null;
    budgets: number;
    connection?: AdminConnectionSummary | null;
}

export interface AdminTransaction {
    id: Id;
    date: string;
    amount: number;
    description: string;
    account: string;
    category?: string | null;
    mcc?: string | null;
    comment?: string | null;
    source?: string | null;
    currency?: string;
}

export interface AdminUserDetail {
    user: User;
    accounts: Array<{
        id: Id;
        name: string;
        type?: string;
        currency?: string;
        archived?: boolean;
        balance: number;
        transactions: number;
    }>;
    recentTransactions: AdminTransaction[];
    featureUsage: Array<{ feature: string; count: number }>;
    recentLogins: string[];
}

export interface AdminActivity {
    features: Array<{ feature: string; count: number }>;
    daily: Array<{ day: string; count: number }>;
    recentLogins: Array<{ email: string; at: string }>;
}

export type SqlCell = number | string | null;
export interface AdminSqlResult {
    kind: "read" | "write" | "dry";
    columns: string[];
    rows: SqlCell[][];
    rowCount: number;
    truncated?: boolean;
    elapsedMs: number;
    wouldWrite?: boolean;
}

export interface ToastMessage {
    title: string;
    theme?: string;
    content?: string;
}

export interface TransactionPage {
    rowCount?: number;
    total: number;
    rows: Transaction[];
}

export interface TransactionCreate {
    date: string;
    amount: number;
    accountId: Id;
    description?: string;
    card?: string;
    currency?: string;
    bankCategory?: string;
    mcc?: string;
    categoryId?: Id | null;
    comment?: string;
}

export type TransactionPatch = Partial<
    Pick<
        Transaction,
        | "date"
        | "amount"
        | "currency"
        | "accountId"
        | "description"
        | "bankCategory"
        | "mcc"
        | "categoryId"
        | "comment"
        | "hidden"
    >
>;

export type AccountCreate = Pick<Account, "name"> &
    Partial<Omit<Account, "id" | "name" | "sort" | "archived">>;
export type AccountPatch = Partial<Omit<Account, "id" | "sort">>;
export type CategoryCreate = Pick<Category, "name" | "groupId"> &
    Partial<Pick<Category, "keywords" | "goalTarget" | "goalTargetDate">>;
export type CategoryPatch = Partial<Omit<Category, "id" | "sort">>;

export interface TransferCreate {
    categoryId?: Id;
    fromAccountId: Id;
    toAccountId: Id;
    amount: number;
    toAmount?: number;
    date: string;
    comment?: string;
}

export interface TransferReview {
    categoryId?: Id;
    originalAccounts: [Id, Id];
    accountNames: [string, string];
    fromAccountId?: Id;
    toAccountId?: Id;
}

export interface TransferPair {
    outTxId: Id;
    inTxId: Id;
    note?: string;
}

export interface TransferSuggestion extends TransferPair {
    amount: number;
    days: number;
    hint?: boolean;
    mismatch?: boolean;
    currency?: string;
}

export interface ImportRow {
    date: string;
    amount: number;
    description: string;
    currency?: string | undefined;
    bankCategory?: string;
    mcc?: string;
    categoryId?: Id | null;
    predictedCategoryId?: Id | null;
    categoryManual?: boolean;
    accountId?: Id | null;
    comment?: string;
    duplicate?: boolean;
    card?: string;
    hash?: string;
}

export interface ImportPreview {
    rows: ImportRow[];
    errors: Array<{ line: number; error: string; raw?: string }>;
}

export interface ImportResult {
    inserted?: number;
    imported?: number;
    skipped?: number;
    demo?: boolean;
}

interface ConnectorParameter {
    name: string;
    label: string;
    required: boolean;
    secret?: boolean;
    type?: string;
    help?: string;
}

export type PeriodCalendar = Record<
    | Extract<ManualSyncPeriod, { kind: "preset" }>["value"]
    | "today"
    | "timezone"
    | "last_month_end",
    string
>;

export interface AvailableConnector {
    scheduleSync?: boolean;
    backgroundSync?: boolean;
    archiveSync?: boolean;
    verifiedRefresh?: boolean;
    browserPreview?: boolean;
    manualPeriods?: PeriodCalendar;
    bank: string;
    kind: string;
    label: string;
    connectionParams: ConnectorParameter[];
    accountParams: ConnectorParameter[];
}

export type ManualSyncPeriod =
    | { kind: "all_available" }
    | { kind: "incremental" }
    | { kind: "next_gap"; start: string; end: string }
    | { kind: "custom"; start: string; end: string }
    | {
          kind: "preset";
          value:
              | "last_7_days"
              | "last_30_days"
              | "this_month"
              | "last_month"
              | "last_3_months"
              | "this_year";
      };

export type SyncCommand =
    | { period: ManualSyncPeriod; key: string | undefined; accountId?: Id }
    | { runId: string }
    | { challengeId: string; code: string };

export interface SyncProgress {
    runId: string;
    stage:
        | "running"
        | "awaiting_user"
        | "retry_wait"
        | "completed"
        | "partial"
        | "failed"
        | "cancelled"
        | "interrupted";
    sourceCount: number;
    committedSources: number;
    inserted: number;
    skipped: number;
    windows?: {
        total: number;
        committed: number;
        last: NonNullable<SyncResult["periods"]>[number] | null;
    };
}

export interface SyncResult {
    receipts?: z.infer<typeof receiptReportSchema>;
    cancelRunId?: string;
    challengeId?: string;
    periods?: Array<{
        accountId: Id;
        requested: { start: string; end: string };
        outcome: "complete" | "empty" | "partial";
    }>;
    status: string;
    message?: string | null;
    challenge?: SyncChallenge | null;
    inserted?: number;
    skipped?: number;
    accounts?: Array<{
        accountId: Id;
        inserted: number;
        skipped: number;
        batchId: Id | null;
        dateFrom: string | null;
        dateTo: string | null;
    }>;
    dateFrom?: string | null;
    dateTo?: string | null;
    unmappedTails?: Array<{ tail: string; rows: number }>;
}

export interface SyncChallenge {
    kind: "code" | "captcha" | "account" | "pin" | "year" | "phrase";
    accounts: string[];
    prompt: string;
    codeLength: number | null;
    imageUrl: string | null;
    canResend: boolean;
}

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

export interface TabDescriptor {
    id: number;
    key: string | null;
    kind: string;
    props: Record<string, unknown>;
    width?: number;
}
