package io.monori.app

import kotlinx.serialization.json.*

// Conversion preserves the original transaction. Linking must not insert a leg.
class TransferOptions(private val book: Book, private val original: Tx) {
    private val refunded = book.snapshot.transactions.mapNotNull { it.refundOfId }.toHashSet()
    private fun eligible(row: Tx) = row.amount != 0L && row.source != "adjustment" &&
        row.splits.isEmpty() && row.transferId == null && row.refundOfId == null && row.id !in refunded
    val accounts = if (!eligible(original) || book.accounts[original.accountId]?.archived != false) emptyList() else book.snapshot.accounts.filter {
        !it.archived && it.id != original.accountId && it.currency == book.accounts[original.accountId]?.currency
    }
    private val targets = accounts.map { it.id }.toSet()
    val matches = book.snapshot.transactions.asReversed().filter {
        it.accountId in targets && it.amount == -original.amount && eligible(it)
    }
    fun convert(account: Long): Write {
        require(account in targets)
        return Write("transfers/from-transaction/${original.id}", buildJsonObject { put("accountId", account) })
    }
    fun link(other: Tx): Write {
        require(other in matches)
        val out = if (original.amount < 0) original else other
        val incoming = if (original.amount > 0) original else other
        return reviewedPair(book, out, incoming, out.accountId, incoming.accountId)
    }
}

val Write.createsTransfer: Boolean get() = method == "POST" &&
    (path == "transfers" || path == "transfers/link" || path.startsWith("transfers/from-transaction/"))

fun Write.verifyTransfer(book: Book, transferId: String) {
    val legs = book.snapshot.transactions.filter { it.transferId == transferId }
    check(legs.size == 2 && legs[0].accountId != legs[1].accountId)
    val out = legs.single { it.amount < 0 }
    val incoming = legs.single { it.amount > 0 }
    check(out.amount == -incoming.amount)
    val fields = checkNotNull(data)
    when (path) {
        "transfers" -> check(out.accountId == fields.text("fromAccountId").toLong() &&
            incoming.accountId == fields.text("toAccountId").toLong() && incoming.amount == fields.text("amount").toLong())
        "transfers/link" -> {
            check(out.id == fields.text("outTxId").toLong() && incoming.id == fields.text("inTxId").toLong())
            val original = fields.getValue("originalAccounts").jsonArray
            check(out.accountId == (fields["fromAccountId"] ?: original[0]).jsonPrimitive.long)
            check(incoming.accountId == (fields["toAccountId"] ?: original[1]).jsonPrimitive.long)
        }
        else -> {
            val source = path.substringAfterLast('/').toLong()
            check(legs.single { it.id != source }.accountId == fields.text("accountId").toLong())
        }
    }
}
