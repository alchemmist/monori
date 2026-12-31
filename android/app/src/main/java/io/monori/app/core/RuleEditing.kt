package io.monori.app

import kotlinx.serialization.json.*
import java.util.UUID

// Shape and input conversion only. The server validates and matches conditions.
fun operators(field: String) = when (field) {
    "account", "direction" -> listOf("equals")
    "amount" -> listOf("equals", "above", "below", "at least", "at most", "between")
    "date" -> listOf("equals", "before", "after", "year", "month", "between")
    else -> listOf("contains", "starts", "equals", "excludes")
}
fun JsonObject.with(key: String, value: JsonElement) = JsonObject(this + (key to value))
fun JsonObject.with(key: String, value: String) = with(key, JsonPrimitive(value))
fun emptyCondition(field: String = "description") = buildJsonObject {
    put("field", field); put("op", operators(field).first()); put("value", "")
}
fun emptyGroup() = buildJsonObject { put("mode", "all"); putJsonArray("nodes") { add(emptyCondition()) } }
fun blankRule() = buildJsonObject {
    put("id", UUID.randomUUID().toString()); put("enabled", true); put("name", "")
    put("category", 0); put("comment", ""); put("when", emptyGroup())
}
private fun JsonObject.convertAmounts(toWire: Boolean): JsonObject {
    if ("nodes" in this) return with("nodes", JsonArray(getValue("nodes").jsonArray.map { it.jsonObject.convertAmounts(toWire) }))
    if (text("field") != "amount") return this
    var converted = this
    for (field in if (text("op") == "between") listOf("value", "end") else listOf("value")) {
        val input = text(field)
        val value = if (toWire) requireNotNull(minor(input)?.takeIf { it in 0..9007199254740991L }).toString()
            else major(input.toLong())
        converted = converted.with(field, value)
    }
    return converted
}
fun RuleSet.editable(index: Int): JsonObject {
    val rule = rules.getOrNull(index) ?: return blankRule()
    return rule.with("when", rule.obj("when").convertAmounts(false))
}
fun RuleSet.propose(index: Int, edited: JsonObject): RuleSet {
    require(index in 0..rules.size && edited.text("name").trim().length in 1..100)
    require(edited.text("category").toLong() > 0)
    val candidate = edited.with("when", edited.obj("when").convertAmounts(true))
    val next = rules.toMutableList()
    if (index == rules.size) next.add(candidate) else {
        require(candidate.text("id") == rules[index].text("id"))
        next[index] = candidate
    }
    return copy(rules = next)
}
