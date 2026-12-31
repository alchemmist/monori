package io.monori.app

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.*

@Serializable data class BalanceReceipt(
    val id: Long, val createdAt: String, val actualBalance: Long,
    val computedBalance: Long, val delta: Long, val adjustmentTxId: Long?
)

class Reconciliation(val account: Account, val history: List<BalanceReceipt>) : Review {
    fun command(input: String): Write? {
        if (account.archived) return null
        val amount = minor(input)?.takeIf { it in -9007199254740991L..9007199254740991L } ?: return null
        return Write("accounts/${account.id}/reconcile", buildJsonObject { put("actualBalance", amount) })
    }

    // The POST returns only the delta. Do not treat an older receipt for the same
    // balance as proof, or guess which write won if another client also reconciled.
    fun verify(command: Write, delta: Long, refreshed: Book, latest: List<BalanceReceipt>): VerifiedBalance {
        val actual = checkNotNull(command.data).text("actualBalance").toLong()
        check(command.path == "accounts/${account.id}/reconcile")
        val previous = history.firstOrNull()?.id
        val receipt = latest.first()
        if (previous != null) check(latest.getOrNull(1)?.id == previous)
        else check(latest.size == 1)
        check(receipt.actualBalance == actual && receipt.delta == delta)
        if (delta == 0L) check(receipt.adjustmentTxId == null)
        else {
            val row = refreshed.transactions.getValue(checkNotNull(receipt.adjustmentTxId))
            check(row.source == "adjustment" && row.accountId == account.id && row.amount == delta)
        }
        return VerifiedBalance(refreshed.accounts.getValue(account.id), receipt)
    }
}
class VerifiedBalance(val account: Account, val receipt: BalanceReceipt) : Review
