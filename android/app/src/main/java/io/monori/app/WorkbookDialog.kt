package io.monori.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp

@Composable fun WorkbookMapping(review: WorkbookReview, book: Book, submit: (Write) -> Unit) {
    val summary = review.summary
    val mapping = remember(review) { mutableStateMapOf<String, Long>() }
    var overwrite by remember(review) { mutableStateOf(false) }
    LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Text(tr(R.string.workbook), style = MaterialTheme.typography.titleLarge)
            Text(tr(R.string.workbook_limits))
            Text(tr(R.string.group) + ": ${summary.groups} · " + tr(R.string.category) + ": ${summary.categories}")
            Text(tr(R.string.ledger) + ": ${summary.transactions}")
            Text(tr(R.string.budget) + ": ${summary.budgetCells}")
            Text(tr(R.string.workbook_conflicts) + ": ${summary.budgetConflicts}")
        }
        items(summary.transactionsByYear.toList()) { (year, count) -> Text("$year · $count") }
        items(summary.warnings) { Text(tr(R.string.workbook_warning) + ": $it") }
        if (summary.errors.isNotEmpty()) item { Text(tr(R.string.workbook_blocked), color = MaterialTheme.colorScheme.error) }
        items(summary.errors) { Text("#${it.row}: ${it.error}") }
        if (summary.accountSlots.isNotEmpty()) item { Text(tr(R.string.workbook_slots)) }
        items(summary.accountSlots, key = { it.key }) { slot ->
            val accounts = slot.choices(book.accounts.values)
            Text("${slot.marker.ifBlank { tr(R.string.workbook_nomarker) }} · ${slot.currency} · ${slot.transactions}")
            if (accounts.isEmpty()) Text(tr(R.string.workbook_missing), color = MaterialTheme.colorScheme.error)
            else Picker(R.string.account, mapping[slot.key], accounts.map { it.id },
                { book.accounts[it]?.name ?: "—" }) { id -> if (id != null) mapping[slot.key] = id }
        }
        item {
            if (summary.budgetCells > 0) {
                val keep = tr(R.string.workbook_keep)
                val replace = tr(R.string.workbook_replace)
                Picker(R.string.budget, overwrite, listOf(false, true), { if (it) replace else keep }) { overwrite = it }
            }
            Button({ submit(review.commit(mapping.toMap(), book.accounts, overwrite)) },
                enabled = review.valid(mapping, book.accounts)) { Text(tr(R.string.workbook_commit)) }
        }
    }
}

@Composable fun WorkbookReceipt(result: WorkbookResult) {
    LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Text(tr(R.string.inserted) + ": ${result.inserted}")
            Text(tr(R.string.skipped) + ": ${result.skipped}")
            Text(tr(R.string.group) + ": ${result.groupsCreated}")
            Text(tr(R.string.category) + ": ${result.categoriesCreated}")
            Text(tr(R.string.workbook_written) + ": ${result.budgetsWritten}")
            Text(tr(R.string.workbook_skipped) + ": ${result.budgetsSkipped}")
        }
        items(result.warnings) { Text(tr(R.string.workbook_warning) + ": $it") }
        items(result.errors) { Text("#${it.row}: ${it.error}") }
    }
}
