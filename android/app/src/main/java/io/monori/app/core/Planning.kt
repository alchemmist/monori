package io.monori.app

import java.time.YearMonth
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

@Serializable data class GoalProgress(val funded: String, val target: String, val percent: Int, val status: String)
@Serializable data class Allocation(val categoryId: Long, val year: Int, val month: Int, val amount: Long) {
    val period get() = YearMonth.of(year, month)
}
data class GoalPlan(val category: Category, val cells: List<Allocation>) : Review {
    fun apply() = Write("budgets/bulk", buildJsonObject { put("cells", wire.encodeToJsonElement(cells)) })
}
@Serializable data class BudgetOpening(val previous: String, val debt: String, val income: String,
    val opening: String, val transfers: String, val assigned: String, val available: String)
data class Explanation(val opening: BudgetOpening, val carry: Map<Long, Long>) : Review

fun Write.verifyBudget(snapshot: Snapshot) {
    val fields = checkNotNull(data)
    val expected = if (path == "budgets/bulk") wire.decodeFromJsonElement<List<Allocation>>(fields.getValue("cells"))
        else listOf(wire.decodeFromJsonElement<Allocation>(fields))
    val actual = snapshot.budgets.map { wire.decodeFromJsonElement<Allocation>(it) }
        .associateBy { it.categoryId to it.period }
    for (cell in expected) {
        val stored = actual[cell.categoryId to cell.period]
        if (cell.amount == 0L) check(stored == null) else check(stored == cell)
    }
}
