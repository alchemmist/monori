package io.monori.app

import java.util.Locale
import org.junit.Assert.*
import org.junit.Test

class DisplayTest {
    @Test fun exactMinorUnitsAndLocale() {
        val english = Display(Locale.US)
        val russian = Display(Locale.forLanguageTag("ru-RU"))
        assertEquals("90,071,992,547,409.91", english.amount(9007199254740991L))
        assertEquals("-0.01", english.amount(-1L))
        assertEquals("1 234,50", russian.amount(123450).replace('\u00a0', ' ').replace('\u202f', ' '))
        assertEquals("1.00", english.amount(100))
    }
    @Test fun civilDayDoesNotShiftAtMidnight() {
        val display = Display(Locale.US)
        assertEquals("Dec 31, 2026", display.day("2026-12-31T23:59:59-08:00"))
        assertEquals("2026-02-30", display.day("2026-02-30"))
    }
}
