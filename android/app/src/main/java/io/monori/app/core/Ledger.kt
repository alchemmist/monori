package io.monori.app

import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive

// In-memory only. Do not copy search text or amounts into Android saved state.
data class LedgerFilter(
    val account: Long? = null, val category: Long? = null, val query: String = "",
    val date: String = "", val amount: String = "", val linked: LinkedRows? = null
) {
    suspend fun apply(rows: List<Tx>): List<Tx> {
        // GET snapshot orders by date then ID ascending. Reverse both keys as on web.
        val newest = rows.asReversed()
        if (this == LedgerFilter()) return newest
        val search = query.trim()
        val amountFilter = if (amount.isBlank()) null else minor(amount) ?: return emptyList()
        val context = currentCoroutineContext()
        return newest.filterIndexed { index, tx ->
            if (index % 256 == 0) context.ensureActive()
            (linked == null || tx.id in linked.ids) && (account == null || account == tx.accountId) && tx.date.startsWith(date.trim()) &&
                (amountFilter == null || tx.amount == amountFilter) &&
                (search.isEmpty() || tx.description.contains(search, true) || tx.comment.contains(search, true)) &&
                when (category) {
                    null -> true
                    0L -> tx.categoryId == null && tx.splits.isEmpty() && tx.transferId == null &&
                        tx.refundOfId == null && tx.source != "adjustment"
                    else -> tx.categoryId == category || tx.splits.any { it.text("categoryId").toLong() == category }
                }
        }
    }
}
