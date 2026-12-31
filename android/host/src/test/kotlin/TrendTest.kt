package io.monori.app

import java.time.YearMonth
import org.junit.Assert.*
import org.junit.Test

class TrendTest {
    private val cash = Account(1, "Cash", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet")
    private val purchase = Tx(1, "2025-12-29", 1, -325, "Tea", 1, "", "manual", false, null, null, null, emptyList())
    private val data = Snapshot(listOf(cash, cash.copy(id = 2)),
        listOf(Group(1, "Daily", "expense"), Group(2, "Salary", "income")),
        listOf(Category(1, "Tea", 1, false, null, null), Category(2, "Pay", 2, false, null, null)),
        listOf(purchase, purchase.copy(id = 2, date = "2026-01-03", accountId = 2, amount = 1000, categoryId = 2)),
        2, emptyList(), emptyList())
    private val january = YearMonth.of(2026, 1)

    @Test fun rollingWindowDoesNotChangeMonthTotals() {
        val book = Kernel.project(data, january)
        assertEquals(6, book.history.size)
        assertEquals(YearMonth.of(2025, 8), book.history.first().period)
        assertNull(book.history.first().totals)
        assertEquals("-325", book.history[4].totals?.net)
        assertEquals("1000", book.history.last().totals?.net)
        assertEquals(1000L, book.net)
        assertEquals(0L, book.expense)
    }
    @Test fun respectsAccountAndCurrencyConstraints() {
        val cashOnly = Kernel.project(data, january, 1)
        assertNull(cashOnly.history.last().totals)
        assertEquals("325", cashOnly.history[4].totals?.expense)
        val mixed = Kernel.project(data.copy(accounts = listOf(cash, cash.copy(id = 2, currency = "USD"))), january)
        assertTrue(mixed.history.isEmpty())
        assertNull(mixed.net)
    }
}
