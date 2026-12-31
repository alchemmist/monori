package io.monori.app

import java.math.BigDecimal
import java.text.NumberFormat
import java.time.LocalDate
import java.time.format.DateTimeFormatter
import java.time.format.FormatStyle
import java.util.Locale

// Presentation only: never round through Double or parse these labels back as input.
class Display(locale: Locale) {
    private val money = NumberFormat.getNumberInstance(locale).apply {
        maximumFractionDigits = 2
        minimumFractionDigits = 2
        isGroupingUsed = true
    }
    private val date = DateTimeFormatter.ofLocalizedDate(FormatStyle.MEDIUM).withLocale(locale)
    fun amount(minor: Long): String = money.format(BigDecimal.valueOf(minor, 2))
    fun day(timestamp: String): String {
        val civil = timestamp.take(10)
        return runCatching { LocalDate.parse(civil).format(date) }.getOrDefault(civil)
    }
}
