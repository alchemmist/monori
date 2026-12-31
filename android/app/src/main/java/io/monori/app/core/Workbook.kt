package io.monori.app

import java.io.ByteArrayOutputStream
import java.io.InputStream
import kotlinx.serialization.Serializable
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.ByteString
import okio.ByteString.Companion.toByteString

const val XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
private const val LIMIT = 8 * 1024 * 1024
class InvalidWorkbook : Exception()

// Keep exactly the bytes reviewed, never a reopenable URI or mutable provider file.
class WorkbookFile private constructor(private val bytes: ByteString) {
    companion object {
        fun read(input: InputStream): WorkbookFile {
            val buffer = ByteArray(8192)
            val output = ByteArrayOutputStream()
            while (true) {
                val size = input.read(buffer)
                if (size < 0) break
                if (size == 0 || output.size() + size > LIMIT) throw InvalidWorkbook()
                output.write(buffer, 0, size)
            }
            val bytes = output.toByteArray().toByteString()
            if (!bytes.startsWith(byteArrayOf(80, 75, 3, 4))) throw InvalidWorkbook()
            return WorkbookFile(bytes)
        }
    }
    fun form() = MultipartBody.Builder().setType(MultipartBody.FORM)
        .addFormDataPart("file", "workbook.xlsx", bytes.toRequestBody(XLSX.toMediaType()))
}

@Serializable data class WorkbookSlot(val key: String, val marker: String, val currency: String, val transactions: Int) {
    fun choices(accounts: Collection<Account>) = accounts.filter { !it.archived && it.currency == currency }
}
@Serializable data class RowIssue(val row: Int, val error: String)
@Serializable data class WorkbookSummary(
    val groups: Int, val categories: Int, val transactions: Int, val transactionsByYear: Map<String, Int>,
    val budgetCells: Int, val budgetConflicts: Int, val accountSlots: List<WorkbookSlot>,
    val errors: List<RowIssue>, val warnings: List<String>
)
@Serializable data class WorkbookResult(
    val inserted: Int, val skipped: Int, val groupsCreated: Int, val categoriesCreated: Int,
    val budgetsWritten: Int, val budgetsSkipped: Int, val warnings: List<String>, val errors: List<RowIssue>
) : Review

class WorkbookReview(private val file: WorkbookFile, val summary: WorkbookSummary) : Review {
    fun valid(mapping: Map<String, Long>, accounts: Map<Long, Account>): Boolean {
        if (summary.errors.isNotEmpty() || mapping.size != summary.accountSlots.size) return false
        if (summary.accountSlots.map { it.key }.distinct().size != mapping.size) return false
        if (summary.accountSlots.sumOf { it.transactions.toLong() } != summary.transactions.toLong()) return false
        return summary.accountSlots.all { slot ->
            val account = accounts[mapping[slot.key]]
            account != null && !account.archived && account.currency == slot.currency
        }
    }
    fun commit(mapping: Map<String, Long>, accounts: Map<Long, Account>, overwrite: Boolean): Write {
        require(valid(mapping, accounts))
        val form = file.form().addFormDataPart("mapping", wire.encodeToString(mapping.toMap()))
            .addFormDataPart("budgetPolicy", if (overwrite) "overwrite" else "skip")
            .addFormDataPart("remember", "false").build()
        return Write("import/workbook/commit", multipart = form)
    }
}
