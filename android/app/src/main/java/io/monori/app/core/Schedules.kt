package io.monori.app

import java.time.LocalDate
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

@Serializable data class Schedules(
    val rows: List<Schedule>, val materializationTruncated: Boolean,
    val dueReminders: List<Reminder>, val createdTransactionIds: List<Long>
) : Review

@Serializable data class Reminder(val recurringId: Long, val dueDate: String, val snapshot: Schedule) {
    fun dismiss() = Write("recurring/$recurringId/reminders/${LocalDate.parse(dueDate)}", method = "DELETE")
}

@Serializable data class Schedule(
    val id: Long, val accountId: Long, val categoryId: Long?, val payee: String, val description: String,
    val amount: Long, val frequency: String, val interval: Int, val startDate: String, val endDate: String?,
    val autoCreate: Boolean, val nextDate: String, val active: Boolean
)

// Only editable fields belong in a PUT. The server owns nextDate and occurrence history.
data class ScheduleDraft(
    val id: Long?, val account: Long?, val category: Long?, val payee: String, val description: String,
    val amount: String, val frequency: String, val interval: String, val start: String, val end: String,
    val automatic: Boolean
) {
    constructor(row: Schedule?, today: LocalDate) : this(
        row?.id, row?.accountId, row?.categoryId, row?.payee.orEmpty(), row?.description.orEmpty(),
        row?.amount?.let(::major).orEmpty(), row?.frequency ?: "monthly", row?.interval?.toString() ?: "1",
        row?.startDate ?: today.toString(), row?.endDate.orEmpty(), row?.autoCreate ?: false
    )

    fun command(): Write? {
        val value = minor(amount) ?: return null
        if (account == null || value == 0L || value !in -9007199254740991L..9007199254740991L) return null
        val step = interval.toIntOrNull()?.takeIf { it in 1..366 } ?: return null
        val first = runCatching { LocalDate.parse(start) }.getOrNull() ?: return null
        if (end.isNotBlank() && !runCatching { LocalDate.parse(end) >= first }.getOrDefault(false)) return null
        val body = buildJsonObject {
            put("accountId", account); put("categoryId", category); put("amount", value)
            put("payee", payee); put("description", description); put("frequency", frequency)
            put("interval", step); put("startDate", start); put("endDate", end.takeIf { it.isNotBlank() })
            put("autoCreate", automatic)
        }
        return if (id == null) Write("recurring", body) else Write("recurring/$id", body, "PUT")
    }
}
