package io.monori.app

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

@Serializable data class StatementIssue(val line: Int, val error: String)
@Serializable data class StatementPrediction(val categoryId: Long?, val comment: String)
@Serializable data class StatementChecks(val duplicates: List<Boolean>, val predictions: List<StatementPrediction>)

@Serializable data class Statement(val rows: List<ImportRow>, val errors: List<StatementIssue>) {
    fun mapped(accounts: Map<Long, Account>) = rows.isNotEmpty() && rows.all { row ->
        val account = accounts[row.accountId]
        account != null && !account.archived && row.currency.isNotEmpty() && account.currency == row.currency
    }

    fun checked(checks: StatementChecks): Statement {
        require(rows.size == checks.duplicates.size && rows.size == checks.predictions.size)
        return copy(rows = rows.mapIndexed { index, row ->
            val prediction = checks.predictions[index]
            row.copy(duplicate = checks.duplicates[index], predictedCategoryId = prediction.categoryId,
                categoryId = if (row.categoryManual) row.categoryId else prediction.categoryId,
                comment = if (row.categoryManual) "" else prediction.comment)
        })
    }
}

// Keep the last server-reviewed statement separate from edits. Duplicate flags
// depend on the whole ordered batch, not just the edited row.
class StatementDraft private constructor(val reviewed: Statement, private val edits: Map<Int, ImportRow>,
    val needsCheck: Boolean) : Review {
    constructor(reviewed: Statement) : this(reviewed, emptyMap(), false)
    fun row(index: Int) = edits[index] ?: reviewed.rows[index]
    fun edit(index: Int, update: (ImportRow) -> ImportRow): StatementDraft {
        val previous = row(index)
        val next = update(previous)
        val invalidated = next.accountId != previous.accountId || (previous.categoryManual && !next.categoryManual)
        return StatementDraft(reviewed, edits + (index to next), needsCheck || invalidated)
    }
    fun rows() = reviewed.copy(rows = reviewed.rows.indices.map(::row))
    fun commit(accounts: Map<Long, Account>): Write {
        require(!needsCheck && reviewed.errors.isEmpty())
        val batch = rows()
        require(batch.mapped(accounts))
        return Write("import/commit", buildJsonObject { put("rows", wire.encodeToJsonElement(batch.rows)) })
    }
}

class InvalidStatement : Exception()

fun readStatement(stream: java.io.InputStream): String {
    val bytes = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (true) {
        val count = stream.read(buffer)
        if (count < 0) break
        if (count == 0 || bytes.size() + count > 2097152) throw InvalidStatement()
        bytes.write(buffer, 0, count)
    }
    val text = try {
        bytes.toByteArray().decodeToString(throwOnInvalidSequence = true).removePrefix("\uFEFF")
    } catch (_: java.nio.charset.CharacterCodingException) { throw InvalidStatement() }
    if (text.isBlank() || '\u0000' in text) throw InvalidStatement()
    return text
}
