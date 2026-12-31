package io.monori.app

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp
import java.time.YearMonth
import java.time.format.DateTimeFormatter
import kotlinx.serialization.json.*
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

private val space = PaddingValues(start = 16.dp, end = 16.dp, bottom = 110.dp)
@Composable fun <T> Picker(label: Int, value: T, options: List<T>, name: (T) -> String, choose: (T) -> Unit) {
    var open by remember { mutableStateOf(false) }
    Box {
        OutlinedButton({ open = true }, enabled = options.isNotEmpty()) { Text(tr(label) + ": " + name(value)) }
        DropdownMenu(open, { open = false }) {
            options.forEach { option -> DropdownMenuItem(text = { Text(name(option)) }, onClick = { choose(option); open = false }) }
        }
    }
}
@Composable private fun Period(book: Book, session: Session) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        TextButton({ session.refresh(book.period.minusMonths(1)) }, enabled = book.period.year > 1000) { Text("‹ " + tr(R.string.previous)) }
        TextButton({ session.refresh(YearMonth.now()) }) { Text(tr(R.string.today)) }
        TextButton({ session.refresh(book.period.plusMonths(1)) }, enabled = book.period.year < 9999) { Text(tr(R.string.next) + " ›") }
    }
    Text(book.period.format(DateTimeFormatter.ofPattern("LLLL yyyy")), style = MaterialTheme.typography.headlineSmall)
    if (book.issue != null) Text(tr(if (book.issue == "currency_mismatch") R.string.mixed else R.string.protocol))
}
@Composable private fun NumberLine(label: Int, value: Long?, currency: String) {
    if (value != null) ListItem(headlineContent = { Text(tr(label)) },
        trailingContent = { Text("${moneyLabel(value)} $currency", style = MaterialTheme.typography.titleMedium) })
}
@Composable private fun Entry(tx: Tx, book: Book, edit: (Editor) -> Unit) {
    val account = book.accounts.getValue(tx.accountId)
    val type = when {
        tx.transferId != null -> tr(R.string.transfer)
        tx.refundOfId != null -> tr(R.string.refund)
        tx.splits.isNotEmpty() -> tr(R.string.split)
        else -> book.categories[tx.categoryId]?.name ?: if (tx.source == "adjustment") tr(R.string.adjustment) else tr(R.string.uncat)
    }
    ListItem(modifier = Modifier.clickable { edit(Editor(Kind.TRANSACTION, tx.id)) },
        headlineContent = { Text(tx.description.ifBlank { type }) },
        supportingContent = { Text("${dayLabel(tx.date)} · ${account.name}\n$type") },
        trailingContent = { Text("${if (tx.amount > 0) "+" else ""}${moneyLabel(tx.amount)} ${account.currency}") })
}
@Composable fun Summary(book: Book, session: Session, edit: (Editor) -> Unit, browse: (LedgerFilter) -> Unit) {
    val month = LedgerFilter(account = book.scope, date = book.period.toString())
    val recent by produceState<List<Tx>?>(null, book) {
        value = withContext(Dispatchers.Default) {
            book.snapshot.transactions.asReversed().asSequence().filter { book.scope == null || it.accountId == book.scope }.take(6).toList()
        }
    }
    LazyColumn(contentPadding = space) {
        item {
            Period(book, session)
            val all = tr(R.string.all)
            Picker(R.string.account, book.scope, listOf(null) + book.accounts.keys, { book.accounts[it]?.name ?: all }, session::analyze)
            NumberLine(R.string.income, book.income, book.currency)
            NumberLine(R.string.expense, book.expense, book.currency)
            NumberLine(R.string.net_month, book.net, book.currency)
            NumberLine(R.string.available, book.month?.available?.toLong(), book.currency)
            if (book.history.isNotEmpty()) Trend(book, browse)
            TextButton({ browse(month) }) { Text(tr(R.string.month_entries)) }
            if (book.month != null) TextButton({ session.annual() }) { Text(tr(R.string.year)) }
        }
        items(book.breakdown.entries.toList()) { (id, value) ->
            book.categories[id.toLongOrNull()]?.let { category ->
                ListItem(modifier = Modifier.clickable { browse(month.copy(category = category.id)) }, headlineContent = { Text(category.name) }, trailingContent = { Text("${moneyLabel(value)} ${book.currency}") })
            }
        }
        item {
            Text(tr(R.string.recent), style = MaterialTheme.typography.titleLarge)
        }
        if (recent?.isEmpty() == true) item { Text(tr(R.string.empty)) }
        items(recent.orEmpty()) { Entry(it, book, edit) }
    }
}
@Composable fun LedgerPage(revision: Revision, session: Session, filter: LedgerFilter, edit: (Editor) -> Unit) {
    val book = revision.book
    var selecting by remember(revision, filter) { mutableStateOf(false) }
    val selection = remember(revision, filter) { mutableStateMapOf<Long, Boolean>() }
    var assign by remember(revision, filter) { mutableStateOf<Long?>(null) }
    var pending by remember(revision, filter) { mutableStateOf<String?>(null) }
    val all = tr(R.string.all)
    val unavailable = tr(R.string.missing_filter)
    val rows by key(filter) {
        produceState<List<Tx>?>(null, book) {
            value = null
            value = withContext(Dispatchers.Default) { filter.apply(book.snapshot.transactions) }
        }
    }
    pending?.let { action ->
        AlertDialog({ pending = null }, title = { Text(tr(if (action == "delete") R.string.confirm else R.string.approve) + " · ${selection.size}") },
            confirmButton = { Button({
                val ids = selection.keys.toList()
                pending = null
                session.save(Write("transactions/bulk", buildJsonObject {
                    put("action", action); put("ids", wire.encodeToJsonElement(ids))
                    putJsonArray("expected") { repeat(ids.size) { add(JsonNull) } }
                    if (action == "categorize") put("categoryId", assign ?: 0L)
                }), revision)
            }) { Text(tr(R.string.yes)) } }, dismissButton = { TextButton({ pending = null }) { Text(tr(R.string.cancel)) } })
    }
    LazyColumn(contentPadding = space) {
        item {
            LinkInput(session, book, filter.linked)
            Field(R.string.search, filter.query) { session.filter(filter.copy(query = it)) }
            Picker(R.string.account, filter.account, listOf(null) + book.accounts.keys,
                { if (it == null) all else book.accounts[it]?.name ?: unavailable }) { session.filter(filter.copy(account = it)) }
            val uncategorized = tr(R.string.uncategorized)
            Picker(R.string.category, filter.category, listOf(null, 0L) + book.categories.keys,
                { when (it) { null -> all; 0L -> uncategorized; else -> book.categories[it]?.name ?: unavailable } }) {
                session.filter(filter.copy(category = it))
            }
            Row {
                Box(Modifier.weight(1f)) { Field(R.string.ledger_period, filter.date) { session.filter(filter.copy(date = it)) } }
                Box(Modifier.weight(1f)) { Field(R.string.amount, filter.amount) { session.filter(filter.copy(amount = it)) } }
            }
            TextButton({ session.filter(LedgerFilter()) }) { Text(tr(R.string.reset)) }
            TextButton({ selecting = !selecting; selection.clear() }) { Text(tr(if (selecting) R.string.clear else R.string.select) + " · ${selection.size}") }
            if (selection.isNotEmpty()) {
                TextButton({ session.createLink(selection.keys.toSet()) }, enabled = selection.size <= 10000) { Text(tr(R.string.link_create)) }
                Picker(R.string.category, assign, listOf(null) + book.categories.keys, { book.categories[it]?.name ?: uncategorized }) { assign = it }
                val editable = selection.keys.all { id ->
                    val tx = book.transactions.getValue(id)
                    tx.transferId == null && tx.splits.isEmpty() && tx.refundOfId == null && tx.source != "adjustment"
                }
                if (editable) Row {
                    TextButton({ pending = "categorize" }) { Text(tr(R.string.save)) }
                    TextButton({ pending = "hide" }) { Text(tr(R.string.hide)) }
                    TextButton({ pending = "delete" }) { Text(tr(R.string.delete)) }
                }
            }
            if (filter.amount.isNotBlank() && minor(filter.amount) == null) Text(tr(R.string.field_amount), color = MaterialTheme.colorScheme.error)
            if (rows == null) LinearProgressIndicator()
            if (rows?.isEmpty() == true) Text(tr(if (book.snapshot.transactions.isEmpty()) R.string.empty else R.string.nothing))
        }
        items(rows.orEmpty(), key = { it.id }) { tx ->
            Row {
                if (selecting) Checkbox(selection.containsKey(tx.id), { on ->
                    if (on) selection[tx.id] = true else selection.remove(tx.id)
                })
                Entry(tx, book, edit)
            }
        }
    }
}
@Composable fun AccountPage(book: Book, edit: (Editor) -> Unit, reconcile: (Account) -> Unit, find: () -> Unit, online: Boolean, filter: (Long) -> Unit) {
    LazyColumn(contentPadding = space) {
        item { Button({ edit(Editor(Kind.ACCOUNT)) }) { Text("+ " + tr(R.string.account)) } }
        item { TextButton({ find() }, enabled = online) { Text(tr(R.string.find_transfers)) } }
        items(book.snapshot.accounts, key = { it.id }) { account ->
            ListItem(modifier = Modifier.clickable { filter(account.id) },
                headlineContent = { Text(account.name + if (account.archived) " · " + tr(R.string.archived) else "") },
                supportingContent = { Text(tr(R.string.accepted) + ": ${moneyLabel(book.balances.getValue(account.id))} ${account.currency}") },
                trailingContent = { TextButton({ edit(Editor(Kind.ACCOUNT, account.id)) }) { Text(tr(R.string.edit)) } })
            TextButton({ reconcile(account) }, enabled = online) {
                Text(tr(if (account.archived) R.string.receipts else R.string.reconcile))
            }
            HorizontalDivider()
        }
    }
}
@Composable fun BudgetPage(book: Book, session: Session, collapsed: Set<Long>, edit: (Editor) -> Unit, filter: (Long) -> Unit) {
    val grouped = remember(book) { book.snapshot.categories.groupBy { it.groupId } }
    LazyColumn(contentPadding = space) {
        item {
            Period(book, session)
            NumberLine(R.string.available, book.month?.available?.toLong(), book.currency)
            NumberLine(R.string.assigned, book.month?.assigned?.toLong(), book.currency)
            NumberLine(R.string.overspent, book.month?.overspent?.toLong(), book.currency)
            if (book.month != null) TextButton({ session.explain(book) }) { Text(tr(R.string.explain_budget)) }
            Button({ edit(Editor(Kind.GROUP)) }) { Text("+ " + tr(R.string.group)) }
            if (book.snapshot.groups.isNotEmpty()) Button({ edit(Editor(Kind.CATEGORY)) }) { Text("+ " + tr(R.string.category)) }
        }
        book.snapshot.groups.forEach { group ->
            val closed = group.id in collapsed
            val categories = grouped[group.id].orEmpty()
            item(key = "group:${group.id}") {
                val kind = when (group.kind) {
                    "income" -> R.string.income
                    "goal" -> R.string.goal
                    else -> R.string.expense
                }
                val action = tr(if (closed) R.string.expand else R.string.collapse)
                Row(Modifier.fillMaxWidth()) {
                    TextButton({ session.toggleGroup(group.id) }, Modifier.weight(1f)) {
                        Text("${group.name} · ${tr(kind)} (${categories.size}) · $action")
                    }
                    TextButton({ edit(Editor(Kind.GROUP, group.id)) }) { Text(tr(R.string.edit)) }
                }
            }
            if (!closed) items(categories, key = { "category:${it.id}" }) { category ->
                val cell = book.month?.categories?.get(category.id.toString())
                ListItem(headlineContent = { Text(category.name + if (category.archived) " · " + tr(R.string.archived) else "") },
                    modifier = Modifier.clickable { filter(category.id) },
                    supportingContent = {
                        if (cell != null) Column {
                            cell.goal?.let { goal ->
                                Text(tr(R.string.funded) + ": ${moneyLabel(goal.funded.toLong())} / ${moneyLabel(goal.target.toLong())} ${book.currency} · ${goal.percent}%")
                                if (!category.archived && goal.target.toLong() > 0) {
                                    var months by remember(category.id, book.period) { mutableStateOf("") }
                                    Field(R.string.month_count, months) { months = it }
                                    val count = months.toIntOrNull()
                                    TextButton({ session.plan(book, category, checkNotNull(count)) }, enabled = count != null && count in 1..120) {
                                        Text(tr(R.string.distribute))
                                    }
                                }
                            }
                            Text(tr(R.string.spent) + ": " + moneyLabel(cell.spent.toLong()))
                            Text(tr(R.string.remaining) + ": " + moneyLabel(cell.balance.toLong()) + " " + book.currency)
                            TextButton({ edit(Editor(Kind.BUDGET, category.id)) }) {
                                Text(tr(R.string.assigned) + ": " + moneyLabel(cell.assigned.toLong()))
                            }
                        }
                    }, trailingContent = { TextButton({ edit(Editor(Kind.CATEGORY, category.id)) }) { Text(tr(R.string.edit)) } })
            }
        }
    }
}
