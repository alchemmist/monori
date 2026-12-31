package io.monori.app

import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalConfiguration

@Composable private fun display(): Display {
    val locale = LocalConfiguration.current.locales[0]
    return remember(locale) { Display(locale) }
}

@Composable fun moneyLabel(value: Long) = display().amount(value)
@Composable fun dayLabel(timestamp: String) = display().day(timestamp)
