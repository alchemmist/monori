/**
 * Decoding for uploaded bank statement files (CSV export).
 * Russian banks ship CSVs in windows-1251 about as often as in UTF-8, so we
 * try strict UTF-8 first and fall back to cp1251 when the bytes don't decode.
 */
export function decodeStatementBytes(buffer: AllowSharedBufferSource) {
    try {
        return new TextDecoder("utf-8", { fatal: true }).decode(buffer);
    } catch {
        return new TextDecoder("windows-1251").decode(buffer);
    }
}

// generous for statements (~100 bytes/row → ~50k rows) while keeping an
// accidental wrong-file pick from buffering hundreds of megabytes
export const MAX_STATEMENT_FILE_BYTES = 5_000_000;

export async function readStatementFile(file: {
    size: number;
    arrayBuffer?: () => Promise<AllowSharedBufferSource>;
}) {
    if (!file.size) throw new Error("the file is empty");
    if (file.size > MAX_STATEMENT_FILE_BYTES) {
        const mb = Math.round(MAX_STATEMENT_FILE_BYTES / 1_000_000);
        throw new Error(`the file is larger than ${mb} MB — not a statement export?`);
    }
    if (!file.arrayBuffer) throw new Error("the file cannot be read");
    return decodeStatementBytes(await file.arrayBuffer());
}
