package io.monori.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.*

@Composable fun PairReview(data: Candidates, book: Book, submit: (Write) -> Unit) {
    LazyColumn(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item {
            Text(tr(R.string.find_transfers) + ": ${data.rows.size}", style = MaterialTheme.typography.titleLarge)
            TextButton({ submit(Write("transfers/detect", buildJsonObject {})) }) { Text(tr(R.string.scan_transfers)) }
        }
        if (data.rows.isEmpty()) item { Text(tr(R.string.nothing)) }
        items(data.rows, key = { "${it.out_tx_id}:${it.in_tx_id}" }) { pair ->
            val out = data.byId.getValue(pair.out_tx_id)
            val incoming = data.byId.getValue(pair.in_tx_id)
            var from by remember { mutableLongStateOf(out.accountId) }
            var to by remember { mutableLongStateOf(incoming.accountId) }
            if (pair.mismatch) Text(tr(R.string.pair_hint))
            Leg(out, book, from) { from = it }
            Leg(incoming, book, to) { to = it }
            if (from == to) Text(tr(R.string.correct_pair))
            val link = remember(from, to, book) { runCatching { reviewedPair(book, out, incoming, from, to) }.getOrNull() }
            Button({ link?.let(submit) }, enabled = link != null) { Text(tr(R.string.pair_leg)) }
            TextButton({ submit(pair.dismiss()) }) { Text(tr(R.string.dismiss_pair)) }
            HorizontalDivider()
        }
    }
}

@Composable private fun Leg(tx: Tx, book: Book, selected: Long, change: (Long) -> Unit) {
    val original = book.accounts.getValue(tx.accountId)
    Text("${dayLabel(tx.date)} · ${tx.description} · ${moneyLabel(tx.amount)} ${original.currency}")
    Text("#${tx.id} · ${original.name}")
    val accounts = book.snapshot.accounts.filter { !it.archived && it.currency == original.currency }
    Picker(R.string.account, selected, accounts.map { it.id }, { book.accounts.getValue(it).name }, change)
}

@Composable fun PairConfirmation(data: Candidates, write: Write, book: Book, enabled: Boolean, cancel: () -> Unit, confirm: () -> Unit) {
    val message = when (write.path) {
        "transfers/detect" -> R.string.scan_confirm
        "transfers/suggestions/dismiss" -> R.string.dismiss_pair_confirm
        else -> R.string.pair_changes
    }
    AlertDialog(cancel, title = { Text(tr(message)) }, text = {
        if (write.path != "transfers/detect") Column {
            val fields = checkNotNull(write.data)
            for ((id, key) in listOf("outTxId" to "fromAccountId", "inTxId" to "toAccountId")) {
                val leg = data.byId.getValue(fields.text(id).toLong())
                val target = book.accounts.getValue(fields[key]?.jsonPrimitive?.long ?: leg.accountId)
                Text("#${leg.id} · ${leg.description} · ${moneyLabel(leg.amount)} ${target.currency} · ${target.name}")
            }
        }
    }, confirmButton = { Button(confirm, enabled = enabled) { Text(tr(R.string.yes)) } },
        dismissButton = { TextButton(cancel) { Text(tr(R.string.cancel)) } })
}
