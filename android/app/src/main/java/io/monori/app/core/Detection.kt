package io.monori.app

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

@Serializable data class Candidate(val out_tx_id: Long, val in_tx_id: Long, val mismatch: Boolean) {
    fun dismiss() = Write("transfers/suggestions/dismiss", buildJsonObject {
        put("outTxId", out_tx_id); put("inTxId", in_tx_id)
    })
}
@Serializable data class Candidates(val rows: List<Candidate>, val transactions: List<Tx>) : Review {
    val byId by lazy { transactions.associateBy { it.id } }
    fun matches(book: Book) = rows.all { pair ->
        val out = byId[pair.out_tx_id]
        val incoming = byId[pair.in_tx_id]
        out != null && incoming != null && out == book.transactions[out.id] && incoming == book.transactions[incoming.id]
    }
}

fun reviewedPair(book: Book, out: Tx, incoming: Tx, source: Long, destination: Long): Write {
    require(out.amount < 0 && incoming.amount > 0 && incoming.amount == -out.amount && source != destination)
    require(book.transactions[out.id] == out && book.transactions[incoming.id] == incoming)
    val from = book.accounts.getValue(source)
    val to = book.accounts.getValue(destination)
    require(!from.archived && !to.archived && from.currency == to.currency)
    require(from.currency == book.accounts[out.accountId]?.currency && to.currency == book.accounts[incoming.accountId]?.currency)
    return Write("transfers/link", buildJsonObject {
        put("outTxId", out.id); put("inTxId", incoming.id)
        putJsonArray("originalAccounts") { add(out.accountId); add(incoming.accountId) }
        putJsonArray("accountNames") { add(from.name); add(to.name) }
        if (source != out.accountId) put("fromAccountId", source)
        if (destination != incoming.accountId) put("toAccountId", destination)
    })
}

@Serializable data class MatchedPair(val id: String, val out_tx_id: Long, val in_tx_id: Long)
@Serializable data class Detection(val merged: List<MatchedPair>, val suggested: Int) : Review {
    fun verify(book: Book) {
        for (pair in merged) {
            check(book.transactions[pair.out_tx_id]?.transferId == pair.id)
            check(book.transactions[pair.in_tx_id]?.transferId == pair.id)
        }
    }
}
