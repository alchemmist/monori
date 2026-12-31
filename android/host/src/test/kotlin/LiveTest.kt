package io.monori.app

import kotlinx.serialization.json.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.junit.Assert.*
import org.junit.Test
import org.junit.Assume.assumeTrue
import java.time.YearMonth
import java.util.UUID

class LiveTest {
    @Test fun accountLifecycleAndCurrencyConstraints() {
        val port = System.getenv("MONORI_DISPOSABLE_PORT")?.toInt()
        assumeTrue(port != null)
        val client = Api("http://127.0.0.1:$port/api".toHttpUrl())
        client.signIn("${UUID.randomUUID()}@example.org", UUID.randomUUID().toString(), true)
        val period = YearMonth.of(2026, 1)
        val create = Write("accounts", buildJsonObject {
            put("name", "Savings"); put("type", "savings"); put("currency", "RUB")
            put("openingBalance", 2500); put("openingDate", "2026-01-01"); put("offBudget", false)
        })
        val id = client.write(create).text("id").toLong()
        val initial = client.read(period).book
        create.verifyAccount(id, initial)
        assertEquals("2500", initial.month!!.available)
        fun change(fields: JsonObject): Book {
            val patch = Write("accounts/$id", fields, "PATCH")
            client.write(patch)
            return client.read(period).book.also { patch.verifyAccount(id, it) }
        }
        val changed = change(buildJsonObject { put("openingBalance", 3200) })
        assertEquals(3200L, changed.balances[id])
        assertEquals("3200", changed.month!!.available)
        assertEquals("0", change(buildJsonObject { put("openingDate", "2026-02-01") }).month!!.available)
        assertEquals("3200", client.read(period.plusMonths(1)).book.month!!.available)
        assertEquals(409, assertThrows(Failure::class.java) { change(buildJsonObject { put("currency", "USD") }) }.status)
        change(buildJsonObject { put("archived", true) })
        change(buildJsonObject { put("archived", false) })
        val remove = Write("accounts/$id", method = "DELETE")
        client.write(remove)
        remove.verifyAccount(id, client.read(period).book)
    }
    @Test fun independentReadAndInvalidation() {
        val port = System.getenv("MONORI_DISPOSABLE_PORT")?.toInt()
        assumeTrue(port != null)
        val url = "http://127.0.0.1:$port/api".toHttpUrl()
        val first = Api(url)
        val other = Api(url)
        val email = "${UUID.randomUUID()}@example.org"
        val pass = UUID.randomUUID().toString()
        assertFalse(first.policy().ssoOnly)
        assertEquals(first.signIn(email, pass, true), other.signIn(email, pass, false))
        val catalog = first.currencies()
        assertEquals("RUB", catalog.options.first().code)
        assertTrue("USD" in catalog.byCode)
        assertFalse("CHF" in catalog.byCode)
        val period = YearMonth.of(2026, 1)
        val before = other.read(period)
        val account = before.book.accounts.keys.single()
        val group = first.write(Write("groups", buildJsonObject { put("name", "Daily"); put("kind", "expense") })).text("id").toLong()
        val category = first.write(Write("categories", buildJsonObject { put("name", "Tea"); put("groupId", group) })).text("id").toLong()
        val id = first.write(Write("transactions", buildJsonObject {
            put("amount", -325); put("categoryId", category); put("accountId", account); put("date", "2026-01-03"); put("description", "Чай")
        })).text("id").toLong()
        assertTrue(other.poll(checkNotNull(before.cursor)).refresh)
        val after = other.read(period)
        assertEquals(id, after.book.snapshot.transactions.single().id)
        assertEquals(-325L, after.book.balances[account])
        assertNotNull(after.book.month)
        other.write(Write("transactions/$id", buildJsonObject { put("amount", -400) }, "PATCH"))
        assertEquals(-400L, first.read(period).book.balances[account])
        first.write(Write("budgets", buildJsonObject {
            put("categoryId", category); put("year", 2026); put("month", 1); put("amount", 900)
        }, "PUT"))
        val migration = Api(url)
        migration.signIn("${UUID.randomUUID()}@example.org", UUID.randomUUID().toString(), true)
        val target = migration.read(period).book
        val file = WorkbookFile.read(first.workbook().inputStream())
        val preview = migration.previewWorkbook(file)
        assertEquals(1, preview.summary.transactions)
        assertTrue(preview.summary.errors.isEmpty())
        assertEquals(target.snapshot, migration.read(period).book.snapshot)
        val mapping = preview.summary.accountSlots.associate { it.key to target.accounts.keys.single() }
        val imported = migration.write(preview.commit(mapping, target.accounts, false))
        val receipt = wire.decodeFromJsonElement<WorkbookResult>(imported)
        assertEquals(1, receipt.inserted)
        assertTrue(receipt.budgetsWritten > 0)
        val restored = migration.read(period).book
        assertEquals(-400L, restored.snapshot.transactions.single().amount)
        assertEquals("Чай", restored.snapshot.transactions.single().description)
        val repeated = migration.previewWorkbook(file)
        assertTrue(repeated.summary.budgetConflicts > 0)
        val duplicate = migration.write(repeated.commit(mapping, restored.accounts, false))
        assertEquals("0", duplicate.text("inserted"))
        assertTrue(duplicate.text("budgetsSkipped").toInt() > 0)
        val bank = target.accounts.values.single()
        val reconcile = Reconciliation(bank, migration.receipts(bank.id))
        assertTrue(reconcile.history.isEmpty())
        val adjust = checkNotNull(reconcile.command("-1,25"))
        val delta = migration.write(adjust).text("delta").toLong()
        assertEquals(275L, delta)
        val adjusted = migration.read(period).book
        val receipts = migration.receipts(bank.id)
        val verified = reconcile.verify(adjust, delta, adjusted, receipts)
        assertEquals(-400L, verified.receipt.computedBalance)
        assertEquals(-125L, adjusted.balances[bank.id])
        val unchanged = Reconciliation(bank, receipts)
        assertEquals("0", migration.write(adjust).text("delta"))
        val afterMatch = migration.read(period).book
        assertEquals(adjusted.transactions.keys, afterMatch.transactions.keys)
        val matched = unchanged.verify(adjust, 0, afterMatch, migration.receipts(bank.id))
        assertNull(matched.receipt.adjustmentTxId)
        assertEquals(2, migration.receipts(bank.id).size)
        val hiddenId = checkNotNull(verified.receipt.adjustmentTxId)
        migration.write(Write("transactions/$hiddenId", buildJsonObject { put("hidden", true) }, "PATCH"))
        val hiddenBook = migration.read(period).book
        assertFalse(hiddenId in hiddenBook.transactions)
        val hiddenReview = Reconciliation(bank, migration.receipts(bank.id))
        val hiddenDelta = migration.write(adjust).text("delta").toLong()
        assertEquals(0L, hiddenDelta)
        hiddenReview.verify(adjust, hiddenDelta, migration.read(period).book, migration.receipts(bank.id))
        val second = first.write(Write("accounts", buildJsonObject {
            put("name", "Savings"); put("type", "savings"); put("currency", "RUB"); put("openingBalance", 1000)
        })).text("id").toLong()
        first.write(Write("transfers", buildJsonObject {
            put("fromAccountId", second); put("toAccountId", account); put("amount", 250); put("date", "2026-01-03")
        }))
        val book = other.read(period).book
        assertEquals(750L, book.balances[second])
        assertEquals(-150L, book.balances[account])
        assertEquals("500", book.month!!.categories.getValue(category.toString()).balance)
        assertEquals(400L, book.expense)
        assertEquals("400", Kernel.annual(book).monthly.getValue("2026-01").expense)
        assertEquals(0L, first.read(period, second).book.expense)
        assertTrue(first.workbook().take(2).toByteArray().decodeToString() == "PK")
        val refundId = first.write(Write("transactions", buildJsonObject {
            put("amount", 100); put("accountId", account); put("date", "2026-02-01"); put("description", "Чай")
        })).text("id").toLong()
        assertTrue(first.purchases(refundId).rows.any { it.id == id })
        first.write(Write("transactions/$refundId/refund", buildJsonObject { put("originalId", id) }, "PUT"))
        assertEquals(300L, other.read(period).book.expense)
        val feb = other.read(period.plusMonths(1)).book
        val explanation = Kernel.explain(feb)
        assertEquals(600L, explanation.carry[category])
        assertEquals("0", explanation.opening.income)
        first.write(Write("transactions/$refundId/refund", method = "DELETE"))
        first.write(Write("transactions/$refundId", buildJsonObject { put("hidden", true) }, "PATCH"))
        assertTrue(other.hidden().rows.any { it.id == refundId })
        first.write(Write("transactions/$refundId", buildJsonObject { put("hidden", false) }, "PATCH"))
        first.write(Write("transactions/$refundId", method = "DELETE"))
        assertTrue(Kernel.validSplit(-400, listOf(Part(null, -150, category, ""), Part(null, -250, category, ""))))
        val category2 = first.write(Write("categories", buildJsonObject { put("name", "Other"); put("groupId", group) })).text("id").toLong()
        first.write(Write("transactions/$id/splits", buildJsonObject {
            putJsonArray("parts") {
                addJsonObject { put("amount", -150); put("categoryId", category) }
                addJsonObject { put("amount", -250); put("categoryId", category2) }
            }
        }, "PUT"))
        val split = other.read(period).book
        assertEquals("150", split.month!!.categories.getValue(category.toString()).spent)
        first.write(Write("transactions/$id/splits", buildJsonObject { putJsonArray("parts") {} }, "PUT"))
        first.write(Write("transactions/$id", method = "DELETE"))
        assertEquals(250L, other.read(period).book.balances[account])
        val originalId = first.write(Write("transactions", buildJsonObject {
            put("amount", -175); put("accountId", account); put("date", "2026-01-05"); put("categoryId", category)
        })).text("id").toLong()
        val direct = first.createLink(setOf(originalId))
        assertEquals(setOf(originalId), other.resolveLink(direct.url).ids)
        assertEquals(404, assertThrows(Failure::class.java) { migration.resolveLink(direct.url) }.status)
        val beforeConversion = other.read(period).book
        val options = TransferOptions(beforeConversion, beforeConversion.transactions.getValue(originalId))
        assertThrows(IllegalArgumentException::class.java) { options.convert(account) }
        val convert = options.convert(second)
        val pairId = first.write(convert).text("transfer_id")
        val converted = other.read(period).book
        convert.verifyTransfer(converted, pairId)
        assertEquals(0L, converted.expense)
        val opposite = converted.snapshot.transactions.single { it.transferId == pairId && it.id != originalId }
        first.write(Write("transfers/$pairId", method = "DELETE"))
        val separated = other.read(period).book
        val link = TransferOptions(separated, separated.transactions.getValue(opposite.id)).link(separated.transactions.getValue(originalId))
        val linkedId = first.write(link).text("transfer_id")
        val linked = other.read(period).book
        link.verifyTransfer(linked, linkedId)
        assertEquals(separated.transactions.keys, linked.transactions.keys)
        val retainedId = linked.transactions.keys.first { it != originalId && it != opposite.id }
        val membership = first.createLink(setOf(originalId, opposite.id, retainedId))
        assertEquals(membership.url, other.createLink(setOf(retainedId, opposite.id, originalId)).url)
        assertEquals(404, assertThrows(Failure::class.java) { migration.resolveLink(membership.url) }.status)
        first.write(Write("transfers/$linkedId/with-legs", method = "DELETE"))
        assertEquals(404, assertThrows(Failure::class.java) { other.resolveLink(direct.url) }.status)
        assertEquals(LinkedRows(setOf(retainedId), 3), other.resolveLink(membership.url))
        assertFalse(originalId in other.read(period).book.transactions)
        fun payment(accountId: Long, amount: Long, day: Int) = first.write(Write("transactions", buildJsonObject {
            put("accountId", accountId); put("amount", amount); put("date", "2026-03-$day"); put("description", "Transfer")
        })).text("id").toLong()
        val debit = payment(account, -714, 11)
        val credit = payment(account, 714, 11)
        val pairBook = other.read(period).book
        val candidates = other.candidates()
        assertTrue(candidates.matches(pairBook))
        assertTrue(candidates.rows.any { it.out_tx_id == debit && it.in_tx_id == credit })
        val correction = reviewedPair(pairBook, candidates.byId.getValue(debit), candidates.byId.getValue(credit), account, second)
        val originalName = pairBook.accounts.getValue(second).name
        fun rename(name: String) = other.write(Write("accounts/$second", buildJsonObject { put("name", name) }, "PATCH"))
        rename("Renamed savings")
        assertEquals(400, assertThrows(Failure::class.java) { first.write(correction) }.status)
        assertEquals(account, other.read(period).book.transactions.getValue(credit).accountId)
        rename(originalName)
        val corrected = first.write(correction).text("transfer_id")
        correction.verifyTransfer(other.read(period).book, corrected)
        first.write(Write("transfers/$corrected/with-legs", method = "DELETE"))
        val rejected = payment(account, -812, 12)
        val rejectedCredit = payment(second, 812, 16)
        val dismiss = other.candidates().rows.single { it.out_tx_id == rejected }.dismiss()
        first.write(dismiss)
        assertFalse(other.candidates().rows.any { it.out_tx_id == rejected })
        val auto = payment(account, -901, 13)
        payment(second, 901, 13)
        val scan = wire.decodeFromJsonElement<Detection>(first.write(Write("transfers/detect", buildJsonObject {})))
        assertEquals(auto, scan.merged.single().out_tx_id)
        val scanned = other.read(period).book
        scan.verify(scanned)
        assertNull(scanned.transactions.getValue(rejectedCredit).transferId)
        first.write(Write("transfers/${scan.merged.single().id}/with-legs", method = "DELETE"))
        first.write(Write("transactions/$rejected", method = "DELETE"))
        first.write(Write("transactions/$rejectedCredit", method = "DELETE"))
        val csv = "03.01.2026;03.01.2026;;OK;-3,25;RUB;-3,25;RUB;;Tea;1234;Teahouse"
        val statement = first.statement(csv, account)
        assertEquals("Tea", statement.rows.single().bank_category)
        val destinations = other.read(period).book.accounts
        val commit = first.write(StatementDraft(statement).commit(destinations))
        assertEquals("1", commit.text("inserted"))
        assertTrue(first.statement(csv, account).rows.single().duplicate)
        val repeatedRows = first.statement("$csv\n$csv", account)
        assertEquals(listOf(true, false), repeatedRows.rows.map { it.duplicate })
        val rerouted = StatementDraft(repeatedRows).edit(0) { it.copy(accountId = second) }
        assertThrows(IllegalArgumentException::class.java) { rerouted.commit(destinations) }
        val reviewed = first.recheck(rerouted.rows())
        assertEquals(listOf(false, true), reviewed.rows.map { it.duplicate })
        val noCommit = other.read(period).book.snapshot
        val originalRules = first.rules()
        val index = originalRules.rules.size
        val conditions = emptyGroup().with("nodes", buildJsonArray {
            add(emptyCondition().with("value", "Teahouse"))
            add(emptyGroup().with("mode", "any").with("nodes", buildJsonArray {
                add(emptyCondition("amount").with("op", "between").with("value", "3,20").with("end", "3.30"))
                add(emptyCondition("direction").with("value", "income"))
            }))
        })
        val ruleDraft = originalRules.editable(index).with("name", "Tea").with("category", JsonPrimitive(category))
            .with("when", conditions)
        val proposed = originalRules.propose(index, ruleDraft)
        assertTrue(first.predictions(proposed).rows.any { it.pending && it.tx.account_id == account })
        assertEquals(originalRules, other.rules())
        first.write(originalRules.change(proposed.rules))
        val savedRules = other.rules()
        val fresh = first.recheck(reviewed)
        assertEquals(category, fresh.rows.first().categoryId)
        val manual = StatementDraft(fresh).edit(0) { it.copy(categoryManual = true, categoryId = null, comment = "") }
        val checked = first.recheck(manual.rows())
        assertNull(checked.rows.first().categoryId)
        assertEquals(category, checked.rows.first().predictedCategoryId)
        assertEquals(noCommit.transactions, other.read(period).book.snapshot.transactions)
        val oldPreview = first.predictions(savedRules)
        val editedRules = savedRules.propose(index, savedRules.editable(index).with("comment", "Checked"))
        assertEquals(savedRules.rules[index].obj("when"), editedRules.rules[index].obj("when"))
        other.write(savedRules.change(editedRules.rules))
        val pendingId = oldPreview.rows.single { it.pending }.id
        assertEquals(409, assertThrows(Failure::class.java) { first.write(oldPreview.applySelected(setOf(pendingId))) }.status)
        assertNull(first.read(period).book.transactions.getValue(pendingId).categoryId)
        val predictions = first.predictions(first.rules())
        assertEquals("1", first.write(predictions.applySelected(setOf(pendingId))).text("updated"))
        assertEquals("Checked", other.read(period).book.transactions.getValue(pendingId).comment)
        val schedule = first.write(Write("recurring", buildJsonObject {
            put("accountId", account); put("amount", -125); put("frequency", "monthly"); put("startDate", "2099-01-01")
        })).text("id").toLong()
        assertEquals(schedule, other.recurring().rows.single().id)
        val draft = ScheduleDraft(other.recurring().rows.single(), java.time.LocalDate.of(2026,1,1))
        assertNull(draft.copy(interval = "367").command())
        val edited = draft.copy(start = "2020-01-31", end = "2020-02-29", payee = "Monthly", automatic = false)
        first.write(checkNotNull(edited.command()))
        val process = Write("recurring/process", buildJsonObject {})
        val reminders = wire.decodeFromJsonElement<Schedules>(first.write(process))
        assertEquals(listOf("2020-01-31", "2020-02-29"), reminders.dueReminders.map { it.dueDate })
        assertTrue(reminders.createdTransactionIds.isEmpty())
        other.write(reminders.dueReminders.first().dismiss())
        first.write(checkNotNull(edited.copy(automatic = true, end = "2020-03-31", payee = "Updated").command()))
        val result = wire.decodeFromJsonElement<Schedules>(other.write(process))
        assertEquals("Monthly", result.dueReminders.single().snapshot.payee)
        val posted = result.createdTransactionIds.single()
        assertTrue(wire.decodeFromJsonElement<Schedules>(first.write(process)).createdTransactionIds.isEmpty())
        first.write(Write("recurring/$schedule", method = "DELETE"))
        assertEquals("Updated", other.read(period).book.transactions.getValue(posted).description)
        val goals = first.write(Write("groups", buildJsonObject { put("name", "Future"); put("kind", "goal") })).text("id").toLong()
        val goal = first.write(Write("categories", buildJsonObject {
            put("groupId", goals); put("name", "Holiday"); put("goalTarget", 10000)
        })).text("id").toLong()
        for (allocation in listOf(Allocation(goal, 2025, 12, 1000), Allocation(goal, 2026, 8, 900))) {
            first.write(Write("budgets", wire.encodeToJsonElement(allocation).jsonObject, "PUT"))
        }
        val current = other.read(period).book
        val plan = Kernel.distribute(current, current.categories.getValue(goal), 3)
        assertEquals(listOf(3000L, 3000L, 3000L, 0L), plan.cells.map { it.amount })
        assertEquals(8, plan.cells.last().month)
        first.write(plan.apply())
        val march = other.read(period.plusMonths(2)).book
        assertEquals(100, march.month!!.categories.getValue(goal.toString()).goal!!.percent)
        assertFalse(march.snapshot.budgets.any { it.text("categoryId") == goal.toString() && it.text("month") == "8" })
    }
}
