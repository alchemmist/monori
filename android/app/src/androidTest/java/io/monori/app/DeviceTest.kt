package io.monori.app

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.time.YearMonth

// Run only on a fresh disposable emulator. Do not clear any existing user's data.
class DeviceTest {
    @get:Rule val rule = createAndroidComposeRule<MainActivity>()

    @Test fun invalidServerStaysOnConnectionScreen() {
        val connect = rule.activity.getString(R.string.connect)
        val error = rule.activity.getString(R.string.address)
        rule.waitUntil(5000) { rule.onAllNodes(hasText(connect) and isEnabled()).fetchSemanticsNodes().isNotEmpty() }
        rule.onNode(hasSetTextAction()).performTextReplacement("http://example.org")
        rule.onNodeWithText(connect).performClick()
        rule.onNodeWithText(error).assertIsDisplayed()
        rule.activityRule.scenario.recreate()
        rule.onNodeWithText(error).assertIsDisplayed()
    }

    @Test fun privateCacheRoundTripAndRemoval() {
        val context = rule.activity.applicationContext
        val file = java.io.File(context.noBackupFilesDir, "session.v1")
        assertFalse("Requires disposable empty emulator", file.exists())
        val vault = PrivateVault(context)
        val snapshot = Snapshot(emptyList(), emptyList(), emptyList(), emptyList(), 0, emptyList(), emptyList())
        val saved = Saved(1, "https://example.org/api", User(1, "test@example.org"), "synthetic-only", 100, snapshot)
        try {
            vault.replace(saved)
            val bytes = file.readBytes()
            assertFalse(bytes.decodeToString().contains(saved.bearer))
            assertEquals(saved.user, PrivateVault(context).read()?.user)
            bytes[bytes.lastIndex] = (bytes.last().toInt() xor 1).toByte()
            file.writeBytes(bytes)
            assertTrue(runCatching { vault.read() }.isFailure)
        } finally { vault.clear() }
        assertNull(vault.read())
    }

    @Test fun packagedRustUsesFreshState() {
        for (opening in listOf(325L, -89L)) {
            val account = Account(1, "Cash", "cash", false, opening, "2026-01-01", "RUB", false, "#eeeeee", "wallet")
            val data = Snapshot(listOf(account), emptyList(), emptyList(), emptyList(), 0, emptyList(), emptyList())
            val report = Kernel.project(data, YearMonth.of(2026, 1))
            assertEquals(opening, report.balances[1L])
            assertNotNull(report.month)
        }
    }
}
