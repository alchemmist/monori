package io.monori.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp
import java.time.LocalDate
import kotlinx.serialization.json.buildJsonObject

@Composable fun Recurring(data: Schedules, book: Book, submit: (Write) -> Unit) {
    var editing by remember(data) { mutableStateOf<ScheduleDraft?>(null) }
    val frequencies = mapOf("daily" to tr(R.string.daily), "weekly" to tr(R.string.weekly),
        "monthly" to tr(R.string.monthly), "yearly" to tr(R.string.yearly))
    val draft = editing
    if (draft != null) {
        LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp)) {
            item {
                Text(tr(R.string.schedule), style = MaterialTheme.typography.titleLarge)
                Field(R.string.payee, draft.payee) { editing = draft.copy(payee = it) }
                Field(R.string.description, draft.description) { editing = draft.copy(description = it) }
                Field(R.string.amount, draft.amount) { editing = draft.copy(amount = it) }
                Picker(R.string.account, draft.account, book.accounts.keys.toList(),
                    { book.accounts[it]?.let { a -> "${a.name} · ${a.currency}" } ?: "—" }) { editing = draft.copy(account = it) }
                Picker(R.string.category, draft.category, listOf(null) + book.categories.keys,
                    { book.categories[it]?.name ?: "—" }) { editing = draft.copy(category = it) }
                Field(R.string.start, draft.start) { editing = draft.copy(start = it) }
                Field(R.string.optional_end, draft.end) { editing = draft.copy(end = it) }
                Picker(R.string.frequency, draft.frequency, frequencies.keys.toList(),
                    { frequencies[it] ?: it }) { editing = draft.copy(frequency = it) }
                Field(R.string.interval, draft.interval) { editing = draft.copy(interval = it) }
                Row {
                    Checkbox(draft.automatic, { editing = draft.copy(automatic = it) })
                    Text(tr(if (draft.automatic) R.string.auto_post else R.string.reminder))
                }
                val command = draft.command()
                if (command == null) Text(tr(R.string.invalid_form))
                Button({ command?.let(submit) }, enabled = command != null) { Text(tr(R.string.save)) }
                TextButton({ editing = null }) { Text(tr(R.string.cancel)) }
            }
        }
        return
    }
    LazyColumn(verticalArrangement = Arrangement.spacedBy(6.dp)) {
        item {
            Button({ editing = ScheduleDraft(null, LocalDate.now()) }) { Text(tr(R.string.schedule)) }
            if (data.createdTransactionIds.isNotEmpty()) Text(tr(R.string.created_count) + ": ${data.createdTransactionIds.size}")
            if (data.materializationTruncated) Text(tr(R.string.more_due))
            if (data.rows.any { it.active }) Button({ submit(Write("recurring/process", buildJsonObject {})) }) { Text(tr(R.string.process)) }
        }
        items(data.dueReminders) { reminder ->
            Text(tr(R.string.reminder) + " · ${reminder.dueDate}")
            Details(reminder.snapshot, book)
            TextButton({ submit(reminder.dismiss()) }) { Text(tr(R.string.acknowledge)) }
            HorizontalDivider()
        }
        items(data.rows) { row ->
            Text((frequencies[row.frequency] ?: row.frequency) + " × ${row.interval} · " + if (row.active) row.nextDate else tr(R.string.finished))
            Details(row, book)
            Text(tr(if (row.autoCreate) R.string.auto_post else R.string.reminder))
            Row {
                TextButton({ editing = ScheduleDraft(row, LocalDate.now()) }) { Text(tr(R.string.edit)) }
                TextButton({ submit(Write("recurring/${row.id}", method = "DELETE")) }) { Text(tr(R.string.delete)) }
            }
            HorizontalDivider()
        }
    }
}

@Composable private fun Details(row: Schedule, book: Book) {
    val account = book.accounts[row.accountId]
    Text("${row.payee} · ${moneyLabel(row.amount)} ${account?.currency.orEmpty()}", style = MaterialTheme.typography.titleMedium)
    Text("${account?.name.orEmpty()} · ${book.categories[row.categoryId]?.name.orEmpty()}")
    if (row.description.isNotBlank()) Text(row.description)
}
