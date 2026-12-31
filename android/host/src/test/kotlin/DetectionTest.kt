package io.monori.app

import java.time.YearMonth
import org.junit.Assert.*
import org.junit.Test

class DetectionTest {
    private val source = Account(1, "Cash", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet")
    private val debit = Tx(1, "2026-03-01", 1, -500, "Transfer", null, "", "manual", false, null, null, null, emptyList())
    private val credit = debit.copy(id = 2, amount = 500)
    private val book = Kernel.project(Snapshot(listOf(source, source.copy(id = 2, name = "Savings"),
        source.copy(id = 3, archived = true), source.copy(id = 4, currency = "USD")),
        emptyList(), emptyList(), listOf(debit, credit), 2, emptyList(), emptyList()), YearMonth.of(2026, 3))

    @Test fun correctionPreservesReviewedIdentity() {
        val fields = reviewedPair(book, debit, credit, 1, 2).data!!
        assertEquals("[1,1]", fields.getValue("originalAccounts").toString())
        assertEquals("[\"Cash\",\"Savings\"]", fields.getValue("accountNames").toString())
        assertFalse("fromAccountId" in fields)
        assertEquals("2", fields.text("toAccountId"))
    }
    @Test fun rejectInvalidDestinationAndChangedEntries() {
        for (target in listOf(1L, 3L, 4L)) assertThrows(IllegalArgumentException::class.java) {
            reviewedPair(book, debit, credit, 1, target)
        }
        val candidates = Candidates(listOf(Candidate(1, 2, false)), listOf(debit, credit))
        assertTrue(candidates.matches(book))
        assertFalse(candidates.copy(transactions = listOf(debit, credit.copy(description = "Edited"))).matches(book))
        assertFalse(candidates.copy(transactions = listOf(debit)).matches(book))
    }
}
