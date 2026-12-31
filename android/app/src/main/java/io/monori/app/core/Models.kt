package io.monori.app

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*
import java.math.BigDecimal
import java.time.YearMonth

val wire = Json { ignoreUnknownKeys = true; explicitNulls = false }

@Serializable data class Account(
    val id: Long, val name: String, val type: String, val archived: Boolean,
    val openingBalance: Long, val openingDate: String?, val currency: String,
    val offBudget: Boolean = false, val color: String, val icon: String, val connectionId: Long? = null
)
@Serializable data class Group(val id: Long, val name: String, val kind: String)
@Serializable data class Category(
    val id: Long, val name: String, val groupId: Long, val archived: Boolean,
    val goalTarget: Long?, val goalTargetDate: String?
)
@Serializable data class Tx(
    val id: Long, val date: String, val accountId: Long, val amount: Long,
    val description: String, val categoryId: Long?, val comment: String,
    val source: String, val hidden: Boolean, val transferId: String?,
    val refundOfId: Long?, val refundPartId: String?, val splits: List<JsonObject>
)
@Serializable data class Snapshot(
    val accounts: List<Account>, val groups: List<Group>, val categories: List<Category>,
    val transactions: List<Tx>, val transactionsTotal: Int, val budgets: List<JsonObject>,
    val transfers: List<JsonObject>, val connections: List<Connection> = emptyList()
) {
    init {
        require(transactionsTotal == transactions.size && transactions.none { it.hidden })
        val ids = accounts.map { it.id }.toSet()
        require(transactions.all { it.accountId in ids })
    }
}
@Serializable data class User(val id: Long, val email: String)
@Serializable data class Policy(val enabled: Boolean, val ssoOnly: Boolean = false)
@Serializable data class Changes(val cursor: String, val refresh: Boolean)
@Serializable data class Cell(val assigned: String, val balance: String, val spent: String, val outflow: String, val goal: GoalProgress? = null)
@Serializable data class Month(
    val available: String, val assigned: String, val overspent: String,
    val categories: Map<String, Cell>
)
data class Book(
    val snapshot: Snapshot, val period: YearMonth, val balances: Map<Long, Long>,
    val scope: Long?, val breakdown: Map<String, Long>, val month: Month?, val income: Long?, val expense: Long?, val issue: String?, val net: Long?, val history: List<TrendPoint>
) {
    val transactions = snapshot.transactions.associateBy { it.id }
    val accounts = snapshot.accounts.associateBy { it.id }
    val categories = snapshot.categories.associateBy { it.id }
    val currency = snapshot.accounts.firstOrNull()?.currency.orEmpty()
}

@Serializable private class Batch(val version: Int, val snapshot: Snapshot, val context: JsonObject, val distribute: JsonObject? = null, val trend: JsonObject? = null)

object Kernel {
    private external fun calculate(bytes: ByteArray): ByteArray?
    private val loaded by lazy { System.loadLibrary("monori_android") }
    fun validSplit(total: Long, parts: List<Part>): Boolean {
        loaded
        val request = buildJsonObject {
            put("version", 1)
            putJsonObject("split") {
                put("total", total); put("parts", wire.encodeToJsonElement(parts.map { it.amount }))
            }
        }
        val response = checkNotNull(calculate(request.toString().encodeToByteArray()))
        val result = wire.parseToJsonElement(response.decodeToString()).jsonObject
        return result["value"]?.jsonObject?.get("valid")?.jsonPrimitive?.boolean == true
    }
    private fun calculate(data: Snapshot, from: YearMonth, through: YearMonth, scope: Long?, explain: Boolean = false, distribution: JsonObject? = null, trend: Boolean = false): JsonObject {
        loaded
        val context = buildJsonObject {
            put("from", from.toString()); put("through", through.toString())
            if (explain) put("explain", true)
            if (scope != null) put("account", scope.toString())
            put("as_of", "9999-12-31"); put("known_at", "9999-12-31")
        }
        val range = if (trend && from.minusMonths(5).year >= 1) buildJsonObject {
            context.forEach { (name, value) -> put(name, value) }
            put("from", from.minusMonths(5).toString())
        } else null
        val request = Batch(1, if (data.connections.isEmpty()) data else data.copy(connections = emptyList()), context, distribution, range)
        val bytes = checkNotNull(calculate(wire.encodeToString(request).encodeToByteArray()))
        return wire.parseToJsonElement(bytes.decodeToString()).jsonObject
    }
    fun explain(book: Book): Explanation {
        val effects = calculate(book.snapshot, book.period, book.period, book.scope, explain = true)
            .obj("report").obj("effects")
        val trace = effects.getValue("derivation").jsonArray.map { it.jsonObject }
            .filter { it["period"]?.jsonPrimitive?.content == book.period.toString() }
        val opening = trace.single { it.text("rule") == "B1" }
        val carry = trace.filter { it.text("rule") == "B2" }.associate {
            it.text("category").toLong() to it.text("carry").toLong()
        }
        return Explanation(wire.decodeFromJsonElement(opening), carry)
    }

    fun distribute(book: Book, category: Category, months: Int): GoalPlan {
        require(months in 1..120 && !category.archived && (category.goalTarget ?: 0) > 0)
        val start = book.period
        val budgets = book.snapshot.budgets.filter { it.text("categoryId").toLong() == category.id }
        // Same single-goal book as web/src/engine/goals.ts. Keep prior years.
        val data = Snapshot(emptyList(), listOf(Group(category.groupId, "", "goal")), listOf(category),
            emptyList(), 0, budgets, emptyList())
        val result = calculate(data, start, start, null, distribution = buildJsonObject {
            put("category", category.id.toString()); put("start", start.toString()); put("months", months)
        })
        val planned = sortedMapOf<YearMonth, Long>()
        for (row in result.getValue("assignments").jsonArray) {
            val assignment = row.jsonObject
            require(assignment.text("category").toLong() == category.id)
            val period = YearMonth.parse(assignment.text("period"))
            if (period >= start) planned[period] = assignment.text("amount").toLong()
        }
        val last = planned.lastKey()
        for (cell in budgets) {
            val period = wire.decodeFromJsonElement<Allocation>(cell).period
            if (period > last) planned[period] = 0L
        }
        return GoalPlan(category, planned.map { (p, value) -> Allocation(category.id, p.year, p.monthValue, value) })
    }
    fun annual(book: Book): Annual {
        val report = calculate(book.snapshot, book.period.withMonth(1), book.period.withMonth(12), book.scope).obj("report").obj("effects")
        return Annual(wire.decodeFromJsonElement(report.obj("analytics").obj("monthly")),
            wire.decodeFromJsonElement(report.obj("budget").obj("months")), book.currency)
    }
    fun project(data: Snapshot, period: YearMonth, scope: Long? = null): Book {
        val result = calculate(data, period, period, scope, trend = true)
        val balances = result.obj("balances").obj("value").entries.associate { (id, row) ->
            id.toLong() to row.jsonObject.text("accepted").toLong()
        }
        require(data.accounts.all { it.id in balances })
        val report = result.obj("report")
        require(report.text("version") == "1" && report.text("rules") == "snapshot-4")
        val issue = report["error"]?.jsonObject?.text("code")
        val effects = report["effects"]?.jsonObject
        val month = effects?.obj("budget")?.obj("months")?.getValue(period.toString())
        val totals = effects?.obj("analytics")?.obj("totals")
        require(issue != null || month != null)
        val breakdown = effects?.obj("analytics")?.obj("categories")?.mapValues { it.value.jsonObject.text("total").toLong() }.orEmpty()
        val history = if (issue == null) result["trend"]?.takeUnless { it is JsonNull }?.jsonObject
            ?.get("value")?.jsonObject?.obj("monthly")?.let { rows ->
                val monthly = wire.decodeFromJsonElement<Map<String, Totals>>(rows)
                (5L downTo 0L).map { offset ->
                    val key = period.minusMonths(offset)
                    TrendPoint(key, monthly[key.toString()])
                }
            }.orEmpty() else emptyList()
        return Book(data, period, balances, scope, breakdown, month?.let { wire.decodeFromJsonElement<Month>(it) },
            totals?.text("income")?.toLong(), totals?.text("expense")?.toLong(), issue, totals?.text("net")?.toLong(), history)
    }
}
fun JsonObject.obj(key: String) = getValue(key).jsonObject
fun JsonObject.text(key: String) = getValue(key).jsonPrimitive.contentOrNull ?: error("Missing field")

private val decimal = Regex("[+-]?(?:[0-9]+|[0-9]{1,3}(?:[ \\u00a0\\u202f][0-9]{3})+)(?:[.,][0-9]{1,2})?")
fun minor(input: String): Long? {
    val s = input.trim()
    if (s.length > 32 || !decimal.matches(s)) return null
    return try {
        BigDecimal(s.filterNot { it.isWhitespace() }.replace(',', '.')).movePointRight(2).longValueExact()
    } catch (_: ArithmeticException) { null }
}
fun major(value: Long) = BigDecimal.valueOf(value, 2).toPlainString()
