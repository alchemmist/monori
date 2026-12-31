package io.monori.app

import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.*

@Composable fun Rules(data: RuleSet, book: Book, submit: (Write) -> Unit, session: Session, preview: DraftPreview? = null) {
    var editing by remember(data, preview) { mutableStateOf(preview?.index) }
    val index = editing
    if (index != null) {
        val source = preview?.takeIf { it.index == index }?.proposed ?: data
        var draft by remember(index, preview) { mutableStateOf(source.editable(index)) }
        val proposed = remember(draft) { runCatching { data.propose(index, draft) }.getOrNull() }
        LazyColumn(verticalArrangement = Arrangement.spacedBy(8.dp)) {
            item {
                Field(R.string.name, draft.text("name")) { draft = draft.with("name", it) }
                Picker(R.string.category, draft.text("category").toLong(), book.categories.keys.toList(),
                    { book.categories[it]?.name ?: "—" }) { draft = draft.with("category", JsonPrimitive(it)) }
                Field(R.string.comment, draft.text("comment")) { draft = draft.with("comment", it) }
                GroupFields(draft.obj("when"), book, 1) { draft = draft.with("when", it) }
                Button({ proposed?.let { session.previewDraft(data, it, index) } }, enabled = proposed != null) { Text(tr(R.string.preview)) }
                Button({ proposed?.let { submit(data.change(it.rules)) } }, enabled = proposed != null) { Text(tr(R.string.save)) }
                TextButton({ if (preview == null) editing = null else session.rules() }) { Text(tr(R.string.cancel)) }
            }
            if (preview != null && proposed == preview.proposed) {
                item { Text(tr(R.string.rule_draft)) }
                if (preview.predictions.rows.isEmpty()) item { Text(tr(R.string.empty)) }
                items(preview.predictions.rows) { PredictionLabel(it, book) }
            }
        }
        return
    }
    LazyColumn {
        item {
            Button({ session.predict(data) }) { Text(tr(R.string.rule_saved)) }
            TextButton({ editing = data.rules.size }) { Text(tr(R.string.new_rule)) }
        }
        itemsIndexed(data.rules) { i, rule ->
            val enabled = rule.getValue("enabled").jsonPrimitive.boolean
            Text("${i+1}. ${rule.text("name")} → ${book.categories[rule.text("category").toLong()]?.name.orEmpty()}")
            TextButton({ editing = i }) { Text(tr(R.string.edit)) }
            TextButton({
                val rules = data.rules.toMutableList()
                rules[i] = rule.with("enabled", JsonPrimitive(!enabled))
                submit(data.change(rules))
            }) { Text(tr(if (enabled) R.string.pause else R.string.resume)) }
            if (i > 0) TextButton({
                val rules = data.rules.toMutableList()
                rules.add(i - 1, rules.removeAt(i))
                submit(data.change(rules))
            }) { Text(tr(R.string.priority)) }
            TextButton({ submit(data.change(data.rules.filterIndexed { index, _ -> i != index })) }) { Text(tr(R.string.delete)) }
            HorizontalDivider()
        }
    }
}

@Composable private fun GroupFields(group: JsonObject, book: Book, depth: Int, update: (JsonObject) -> Unit) {
    val nodes = group.getValue("nodes").jsonArray
    val modes = mapOf("all" to tr(R.string.rule_all), "any" to tr(R.string.rule_any))
    fun replace(next: List<JsonElement>) = update(group.with("nodes", JsonArray(next)))
    Column(Modifier.padding(start = 6.dp)) {
        Picker(R.string.rule_mode, group.text("mode"), modes.keys.toList(), modes::getValue) { update(group.with("mode", it)) }
        nodes.forEachIndexed { index, node ->
            val change: (JsonObject) -> Unit = { replacement -> replace(nodes.toMutableList().apply { set(index, replacement) }) }
            if ("nodes" in node.jsonObject) GroupFields(node.jsonObject, book, depth + 1, change)
            else ConditionFields(node.jsonObject, book, change)
            if (nodes.size > 1) TextButton({ replace(nodes.filterIndexed { i, _ -> i != index }) }) { Text(tr(R.string.delete)) }
            HorizontalDivider()
        }
        if (nodes.size < 32) {
            TextButton({ replace(nodes + emptyCondition()) }) { Text("+ " + tr(R.string.rule_condition)) }
            if (depth < 5) TextButton({ replace(nodes + emptyGroup()) }) { Text("+ " + tr(R.string.rule_group)) }
        }
    }
}

@Composable private fun ConditionFields(node: JsonObject, book: Book, update: (JsonObject) -> Unit) {
    val field = node.text("field")
    val op = node.text("op")
    val fields = mapOf("description" to tr(R.string.description), "bank_category" to tr(R.string.rule_bank),
        "mcc" to "MCC", "comment" to tr(R.string.comment), "source" to tr(R.string.rule_source),
        "date" to tr(R.string.date), "amount" to tr(R.string.amount), "account" to tr(R.string.account),
        "direction" to tr(R.string.rule_direction))
    val ops = mapOf("contains" to tr(R.string.rule_contains), "starts" to tr(R.string.rule_starts),
        "excludes" to tr(R.string.rule_excludes), "equals" to tr(R.string.rule_equals), "between" to tr(R.string.rule_range),
        "above" to tr(R.string.rule_above), "below" to tr(R.string.rule_below), "at least" to tr(R.string.rule_min),
        "at most" to tr(R.string.rule_max), "year" to tr(R.string.rule_year), "month" to tr(R.string.rule_month),
        "before" to tr(R.string.rule_before), "after" to tr(R.string.rule_after))
    Picker(R.string.rule_field, field, fields.keys.toList(), { fields[it] ?: it }) { if (it != field) update(emptyCondition(it)) }
    Picker(R.string.rule_op, op, operators(field), { ops[it] ?: it }) { if (it != op) update(node.with("op", it).with("end", "")) }
    val value = node.text("value")
    when (field) {
        "account" -> Picker(R.string.account, value, book.accounts.keys.map { it.toString() },
            { book.accounts[it.toLongOrNull()]?.name ?: "—" }) { update(node.with("value", it)) }
        "direction" -> {
            val directions = mapOf("income" to tr(R.string.income), "expense" to tr(R.string.expense))
            Picker(R.string.rule_direction, value, directions.keys.toList(), { directions[it] ?: "—" }) { update(node.with("value", it)) }
        }
        else -> Field(R.string.rule_value, value) { update(node.with("value", it)) }
    }
    if (op == "between") Field(R.string.rule_to, node["end"]?.jsonPrimitive?.content.orEmpty()) { update(node.with("end", it)) }
}

@Composable private fun PredictionLabel(row: Prediction, book: Book) {
    Text("${dayLabel(row.tx.date)} · ${row.tx.description} · ${moneyLabel(row.tx.amount)} ${row.tx.currency}")
    Text("→ ${book.categories[row.category]?.name.orEmpty()} ${row.comment}")
    HorizontalDivider()
}

@Composable fun PredictionsList(data: Predictions, book: Book, submit: (Write) -> Unit) {
    val rows = remember(data) { data.rows.filter { it.pending } }
    val selected = remember(data) { mutableStateMapOf<Long, Boolean>() }
    LazyColumn {
        if (rows.isEmpty()) item { Text(tr(R.string.empty)) }
        items(rows, key = { it.id }) { row ->
            Row {
                Checkbox(selected.containsKey(row.id), { if (it) selected[row.id] = true else selected.remove(row.id) })
                Column { PredictionLabel(row, book) }
            }
        }
        if (rows.isNotEmpty()) item {
            Button({ submit(data.applySelected(selected.keys.toSet())) }, enabled = selected.isNotEmpty()) {
                Text(tr(R.string.rule_apply) + " · ${selected.size}")
            }
            TextButton({ submit(data.applySelected(rows.map { it.id }.toSet())) }, enabled = selected.isEmpty()) {
                Text(tr(R.string.apply_all) + " · ${rows.size}")
            }
        }
    }
}
