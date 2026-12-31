package io.monori.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp

@Composable fun ReconcileAccount(data: Reconciliation, submit: (Write) -> Unit) {
    val account = data.account
    var input by remember(data) { mutableStateOf("") }
    LazyColumn(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        item { Text("${account.name} · ${account.currency}", style = MaterialTheme.typography.titleLarge) }
        if (!account.archived) item {
            Text(tr(R.string.reconcile_notice))
            Field(R.string.actual_balance, input) { input = it }
            val command = data.command(input)
            if (input.isNotEmpty() && command == null) Text(tr(R.string.field_amount), color = MaterialTheme.colorScheme.error)
            Button({ command?.let(submit) }, enabled = command != null) { Text(tr(R.string.reconcile)) }
        }
        item { Text(tr(R.string.receipts), style = MaterialTheme.typography.titleMedium) }
        if (data.history.isEmpty()) item { Text(tr(R.string.empty)) }
        items(data.history, key = { it.id }) { Receipt(it, account.currency) }
    }
}

@Composable fun ReconcileConfirmation(account: Account, write: Write, enabled: Boolean, cancel: () -> Unit, confirm: () -> Unit) {
    val actual = checkNotNull(write.data).text("actualBalance").toLong()
    AlertDialog(cancel, title = { Text(tr(R.string.reconcile_confirm)) }, text = {
        Column {
            Text("${account.name} · ${moneyLabel(actual)} ${account.currency}", style = MaterialTheme.typography.titleMedium)
            Text(tr(R.string.reconcile_notice))
        }
    }, confirmButton = { Button(confirm, enabled = enabled) { Text(tr(R.string.reconcile)) } },
        dismissButton = { TextButton(cancel) { Text(tr(R.string.cancel)) } })
}

@Composable fun BalanceResult(result: VerifiedBalance) {
    LazyColumn {
        item { Text(tr(R.string.reconcile_done), style = MaterialTheme.typography.titleLarge) }
        item { Text(result.account.name); Receipt(result.receipt, result.account.currency) }
    }
}

@Composable private fun Receipt(receipt: BalanceReceipt, currency: String) {
    Text("${dayLabel(receipt.createdAt)} · #${receipt.id}", style = MaterialTheme.typography.titleMedium)
    Text(tr(R.string.computed_balance) + ": ${moneyLabel(receipt.computedBalance)} $currency")
    Text(tr(R.string.actual_balance) + ": ${moneyLabel(receipt.actualBalance)} $currency")
    if (receipt.delta == 0L) Text(tr(R.string.reconcile_matched))
    else Text(tr(R.string.adjustment) + ": ${moneyLabel(receipt.delta)} $currency" +
        (receipt.adjustmentTxId?.let { " · #$it" } ?: ""))
    HorizontalDivider()
}
