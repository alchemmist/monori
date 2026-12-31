package io.monori.app

import org.junit.Assert.*
import org.junit.Test

class StatementTest {
    private val row = ImportRow("2026-03-01", -150, "RUB", "Tea", "Drinks", "", "", false, 1, 5, 5, "Rule")
    private val preview = Statement(listOf(row), emptyList())
    private val account = Account(1, "Cash", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet")

    @Test fun validatesUtf8BeforeUpload() {
        assertEquals("Чай", readStatement("\uFEFFЧай".byteInputStream()))
        for (invalid in listOf(byteArrayOf(), byteArrayOf(-1), byteArrayOf(0), ByteArray(2097153))) {
            assertThrows(InvalidStatement::class.java) { readStatement(invalid.inputStream()) }
        }
    }
    @Test fun incompleteChecksCannotReplacePreview() {
        for (result in listOf(StatementChecks(emptyList(), listOf(StatementPrediction(null, ""))),
            StatementChecks(listOf(false), emptyList()))) {
            assertThrows(IllegalArgumentException::class.java) { preview.checked(result) }
        }
    }
    @Test fun noCommitToWrongCurrencyOrInvalidAccount() {
        val draft = StatementDraft(preview)
        for (accounts in listOf(emptyMap(), mapOf(1L to account.copy(archived = true)), mapOf(1L to account.copy(currency = "USD")))) {
            assertThrows(IllegalArgumentException::class.java) { draft.commit(accounts) }
        }
        val invalid = StatementDraft(preview.copy(errors = listOf(StatementIssue(3, "bad row"))))
        assertThrows(IllegalArgumentException::class.java) { invalid.commit(mapOf(1L to account)) }
    }
    @Test fun automaticRestorationNeedsFreshPrediction() {
        val manual = StatementDraft(preview).edit(0) { it.copy(categoryId = 2, categoryManual = true, comment = "") }
        val automatic = manual.edit(0) { it.copy(categoryManual = false) }
        assertTrue(automatic.needsCheck)
        val result = automatic.rows().checked(StatementChecks(listOf(true), listOf(StatementPrediction(8, "New rule"))))
        assertEquals("New rule", result.rows.single().comment)
        assertEquals(8L, result.rows.single().categoryId)
        assertTrue(result.rows.single().duplicate)
    }
}
