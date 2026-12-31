package io.monori.app

import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.*
import java.time.LocalDate

@Composable fun ToolMenu(session: Session, state: State, revision: Revision) {
    val ready = !state.stale && !state.busy
    val accounts = revision.book.snapshot.accounts.filterNot { it.archived }.associateBy { it.id }
    var account by remember { mutableStateOf(accounts.keys.firstOrNull()) }
    val resolver = LocalContext.current.contentResolver
    val export = rememberLauncherForActivityResult(ActivityResultContracts.CreateDocument(XLSX)) { uri ->
        if (uri != null && uri.scheme == "content") session.export { bytes ->
            checkNotNull(resolver.openOutputStream(uri, "wt")).use { it.write(bytes) }
        }
    }
    val workbook = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        if (uri != null && uri.scheme == "content") session.workbook {
            resolver.openInputStream(uri)?.use { WorkbookFile.read(it) } ?: throw InvalidWorkbook()
        }
    }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        val id = account
        if (uri != null && id != null && uri.scheme == "content") session.statement(id) {
            resolver.openInputStream(uri)?.use(::readStatement) ?: throw InvalidStatement()
        }
    }
    HorizontalDivider()
    TextButton({ session.connectors() }, enabled = ready) { Text(tr(R.string.sync)) }
    TextButton({ session.hidden() }, enabled = ready) { Text(tr(R.string.hidden)) }
    TextButton({ session.rules() }, enabled = ready) { Text(tr(R.string.rules)) }
    TextButton({ session.recurring() }, enabled = ready) { Text(tr(R.string.recurring)) }
    HorizontalDivider()
    Picker(R.string.account, account, accounts.keys.toList(), { accounts[it]?.name.orEmpty() }) { account = it }
    Button({ picker.launch(arrayOf("text/*", "application/csv")) }, enabled = ready && account in accounts.keys) {
        Text(tr(R.string.statement))
    }
    TextButton({ workbook.launch(arrayOf(XLSX)) }, enabled = ready) { Text(tr(R.string.workbook)) }
    Text(tr(R.string.workbook_limits))
    TextButton({ export.launch("Monori.xlsx") }, enabled = ready) { Text(tr(R.string.export)) }
    state.outcome?.let { result ->
        if (result.exported) Text(tr(R.string.exported))
        result.status?.let { Text(it); Text(tr(R.string.web_finish)) }
        result.merged?.let { Text(tr(R.string.merged_count) + ": $it") }
        result.suggested?.let { Text(tr(R.string.suggested_count) + ": $it") }
        result.updated?.let { Text(tr(R.string.update_count) + ": $it") }
        result.inserted?.let { Text(tr(R.string.inserted) + ": $it · " + tr(R.string.skipped) + ": ${result.skipped}") }
    }
}

@Composable fun ReviewDialog(data: Review, state: State, session: Session, revision: Revision, browse: (LedgerFilter) -> Unit) {
    var pending by remember(data) { mutableStateOf<Write?>(null) }
    val submit: (Write) -> Unit = { pending = it }
    val book = revision.book
    AlertDialog(onDismissRequest = { if (!state.busy) session.dismissReview() },
        text = {
            Column {
                state.error?.let { Warning(it) }
                if (state.busy) LinearProgressIndicator()
                when (data) {
                    is Explanation -> LazyColumn {
                        val opening = data.opening
                        item { Text(book.period.toString(), style = MaterialTheme.typography.titleLarge) }
                        items(listOf(R.string.previous_available to opening.previous, R.string.previous_debt to opening.debt,
                            R.string.income to opening.income, R.string.opening to opening.opening,
                            R.string.transfer to opening.transfers, R.string.assigned to opening.assigned,
                            R.string.available to opening.available)) { (label, amount) ->
                            Text(tr(label) + ": ${moneyLabel(amount.toLong())} ${book.currency}")
                        }
                        item { HorizontalDivider(); Text(tr(R.string.carry), style = MaterialTheme.typography.titleMedium) }
                        val positive = data.carry.filterValues { it > 0 }.entries.toList()
                        if (positive.isEmpty()) item { Text(tr(R.string.empty)) }
                        items(positive) { (id, value) -> Text("${book.categories[id]?.name ?: id} · ${moneyLabel(value)} ${book.currency}") }
                    }
                    is GoalPlan -> LazyColumn {
                        item {
                            Text(data.category.name, style = MaterialTheme.typography.titleLarge)
                            Text(tr(R.string.plan_warning))
                        }
                        items(data.cells) { Text("${it.period} · ${moneyLabel(it.amount)} ${book.currency}") }
                        item { Button({ submit(data.apply()) }) { Text(tr(R.string.save)) } }
                    }
                    is Annual -> LazyColumn {
                        items(data.budgets.keys.sorted()) { key ->
                            TextButton({
                                session.dismissReview()
                                browse(LedgerFilter(account = book.scope, date = key))
                            }) { Text(key, style = MaterialTheme.typography.titleMedium) }
                            val totals = data.monthly[key]
                            if (totals != null) {
                                Text(tr(R.string.income) + ": ${moneyLabel(totals.income.toLong())} ${data.currency}")
                                Text(tr(R.string.expense) + ": ${moneyLabel(totals.expense.toLong())} ${data.currency}")
                                Text(tr(R.string.net_month) + ": ${moneyLabel(totals.net.toLong())} ${data.currency}")
                            }
                            Text(tr(R.string.available) + ": ${moneyLabel(data.budgets.getValue(key).available.toLong())} ${data.currency}")
                            HorizontalDivider()
                        }
                    }
                    is Hidden -> LazyColumn {
                        if (data.rows.isEmpty()) item { Text(tr(R.string.empty)) }
                        items(data.rows) { tx ->
                            Text("${dayLabel(tx.date)} · ${tx.description} · ${moneyLabel(tx.amount)} ${book.accounts[tx.accountId]?.currency.orEmpty()}")
                            TextButton({ submit(Write("transactions/${tx.id}", buildJsonObject { put("hidden", false) }, "PATCH")) }) { Text(tr(R.string.restore)) }
                        }
                    }
                    is Capabilities -> Connections(data, book, session)
                    is BankPreview -> Column {
                        Text("${data.account.name} · ${data.range.start} — ${data.range.end}")
                        Button({ submit(data.command) }) { Text(tr(R.string.sync)) }
                    }
                    is Purchases -> Unit // Displayed in the source transaction editor.
                    is RuleSet -> Rules(data, book, submit, session)
                    is DraftPreview -> Rules(data.origin, book, submit, session, data)
                    is Predictions -> PredictionsList(data, book, submit)
                    is Schedules -> Recurring(data, book, submit)
                    is Candidates -> PairReview(data, book, submit)
                    is Detection -> Column {
                        Text(tr(R.string.merged_count) + ": ${data.merged.size}")
                        Text(tr(R.string.suggested_count) + ": ${data.suggested}")
                        TextButton({ session.candidates() }) { Text(tr(R.string.find_transfers)) }
                    }
                    is Reconciliation -> ReconcileAccount(data, submit)
                    is VerifiedBalance -> BalanceResult(data)
                    is PrivateLink -> LinkResult(data)
                    is WorkbookReview -> WorkbookMapping(data, book, submit)
                    is WorkbookResult -> WorkbookReceipt(data)
                    is StatementDraft -> StatementReview(data, book, state, session, submit)
                }
            }
        }, confirmButton = { TextButton({ session.dismissReview() }, enabled = !state.busy) { Text(tr(R.string.cancel)) } })
    pending?.let { write ->
        if (data is Candidates) {
            PairConfirmation(data, write, book, !state.stale && !state.busy,
                { pending = null }, { pending = null; session.save(write, revision) })
        } else if (data is Reconciliation) {
            ReconcileConfirmation(data.account, write, !state.stale && !state.busy,
                { pending = null }, { pending = null; session.save(write, revision) })
        } else AlertDialog({ pending = null }, title = { Text(tr(if ("/reminders/" in write.path) R.string.acknowledge else if (write.path.endsWith("/sync")) R.string.bank_confirm else if (write.method == "DELETE") R.string.confirm else R.string.approve)) },
            confirmButton = { Button({ pending = null; session.save(write, revision) }, enabled = !state.stale && !state.busy) { Text(tr(R.string.yes)) } },
            dismissButton = { TextButton({ pending = null }) { Text(tr(R.string.cancel)) } })
    }
}
@Composable private fun Connections(data: Capabilities, book: Book, session: Session) {
    LazyColumn {
        if (book.snapshot.connections.isEmpty()) item { Text(tr(R.string.empty)) }
        items(book.snapshot.connections) { connection ->
            val descriptor = data.offered.firstOrNull { it.bank == connection.bank && it.kind == connection.kind }
            Text("${descriptor?.label ?: connection.bank} · ${connection.status} · ${connection.lastSync.orEmpty()}")
            val today = descriptor?.manualPeriods?.get("today")
            if (connection.bank == "tbank" && today != null) {
                val accounts = book.accounts.values.filter { !it.archived && it.connectionId == connection.id }
                var selected by remember { mutableStateOf<Account?>(null) }
                var start by remember { mutableStateOf(today) }
                var end by remember { mutableStateOf(today) }
                Picker(R.string.account, selected, accounts, { it?.name ?: "—" }) { selected = it }
                Field(R.string.start, start) { start = it }
                Field(R.string.end, end) { end = it }
                val valid = runCatching { LocalDate.parse(start) <= LocalDate.parse(end) && end <= today }.getOrDefault(false)
                Button({ session.preview(selected!!, Window(start, end)) }, enabled = selected != null && valid) { Text(tr(R.string.preview)) }
            }
        }
    }
}
