package io.monori.app

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.flow.*
import kotlinx.coroutines.launch

// No SavedStateHandle: financial drafts must not enter the system saved state bundle.
class DraftSlot<T : Any>(scope: CoroutineScope, private val states: StateFlow<State>) {
    private class Held<T>(val session: Long, val receipt: Int, val draft: T) {
        fun belongsTo(state: State) = state.user != null && state.session == session && state.receipt == receipt
    }
    private var held: Held<T>? = null
    private val mutable = MutableStateFlow<T?>(null)
    val value = mutable.asStateFlow()

    init {
        scope.launch(start = CoroutineStart.UNDISPATCHED) {
            states.collect { if (held?.belongsTo(it) == false) clear() }
        }
    }
    fun open(state: State, draft: T) {
        val next = Held(state.session, state.receipt, draft)
        if (!next.belongsTo(states.value)) return
        held = next
        mutable.value = draft
    }
    fun current(state: State): T? = held?.takeIf { it.belongsTo(state) }?.draft
    fun clear() { held = null; mutable.value = null }
}
