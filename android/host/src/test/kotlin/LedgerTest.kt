package io.monori.app

import kotlinx.coroutines.runBlocking
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class LedgerTest {
    private val purchase = Tx(1, "2026-01-02T10:00:00", 1, -325, "Tea", 2, "Кофе", "manual", false, null, null, null, emptyList())
    private val rows = listOf(purchase, purchase.copy(id = 2, accountId = 3),
        purchase.copy(id = 3, categoryId = null, splits = listOf(buildJsonObject { put("categoryId", 4) })),
        purchase.copy(id = 4, categoryId = null, date = "2026-02-02"))

    @Test fun orderAndCombinedFilters() = runBlocking {
        assertEquals(listOf(4L, 3L, 2L, 1L), LedgerFilter().apply(rows).map { it.id })
        val filter = LedgerFilter(account = 1, category = 2, query = "коФЕ", amount = "-3,25", date = "2026-01")
        assertEquals(listOf(purchase), filter.apply(rows))
        assertTrue(filter.copy(amount = "-3,251").apply(rows).isEmpty())
        assertEquals(3L, filter.copy(category = 4).apply(rows).single().id)
    }

    @Test fun uncategorizedExcludesLinkedAndSystemRows() = runBlocking {
        val plain = rows.last()
        val extra = listOf(plain.copy(id = 5, refundOfId = 1), plain.copy(id = 6, transferId = "pair"),
            plain.copy(id = 7, source = "adjustment"))
        assertEquals(listOf(plain), LedgerFilter(category = 0).apply(rows + extra))
    }
}
