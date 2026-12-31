package io.monori.app

import org.junit.Assert.*
import org.junit.Test
import java.time.YearMonth

class CurrencyTest {
    private val usd = CurrencyEntry("USD", "Dollar", "$", 2, true)
    @Test fun orderedPickerRespectsServerAndSupportedPrecision() {
        val catalog = CurrencyCatalog(listOf(usd, usd.copy(code = "CHF", accountPicker = false),
            usd.copy(code = "JPY", minorUnits = 0), usd.copy(code = "RUB")))
        assertEquals(listOf("USD", "RUB"), catalog.options.map { it.code })
        assertEquals("USD", catalog.initial("USD"))
        assertEquals("RUB", catalog.initial("CHF"))
        assertThrows(IllegalArgumentException::class.java) { CurrencyCatalog(listOf(usd, usd)) }
        assertThrows(IllegalArgumentException::class.java) { CurrencyCatalog(emptyList()) }
    }
    @Test fun archivedTrackingAccountsStillAffectReports() {
        val old = Account(1, "Cash", "cash", true, 0, null, "GBP", true, "#eeeeee", "wallet")
        val data = Snapshot(listOf(old), emptyList(), emptyList(), emptyList(), 0, emptyList(), emptyList())
        val book = Kernel.project(data, YearMonth.of(2026, 3))
        assertFalse(book.introducesMixedCurrency("GBP"))
        assertTrue(book.introducesMixedCurrency("USD"))
    }
}
