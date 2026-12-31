package io.monori.app

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

sealed interface Review
@Serializable data class RuleSet(val version: Int, val revision: Long, val rules: List<JsonObject>) : Review {
    init { require(version == 1) }
    fun change(list: List<JsonObject>) = Write("rules", wire.encodeToJsonElement(copy(rules = list)).jsonObject, "PUT")
}
@Serializable data class Predictions(val token: String, val rows: List<Prediction>) : Review {
    fun applySelected(ids: Set<Long>): Write {
        require(ids.isNotEmpty() && rows.filter { it.pending }.map { it.id }.toSet().containsAll(ids))
        return Write("rules/apply", buildJsonObject {
            put("token", token); put("ids", wire.encodeToJsonElement(ids.toList()))
        })
    }
}
data class DraftPreview(val origin: RuleSet, val proposed: RuleSet, val index: Int, val predictions: Predictions) : Review
@Serializable data class Prediction(val id: Long, val pending: Boolean, val category: Long?, val comment: String, val tx: Example)
@Serializable data class Example(val amount: Long, val description: String, val currency: String, val date: String,
    val account_id: Long?, val category_id: Long?)
@Serializable data class ImportRow(val date: String, val amount: Long, val currency: String, val description: String,
    val bank_category: String, val card: String, val mcc: String, val duplicate: Boolean, val accountId: Long?,
    val categoryId: Long?, val predictedCategoryId: Long?, val comment: String, val categoryManual: Boolean = false)

data class Outcome(val exported: Boolean = false, val status: String? = null, val inserted: Int? = null, val skipped: Int? = null, val updated: Int? = null, val merged: Int? = null, val suggested: Int? = null)

@Serializable data class Purchases(val rows: List<Tx>) : Review
@Serializable data class Part(val uid: String?, val amount: Long, val categoryId: Long, val comment: String)

@Serializable data class Hidden(val total: Int, val rows: List<Tx>) : Review
@Serializable data class Connection(val id: Long, val bank: String, val kind: String, val status: String, val lastSync: String?)
@Serializable data class Connector(val bank: String, val kind: String, val label: String, val manualPeriods: Map<String, String>?)
data class Capabilities(val offered: List<Connector>) : Review
@Serializable data class Window(val start: String, val end: String)
@Serializable data class Scope(val accountId: Long, val requested: Window?)
data class BankPreview(val account: Account, val range: Window, val command: Write) : Review

@Serializable data class Totals(val income: String, val expense: String, val net: String)
data class TrendPoint(val period: java.time.YearMonth, val totals: Totals?)
data class Annual(val monthly: Map<String, Totals>, val budgets: Map<String, Month>, val currency: String) : Review
