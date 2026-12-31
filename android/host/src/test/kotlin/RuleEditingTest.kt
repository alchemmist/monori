package io.monori.app

import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class RuleEditingTest {
    private val saved = RuleSet(1, 23, emptyList())
    private val draft = saved.editable(0).with("name", "Daily").with("category", JsonPrimitive(9))
    private fun amount(value: String) = draft.with("when", emptyGroup().with("nodes", buildJsonArray {
        add(emptyCondition("amount").with("value", value))
    }))

    @Test fun exactAmountAndRevisionRoundTrip() {
        val set = saved.propose(0, amount("90 071 992 547 409,91"))
        val node = set.rules.single().obj("when").getValue("nodes").jsonArray.single().jsonObject
        assertEquals("9007199254740991", node.text("value"))
        assertEquals(set, set.propose(0, set.editable(0)))
        assertEquals(23L, set.revision)
        for (invalid in listOf("-2", "1,234", "90071992547409.92")) {
            assertThrows(IllegalArgumentException::class.java) { saved.propose(0, amount(invalid)) }
        }
    }

    @Test fun applyNeverBroadensSelection() {
        val example = Example(-123, "Tea", "RUB", "2026-03-01", 1, null)
        val row = Prediction(12, true, 9, "", example)
        val predictions = Predictions("synthetic", listOf(row, row.copy(id = 13), row.copy(id = 14, pending = false)))
        val body = predictions.applySelected(setOf(13L)).data!!
        assertEquals("[13]", body.getValue("ids").toString())
        for (invalid in listOf(emptySet(), setOf(14L), setOf(12L, 15L))) {
            assertThrows(IllegalArgumentException::class.java) { predictions.applySelected(invalid) }
        }
    }
}
