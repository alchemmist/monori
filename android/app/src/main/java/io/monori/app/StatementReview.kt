package io.monori.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp

@Composable fun StatementReview(draft: StatementDraft, book: Book, state: State, session: Session, submit: (Write) -> Unit) {
    val data = draft.reviewed
    fun edit(index: Int, update: (ImportRow) -> ImportRow) = session.updateStatement(draft.edit(index, update))
    val ready = !state.busy && !state.stale
    val mapped = remember(draft, book) { draft.rows().mapped(book.accounts) }
    val choices = remember(book) { book.snapshot.accounts.filterNot { it.archived }.groupBy { it.currency } }
    val categories = remember(book) { listOf(null) + book.snapshot.categories.filterNot { it.archived }.map { it.id } }
    val check = draft.needsCheck || state.error == Problem.CONFLICT
    LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        item {
            Text(tr(R.string.ledger) + ": ${data.rows.size}", style = MaterialTheme.typography.titleLarge)
            if (data.errors.isNotEmpty() || data.rows.isEmpty()) Text(tr(R.string.parse_error))
            else if (!mapped) Text(tr(R.string.statement_missing))
            if (draft.needsCheck) Text(tr(R.string.statement_changed))
        }
        items(data.errors) { Text(tr(R.string.statement_line) + " ${it.line}: ${it.error}") }
        items(data.rows.size) { i ->
            val row = draft.row(i)
            Text("${dayLabel(row.date)} · ${row.description} · ${moneyLabel(row.amount)} ${row.currency}")
            Text(listOf(row.bank_category, row.mcc, row.card.takeLast(4)).filter { it.isNotBlank() }.joinToString(" · "))
            if (!check && row.duplicate) Text(tr(R.string.duplicate))
            if (!check && row.comment.isNotBlank()) Text(row.comment)
            if (row.categoryManual) Text(tr(R.string.statement_manual))
            if (ready) {
                Picker(R.string.account, row.accountId, choices[row.currency].orEmpty().map { it.id },
                    { book.accounts[it]?.name ?: "—" }) { id -> edit(i) { it.copy(accountId = id) } }
                Picker(R.string.category, row.categoryId, categories, { book.categories[it]?.name ?: "—" }) { id ->
                    edit(i) { it.copy(categoryId = id, categoryManual = true, comment = "") }
                }
                if (row.categoryManual) TextButton({
                    edit(i) { it.copy(categoryManual = false, categoryId = it.predictedCategoryId) }
                }) { Text(tr(R.string.statement_auto)) }
            }
            HorizontalDivider()
        }
        if (data.errors.isEmpty() && mapped) item {
            TextButton({ session.recheck(draft) }, enabled = ready) { Text(tr(R.string.statement_recheck)) }
            Button({ submit(draft.commit(book.accounts)) }, enabled = ready && !check) { Text(tr(R.string.commit)) }
        }
    }
}
