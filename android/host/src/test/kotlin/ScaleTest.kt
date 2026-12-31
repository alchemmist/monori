package io.monori.app

import java.time.YearMonth
import org.junit.Assert.*
import org.junit.Test
import kotlin.system.measureTimeMillis

class ScaleTest {
    @Test fun projection() {
        val count = System.getenv("MONORI_SCALE")?.toInt() ?: 1000
        val data = Snapshot(
            listOf(Account(1, "Cash", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet")),
            listOf(Group(1, "Daily", "expense")), listOf(Category(1, "Tea", 1, false, null, null)),
            List(count) { Tx(it+1L, "2026-01-03", 1, -25, "Чай", 1, "", "manual", false, null, null, null, emptyList()) },
            count, emptyList(), emptyList())
        val encoded = wire.encodeToString(data)
        lateinit var decoded: Snapshot
        val decode = measureTimeMillis { decoded = wire.decodeFromString<Snapshot>(encoded) }
        lateinit var result: Book
        val projection = measureTimeMillis { result = Kernel.project(decoded, YearMonth.of(2026,1)) }
        assertEquals(25L * count, result.expense)
        println("rows=$count decode_ms=$decode projection_ms=$projection")
    }
}
