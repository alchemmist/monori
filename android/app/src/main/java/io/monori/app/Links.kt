package io.monori.app

import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.res.stringResource as tr
import kotlinx.serialization.json.*

internal data class Line(val uid: String? = null, val category: Long? = null, val amount: String = "", val comment: String = "")

internal class SplitDraft(tx: Tx?) {
    private val initial = tx?.splits.orEmpty().map {
        val p = wire.decodeFromJsonElement<Part>(it)
        Line(p.uid, p.categoryId, major(p.amount), p.comment)
    }.ifEmpty { listOf(Line(), Line()) }
    val lines = initial.toMutableStateList()
    var expanded by mutableStateOf(false)
    fun dirty() = lines != initial
    fun reset() { lines.clear(); lines.addAll(initial); expanded = false }
}

@Composable internal fun Links(tx: Tx, original: Revision, state: State, session: Session, draft: SplitDraft, save: (Write) -> Unit) {
    var confirm by remember { mutableStateOf<Write?>(null) }
    val endpoint = "transactions/${tx.id}/refund"
    val book = original.book
    val ready = !state.stale && !state.busy
    if (tx.refundOfId != null) {
        TextButton({ confirm = Write(endpoint, method = "DELETE") }, enabled = ready) { Text(tr(R.string.unlink)) }
    } else {
        val splitting = draft.expanded
        var reset by remember { mutableStateOf(false) }
        if (tx.amount > 0 && tx.splits.isEmpty() && !splitting) {
            TextButton({ session.purchases(tx.id) }, enabled = ready) { Text(tr(R.string.link)) }
            (state.review as? Purchases)?.let { candidates ->
                if (candidates.rows.isEmpty()) Text(tr(R.string.empty))
                candidates.rows.forEach { purchase ->
                    val options: List<JsonObject?> = purchase.splits.ifEmpty { listOf(null) }
                    options.forEach { part ->
                        val category = part?.text("categoryId")?.toLong() ?: purchase.categoryId
                        TextButton({ confirm = Write(endpoint, buildJsonObject {
                            put("originalId", purchase.id)
                            if (part != null) put("partUid", part.text("uid"))
                        }, "PUT") }, enabled = ready) {
                            Text("${dayLabel(purchase.date)} · ${purchase.description} · ${book.categories[category]?.name.orEmpty()} · " +
                                moneyLabel(part?.text("amount")?.toLong() ?: purchase.amount))
                        }
                    }
                }
            }
        }
        TextButton({ draft.expanded = !splitting }, enabled = ready) { Text(tr(R.string.parts)) }
        if (splitting) {
            val lines = draft.lines
            if (draft.dirty()) TextButton({ reset = true }) { Text(tr(R.string.reset)) }
            if (reset) AlertDialog({ reset = false }, title = { Text(tr(R.string.discard)) },
                confirmButton = { TextButton({ reset = false; draft.reset() }) { Text(tr(R.string.yes)) } },
                dismissButton = { TextButton({ reset = false }) { Text(tr(R.string.cancel)) } })
            Text(tr(R.string.sum))
            lines.forEachIndexed { index, line ->
                Field(R.string.amount, line.amount) { lines[index] = line.copy(amount = it) }
                Picker(R.string.category, line.category, book.categories.keys.toList(), { book.categories[it]?.name ?: "—" }) {
                    lines[index] = line.copy(category = it)
                }
                Field(R.string.comment, line.comment) { lines[index] = line.copy(comment = it) }
                if (lines.size > 2) TextButton({ lines.removeAt(index) }) { Text(tr(R.string.delete)) }
            }
            TextButton({ lines.add(Line()) }) { Text(tr(R.string.add_part)) }
            Button({ session.split(tx, lines.map { Part(it.uid, minor(it.amount)!!, it.category!!, it.comment) }, original) },
                enabled = ready && lines.all { minor(it.amount) != null && it.category != null }) { Text(tr(R.string.split)) }
            if (tx.splits.isNotEmpty()) TextButton({
                confirm = Write("transactions/${tx.id}/splits", buildJsonObject { putJsonArray("parts") {} }, "PUT")
            }) { Text(tr(R.string.clear_parts)) }
        }
    }
    confirm?.let { write ->
        AlertDialog({ confirm = null }, title = { Text(tr(R.string.approve)) }, confirmButton = {
            Button({ confirm = null; save(write) }, enabled = ready) { Text(tr(R.string.yes)) }
        }, dismissButton = { TextButton({ confirm = null }) { Text(tr(R.string.cancel)) } })
    }
}

@Composable fun RowActions(tx: Tx, book: Book, enabled: Boolean, save: (Write) -> Unit) {
    var pending by remember { mutableStateOf<Write?>(null) }
    val transfer = tx.transferId
    if (transfer == null) {
        ConvertTransfer(tx, book, enabled) { pending = it }
        TextButton({ pending = Write("transactions/${tx.id}", buildJsonObject { put("hidden", true) }, "PATCH") }, enabled = enabled) { Text(tr(R.string.hide)) }
    } else if (transfer.matches(Regex("[A-Za-z0-9_-]+"))) {
        book.snapshot.transactions.firstOrNull { it.transferId == transfer && it.id != tx.id }?.let {
            Text("${book.accounts[it.accountId]?.name} · ${moneyLabel(it.amount)} ${book.accounts[it.accountId]?.currency}")
        }
        TextButton({ pending = Write("transfers/$transfer", method = "DELETE") }, enabled = enabled) { Text(tr(R.string.transfers_unlink)) }
        TextButton({ pending = Write("transfers/$transfer/with-legs", method = "DELETE") }, enabled = enabled) { Text(tr(R.string.transfers_delete)) }
    }
    pending?.let { write ->
        AlertDialog({ pending = null }, title = { Text(tr(if (write.path.endsWith("/with-legs")) R.string.confirm else R.string.approve)) },
            text = if (write.createsTransfer) {{ Text(tr(R.string.pair_warning)) }} else null,
            confirmButton = { Button({ pending = null; save(write) }, enabled = enabled) { Text(tr(R.string.yes)) } },
            dismissButton = { TextButton({ pending = null }) { Text(tr(R.string.cancel)) } })
    }
}

@Composable private fun ConvertTransfer(tx: Tx, book: Book, enabled: Boolean, confirm: (Write) -> Unit) {
    var expanded by remember { mutableStateOf(false) }
    if (tx.source == "adjustment" || tx.refundOfId != null || tx.splits.isNotEmpty()) return
    TextButton({ expanded = !expanded }, enabled = enabled) { Text(tr(R.string.convert_tx)) }
    if (!expanded) return
    val options by produceState<TransferOptions?>(null, book, tx) {
        value = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { TransferOptions(book, tx) }
    }
    val choices = options ?: return LinearProgressIndicator()
    if (choices.accounts.isEmpty()) { Text(tr(R.string.nothing)); return }
    var account by remember { mutableStateOf<Long?>(null) }
    Picker(R.string.other_account, account, choices.accounts.map { it.id }, { book.accounts[it]?.name ?: "—" }) { account = it }
    val target = account ?: return
    Text("${dayLabel(tx.date)} · ${moneyLabel(-tx.amount)} ${book.accounts[target]?.currency}")
    Button({ confirm(choices.convert(target)) }, enabled = enabled) { Text(tr(R.string.new_leg)) }
    val matches = remember(target, choices) { choices.matches.filter { it.accountId == target } }
    if (matches.isNotEmpty()) {
        var selected by remember(target) { mutableStateOf<Tx?>(null) }
        Picker(R.string.pair_leg, selected, matches, { row ->
            row?.let { "${it.date.take(10)} · ${it.description} · #${it.id}" } ?: "—"
        }) { selected = it }
        selected?.let { row -> Button({ confirm(choices.link(row)) }, enabled = enabled) { Text(tr(R.string.pair_leg)) } }
    }
}
