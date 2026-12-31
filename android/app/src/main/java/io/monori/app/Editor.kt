package io.monori.app

import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.unit.dp
import kotlinx.serialization.json.*
import java.time.LocalDate
import kotlin.math.abs

internal class Form(val e: Editor, val original: Revision) {
    val book = original.book
    val tx = if (e.kind == Kind.TRANSACTION && e.id != null) book.transactions.getValue(e.id) else null
    val account = if (e.kind == Kind.ACCOUNT) book.accounts[e.id] else null
    val category = if (e.kind == Kind.CATEGORY) book.categories[e.id] else null
    val group = if (e.kind == Kind.GROUP) book.snapshot.groups.find { it.id == e.id } else null
    val path = when (e.kind) {
        Kind.ACCOUNT -> "accounts"
        Kind.TRANSACTION -> "transactions"
        Kind.CATEGORY -> "categories"
        Kind.GROUP -> "groups"
        Kind.BUDGET -> "budgets"
    } + if (e.id != null && e.kind != Kind.BUDGET) "/${e.id}" else ""
    val order = when (e.kind) {
        Kind.ACCOUNT -> book.accounts.keys.toList()
        Kind.GROUP -> book.snapshot.groups.map { it.id }
        Kind.CATEGORY -> book.categories.keys.toList()
        else -> emptyList()
    }
    val locked = tx != null && (tx.transferId != null || tx.splits.isNotEmpty() || tx.refundOfId != null || tx.source != "manual")
    val archived = account?.archived ?: category?.archived
    val accounts = book.snapshot.accounts.filter { !it.archived || it.id == tx?.accountId }
    var from by mutableStateOf(tx?.accountId ?: e.account?.takeIf { id -> accounts.any { it.id == id } } ?: accounts.firstOrNull()?.id)
    var to by mutableStateOf<Long?>(null)
    var cat by mutableStateOf(if (tx != null) tx.categoryId else e.category)
    var family by mutableStateOf(category?.groupId ?: book.snapshot.groups.firstOrNull()?.id)
    var name by mutableStateOf(account?.name ?: category?.name ?: group?.name ?: tx?.description.orEmpty())
    var comment by mutableStateOf(tx?.comment.orEmpty())
    var currency by mutableStateOf(account?.currency ?: book.currency.ifEmpty { "RUB" })
    var type by mutableStateOf(account?.type ?: group?.kind ?: if (e.kind == Kind.ACCOUNT) "cash" else "expense")
    var color by mutableStateOf(account?.color ?: "#5b6472")
    var icon by mutableStateOf(account?.icon ?: "wallet")
    var target by mutableStateOf(category?.goalTarget?.let(::major).orEmpty())
    var deadline by mutableStateOf(category?.goalTargetDate.orEmpty())
    var tracking by mutableStateOf(account?.offBudget ?: false)
    var mode by mutableIntStateOf(if ((tx?.amount ?: -1) > 0) R.string.income else R.string.expense)
    var date by mutableStateOf(if (e.kind == Kind.ACCOUNT) account?.openingDate.orEmpty() else tx?.date?.take(10) ?: LocalDate.now().toString())
    var amount by mutableStateOf(when (e.kind) {
        Kind.BUDGET -> major(book.month!!.categories.getValue(e.id.toString()).assigned.toLong())
        Kind.ACCOUNT -> major(account?.openingBalance ?: 0L)
        else -> tx?.let { major(abs(it.amount)) }.orEmpty()
    })
    val split = SplitDraft(tx)
    var focusRequested = false
    var catalogInitialized = false
    private fun fields() = listOf(from, to, cat, family, name, comment, type, color, icon, target,
        deadline, tracking, mode, date, amount)
    private val initial = fields()
    private var initialCurrency = currency
    fun initializeCurrency(catalog: CurrencyCatalog) {
        if (catalogInitialized) return
        currency = catalog.initial(currency)
        initialCurrency = currency
        catalogInitialized = true
    }
    fun dirty() = fields() != initial || currency != initialCurrency || split.dirty()
    fun write(): Write {
        val money = minor(amount)?.takeIf { it in -9007199254740991L..9007199254740991L }
        val transfer = mode == R.string.transfer
        val body = buildJsonObject {
            if (e.kind !in listOf(Kind.TRANSACTION, Kind.BUDGET)) {
                require(name.isNotBlank()); put("name", name.trim())
            }
            when (e.kind) {
                Kind.GROUP -> put("kind", type)
                Kind.CATEGORY -> {
                    put("groupId", requireNotNull(family))
                    if (book.snapshot.groups.any { it.id == family && it.kind == "goal" }) {
                        put("goalTarget", if (target.isBlank()) null as Long? else requireNotNull(minor(target)))
                        put("goalTargetDate", if (deadline.isBlank()) null as String? else LocalDate.parse(deadline).toString())
                    }
                }
                Kind.ACCOUNT -> {
                    require(Regex("#[0-9a-fA-F]{6}").matches(color))
                    put("color", color); put("icon", icon)
                    put("openingBalance", requireNotNull(money)); put("type", type); put("offBudget", tracking)
                    if (account == null) put("currency", currency.trim().uppercase())
                    if (date.isNotEmpty()) put("openingDate", LocalDate.parse(date).toString())
                    else require(account?.openingDate == null)
                }
                Kind.BUDGET -> {
                    put("categoryId", e.id); put("month", book.period.monthValue); put("year", book.period.year)
                    put("amount", requireNotNull(money))
                }
                Kind.TRANSACTION -> {
                    require(!locked && money != null && money > 0)
                    val source = requireNotNull(from)
                    if (tx?.date?.take(10) != date) put("date", LocalDate.parse(date).toString())
                    put("comment", comment)
                    put("amount", if (mode == R.string.expense) -money else money)
                    if (transfer) {
                        val target = requireNotNull(to)
                        require(target != source && book.accounts.getValue(target).currency == book.accounts.getValue(source).currency)
                        put("fromAccountId", source); put("toAccountId", target)
                    } else {
                        put("accountId", source); put("description", name); put("categoryId", cat ?: 0L)
                    }
                }
            }
        }
        return when {
            transfer -> Write("transfers", body)
            e.kind == Kind.BUDGET -> Write(path, body, "PUT")
            else -> Write(path, body, if (e.id == null) "POST" else "PATCH")
        }
    }
}

@Composable internal fun EditDialog(form: Form, state: State, session: Session, close: () -> Unit, save: (Write) -> Unit) {
    val original = form.original
    val book = original.book
    val e = form.e
    val newMovement = e.kind == Kind.TRANSACTION && e.id == null
    val creatingAccount = e.kind == Kind.ACCOUNT && e.id == null
    val catalog = state.catalog
    if (creatingAccount) {
        LaunchedEffect(Unit) { session.currencies() }
        LaunchedEffect(catalog) { if (catalog != null) form.initializeCurrency(catalog) }
    }
    val currencyReady = !creatingAccount || catalog?.byCode?.containsKey(form.currency) == true
    var pendingAccount by remember { mutableStateOf<Write?>(null) }
    var confirm by remember { mutableStateOf<Int?>(null) }
    var invalid by remember { mutableStateOf(false) }
    val enabled = !state.busy && !state.stale
    val dismiss = { if (!state.busy) { if (form.dirty()) confirm = R.string.discard else close() } }
    AlertDialog(onDismissRequest = dismiss,
        title = { Text(if (e.kind == Kind.BUDGET) book.categories.getValue(e.id!!).name else tr(if (newMovement) R.string.add else R.string.edit)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                with(form) {
                    if (locked) {
                        Text("${tx!!.date} · ${tx.description}\n${moneyLabel(tx.amount)} ${book.accounts[tx.accountId]?.currency}\n${tx.comment}")
                    } else {
                        if (e.kind in listOf(Kind.TRANSACTION, Kind.ACCOUNT, Kind.BUDGET)) {
                            val focus = remember { FocusRequester() }
                            Field(if (e.kind == Kind.ACCOUNT) R.string.opening else R.string.amount, amount,
                                KeyboardType.Decimal, Modifier.focusRequester(focus)) { amount = it }
                            LaunchedEffect(form) {
                                if (newMovement && !focusRequested) {
                                    focus.requestFocus()
                                    focusRequested = true
                                }
                            }
                        }
                        if (e.kind == Kind.TRANSACTION) MovementFields(this)
                        if (e.kind != Kind.TRANSACTION && e.kind != Kind.BUDGET) Field(R.string.name, name) { name = it }
                        if (e.kind == Kind.ACCOUNT) {
                            Picker(R.string.kind, type, listOf("cash", "card", "savings", "other"), { it }) { type = it }
                            Field(R.string.color, color) { color = it }
                            Field(R.string.icon, icon) { icon = it }
                            if (account == null) {
                                Picker(R.string.currency, currency, catalog?.byCode?.keys?.toList().orEmpty(),
                                    { code -> catalog?.byCode?.get(code)?.let { "${it.code} · ${it.name} (${it.symbol})" } ?: code }) { currency = it }
                                if (state.currencyFailed) {
                                    Text(tr(R.string.currency_failed), color = MaterialTheme.colorScheme.error)
                                    TextButton({ session.currencies() }) { Text(tr(R.string.refresh)) }
                                } else if (catalog == null) LinearProgressIndicator()
                                if (currencyReady && book.introducesMixedCurrency(currency)) Text(tr(R.string.mixed))
                            } else Text(currency)
                            Text(tr(R.string.currency_fixed))
                            Field(R.string.date, date) { date = it }
                            Row { Checkbox(tracking, { tracking = it }); Text(tr(R.string.off)) }
                        }
                        if (e.kind == Kind.GROUP) Picker(R.string.kind, type, listOf("income", "expense", "goal"), { it }) { type = it }
                        if (e.kind == Kind.CATEGORY) {
                            val groups = book.snapshot.groups.associateBy { it.id }
                            Picker(R.string.group, family, groups.keys.toList(), { groups[it]?.name.orEmpty() }) { family = it }
                        }
                        if (e.kind == Kind.CATEGORY && book.snapshot.groups.any { it.id == family && it.kind == "goal" }) {
                            Field(R.string.goal, target, KeyboardType.Decimal) { target = it }
                            Field(R.string.date, deadline) { deadline = it }
                        }
                        if (order.indexOf(e.id) > 0) TextButton({
                            val ids = order.toMutableList()
                            val index = ids.indexOf(e.id)
                            ids.add(index - 1, ids.removeAt(index))
                            save(Write(path.substringBefore('/') + "/reorder", buildJsonObject { put("ids", wire.encodeToJsonElement(ids)) }))
                        }, enabled = enabled) { Text(tr(R.string.priority)) }
                        if (archived != null) TextButton({ save(Write(path, buildJsonObject { put("archived", !archived) }, "PATCH")) }, enabled = enabled) {
                            Text(tr(if (archived) R.string.restore else R.string.archive))
                        }
                        if (e.id != null && e.kind != Kind.BUDGET) TextButton({ confirm = R.string.confirm }, enabled = enabled) { Text(tr(R.string.delete)) }
                    }
                }
                form.tx?.let { RowActions(it, book, enabled, save) }
                form.tx?.takeIf { it.transferId == null && it.source != "adjustment" }?.let {
                    Links(it, original, state, session, form.split, save)
                }
                if (form.split.dirty()) Text(tr(R.string.edit_split_active))
                if (invalid) Text(tr(R.string.invalid_form), color = MaterialTheme.colorScheme.error)
                state.error?.let { Warning(it) }
                if (state.busy) LinearProgressIndicator()
            }
        },
        confirmButton = {
            if (!form.locked) Button({
                val write = runCatching { form.write() }.getOrNull()
                invalid = write == null
                if (write != null) {
                    if (creatingAccount && book.introducesMixedCurrency(form.currency)) pendingAccount = write
                    else save(write)
                }
            }, enabled = enabled && currencyReady && !form.split.dirty()) { Text(tr(R.string.save)) }
        }, dismissButton = { TextButton(dismiss) { Text(tr(R.string.cancel)) } })
    pendingAccount?.let { write ->
        AlertDialog({ pendingAccount = null }, title = { Text("${form.name} · ${form.currency}") },
            text = { Text(tr(R.string.currency_warning)) },
            confirmButton = { Button({ pendingAccount = null; save(write) }, enabled = enabled) { Text(tr(R.string.yes)) } },
            dismissButton = { TextButton({ pendingAccount = null }) { Text(tr(R.string.cancel)) } })
    }
    confirm?.let { question ->
        AlertDialog({ confirm = null }, title = { Text(tr(when {
            question == R.string.discard -> question
            e.kind == Kind.ACCOUNT -> R.string.warning_account
            e.kind == Kind.CATEGORY -> R.string.warning_category
            else -> question
        })) }, confirmButton = {
            TextButton({
                confirm = null
                if (question == R.string.discard) close() else save(Write(form.path, method = "DELETE"))
            }) { Text(tr(R.string.yes)) }
        }, dismissButton = { TextButton({ confirm = null }) { Text(tr(R.string.cancel)) } })
    }
}
@Composable private fun MovementFields(form: Form) = with(form) {
    val modes = listOf(R.string.expense, R.string.income, R.string.transfer).take(if (tx == null) 3 else 2)
    val labels = mapOf(R.string.expense to tr(R.string.expense), R.string.income to tr(R.string.income), R.string.transfer to tr(R.string.transfer))
    @OptIn(ExperimentalLayoutApi::class)
    FlowRow(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        modes.forEach { choice ->
            FilterChip(selected = mode == choice, onClick = { mode = choice }, label = { Text(labels.getValue(choice)) })
        }
    }
    val label: (Long?) -> String = { id -> book.accounts[id]?.let { "${it.name} · ${it.currency}" } ?: "—" }
    Picker(R.string.account, from, accounts.map { it.id }, label) { from = it; to = null }
    if (mode == R.string.transfer) {
        Picker(R.string.destination, to, accounts.filter { it.id != from && it.currency == book.accounts[from]?.currency }.map { it.id }, label) { to = it }
    } else {
        val uncategorized = tr(R.string.uncat)
        Picker(R.string.category, cat, listOf(null) + book.snapshot.categories.filter { !it.archived }.map { it.id },
            { book.categories[it]?.name ?: uncategorized }) { cat = it }
        Field(R.string.description, name) { name = it }
    }
    Field(R.string.date, date) { date = it }
    Field(R.string.comment, comment) { comment = it }
}
