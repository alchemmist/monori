package io.monori.app

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.semantics.*
import androidx.compose.ui.unit.dp
import java.time.format.DateTimeFormatter
import kotlin.math.abs

@Composable fun Trend(book: Book, browse: (LedgerFilter) -> Unit) {
    val locale = LocalConfiguration.current.locales[0]
    val format = remember(locale) { DateTimeFormatter.ofPattern("LLL yy", locale) }
    val dark = isSystemInDarkTheme()
    val income = if (dark) Color(0xff81d7aa) else Color(0xff246849)
    val expense = MaterialTheme.colorScheme.primary
    // Only graphical lengths are fractional. All labels and totals come directly from MFK.
    val scale = book.history.maxOf { point ->
        point.totals?.let { maxOf(abs(it.income.toLong()), abs(it.expense.toLong())) } ?: 0L
    }.coerceAtLeast(1L)
    OutlinedCard(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp)) {
            Text(tr(R.string.trend), style = MaterialTheme.typography.titleMedium)
            for (point in book.history) {
                val month = point.period.toString()
                Column(Modifier.fillMaxWidth().clickable(onClickLabel = tr(R.string.month_entries)) {
                    browse(LedgerFilter(account = book.scope, date = month))
                }.semantics(mergeDescendants = true) {}.padding(vertical = 8.dp)) {
                    Text(point.period.format(format), style = MaterialTheme.typography.labelLarge)
                    val totals = point.totals
                    if (totals == null) Text(tr(R.string.no_activity), style = MaterialTheme.typography.bodySmall)
                    else {
                        Band(tr(R.string.income), totals.income.toLong(), book.currency, scale, income)
                        Band(tr(R.string.expense), totals.expense.toLong(), book.currency, scale, expense)
                    }
                }
            }
        }
    }
}

@Composable private fun Band(label: String, amount: Long, currency: String, scale: Long, color: Color) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        Text(label, Modifier.weight(1f), style = MaterialTheme.typography.bodySmall)
        Text("${moneyLabel(amount)} $currency", style = MaterialTheme.typography.bodySmall)
    }
    Box(Modifier.fillMaxWidth().height(5.dp).background(MaterialTheme.colorScheme.surfaceVariant)) {
        val fraction = abs(amount).toFloat() / scale.toFloat()
        Box(Modifier.fillMaxWidth(fraction).fillMaxHeight().background(color))
    }
}
