package io.monori.app

import java.time.YearMonth
import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class PlanningTest {
    private val goal = Category(7, "Holiday", 1, false, 100, null)
    private fun book(vararg cells: Allocation): Book {
        val snapshot = Snapshot(emptyList(), listOf(Group(1, "Goals", "goal")),
            listOf(goal, goal.copy(id = 8)), emptyList(), 0,
            cells.map { wire.encodeToJsonElement(it).jsonObject }, emptyList())
        return Kernel.project(snapshot, YearMonth.of(2026, 12))
    }

    @Test fun crossYearAndObsoleteCells() {
        val january = Allocation(7, 2027, 1, 10)
        val before = book(january, january.copy(month = 2), january.copy(categoryId = 8, month = 3))
        val plan = Kernel.distribute(before, goal, 2)
        assertEquals(listOf(Allocation(7, 2026, 12, 50), january.copy(amount = 50), january.copy(month = 2, amount = 0)), plan.cells)
        assertThrows(IllegalStateException::class.java) { plan.apply().verifyBudget(before.snapshot) }
        plan.apply().verifyBudget(book(plan.cells[0], plan.cells[1]).snapshot)
    }

    @Test fun fullyFundedAndInvalidInputs() {
        val before = book(Allocation(7, 2026, 11, 100), Allocation(7, 2026, 12, 20))
        assertEquals(0L, Kernel.distribute(before, goal, 1).cells.single().amount)
        for (invalid in listOf(0, 121)) assertThrows(IllegalArgumentException::class.java) {
            Kernel.distribute(before, goal, invalid)
        }
        assertThrows(IllegalArgumentException::class.java) { Kernel.distribute(before, goal.copy(archived = true), 1) }
    }
}
