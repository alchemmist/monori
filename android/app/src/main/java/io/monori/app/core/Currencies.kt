package io.monori.app

import kotlinx.serialization.Serializable

@Serializable data class CurrencyEntry(
    val code: String, val name: String, val symbol: String, val minorUnits: Int, val accountPicker: Boolean
)

class CurrencyCatalog(entries: List<CurrencyEntry>) {
    // Preserve the server's display order. Never offer an unsupported scale to the two-place editor.
    val options = entries.filter { it.accountPicker && it.minorUnits == 2 }
    val byCode = options.associateBy { it.code }
    init {
        require(entries.map { it.code }.distinct().size == entries.size)
        require(options.isNotEmpty() && options.all { it.code.matches(Regex("[A-Z]{3}")) })
    }
    fun initial(existing: String) = when {
        existing in byCode -> existing
        "RUB" in byCode -> "RUB"
        else -> options.first().code
    }
}

fun Book.introducesMixedCurrency(code: String): Boolean = accounts.isNotEmpty() &&
    accounts.values.all { it.currency == currency } && currency != code

// Verify the fields the client actually submitted rather than treating an ID or
// an OK response as a complete account. PATCH omission preserves stored fields.
fun Write.verifyAccount(id: Long, refreshed: Book) {
    if (method == "DELETE") {
        check(id !in refreshed.accounts)
        return
    }
    val account = refreshed.accounts.getValue(id)
    val expected = checkNotNull(data)
    fun checkField(key: String, actual: String) {
        if (key in expected) check(expected.text(key) == actual)
    }
    checkField("currency", account.currency)
    checkField("name", account.name)
    checkField("type", account.type)
    checkField("openingBalance", account.openingBalance.toString())
    checkField("openingDate", account.openingDate.orEmpty())
    checkField("offBudget", account.offBudget.toString())
    checkField("archived", account.archived.toString())
}
