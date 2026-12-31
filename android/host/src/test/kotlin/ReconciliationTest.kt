package io.monori.app

import org.junit.Assert.*
import org.junit.Test
import java.time.YearMonth

class ReconciliationTest {
    private val account = Account(1, "Cash", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet")
    private val old = BalanceReceipt(2, "2026-03-01", 0, 0, 0, null)
    private val review = Reconciliation(account, listOf(old))
    private val snapshot = Snapshot(listOf(account), emptyList(), emptyList(), emptyList(), 0, emptyList(), emptyList())

    @Test fun noAccidentalZeroOrArchivedWrite() {
        for (invalid in listOf("", "1.123", "90071992547409.92")) assertNull(review.command(invalid))
        assertNull(Reconciliation(account.copy(archived = true), emptyList()).command("50"))
        assertEquals("0", review.command("0")!!.data!!.text("actualBalance"))
        assertEquals("-325", review.command("-3,25")!!.data!!.text("actualBalance"))
    }

    @Test fun rejectOldAmbiguousOrMismatchedReceipt() {
        val book = Kernel.project(snapshot, YearMonth.of(2026, 3))
        val command = checkNotNull(review.command("0"))
        val latest = old.copy(id = 3)
        for (history in listOf(listOf(old), listOf(latest.copy(id = 4), latest, old),
            listOf(latest.copy(actualBalance = 1), old), listOf(latest.copy(adjustmentTxId = 9), old))) {
            assertThrows(IllegalStateException::class.java) { review.verify(command, 0, book, history) }
        }
        assertEquals(latest, review.verify(command, 0, book, listOf(latest, old)).receipt)
    }
}
