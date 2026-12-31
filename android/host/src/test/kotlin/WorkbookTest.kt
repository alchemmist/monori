package io.monori.app

import okio.Buffer
import org.junit.Assert.*
import org.junit.Test

class WorkbookTest {
    private val source = byteArrayOf(80, 75, 3, 4, 17, 18)
    private val file = WorkbookFile.read(source.inputStream())
    private val account = Account(1, "Cash", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet")
    private val accounts = listOf(account, account.copy(id = 2, currency = "USD"), account.copy(id = 3, archived = true)).associateBy { it.id }
    private val rub = WorkbookSlot("a", "*42", "RUB", 1)
    private val usd = WorkbookSlot("b", "*42", "USD", 1)
    private val summary = WorkbookSummary(0, 0, 2, mapOf("2026" to 2), 1, 1, listOf(rub, usd), emptyList(), emptyList())
    private val mapping = mapOf("a" to 1L, "b" to 2L)

    @Test fun requiresCompleteCurrencySafeMapping() {
        val review = WorkbookReview(file, summary)
        assertEquals(listOf(account), rub.choices(accounts.values))
        assertTrue(review.valid(mapping, accounts))
        for (invalid in listOf(mapping - "a", mapping + ("b" to 1L), mapping + ("a" to 3L), mapping + ("a" to 999L))) {
            assertThrows(IllegalArgumentException::class.java) { review.commit(invalid, accounts, false) }
        }
        val errors = summary.copy(errors = listOf(RowIssue(1, "invalid")))
        assertFalse(WorkbookReview(file, errors).valid(mapping, accounts))
    }

    @Test fun commitUsesReviewedBytesAndExplicitPolicy() {
        val expected = source.copyOf()
        source.fill(0)
        val review = WorkbookReview(file, summary)
        for (overwrite in listOf(false, true)) {
            val form = checkNotNull(review.commit(mapping, accounts, overwrite).multipart)
            val parts = form.parts.associate { part ->
                val name = part.headers!!.get("Content-Disposition")!!.substringAfter("name=\"").substringBefore('"')
                name to Buffer().also { part.body.writeTo(it) }
            }
            assertArrayEquals(expected, parts.getValue("file").readByteArray())
            assertEquals(if (overwrite) "overwrite" else "skip", parts.getValue("budgetPolicy").readUtf8())
            assertEquals("false", parts.getValue("remember").readUtf8())
        }
    }

    @Test fun rejectsEmptyNonZipAndOversizeFiles() {
        for (data in listOf(byteArrayOf(), "bad".toByteArray(), source + ByteArray(8 * 1024 * 1024))) {
            assertThrows(InvalidWorkbook::class.java) { WorkbookFile.read(data.inputStream()) }
        }
    }
}
