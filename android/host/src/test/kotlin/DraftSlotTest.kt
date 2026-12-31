package io.monori.app

import kotlinx.coroutines.*
import kotlinx.coroutines.flow.MutableStateFlow
import org.junit.Assert.*
import org.junit.Test

class DraftSlotTest {
    private val authenticated = State(user = User(1, "test@example.org"), session = 1)
    private fun scenario(check: suspend (MutableStateFlow<State>, DraftSlot<String>) -> Unit) = runBlocking {
        val scope = CoroutineScope(SupervisorJob() + Dispatchers.Unconfined)
        val states = MutableStateFlow(authenticated)
        val editor = DraftSlot<String>(scope, states)
        try { check(states, editor) } finally { scope.cancel() }
    }

    @Test fun refreshAndValidationKeepDraft() = scenario { states, editor ->
        editor.open(authenticated, "typed amount")
        states.value = authenticated.copy(busy = true)
        states.value = authenticated.copy(error = Problem.INVALID)
        assertEquals("typed amount", editor.current(states.value))
        assertEquals("typed amount", editor.value.value)
        editor.clear()
        assertNull(editor.value.value)
    }
    @Test fun receiptClearsDraftAndRejectsLateReopen() = scenario { states, editor ->
        editor.open(authenticated, "draft")
        states.value = authenticated.copy(receipt = 1)
        assertNull(editor.value.value)
        editor.open(authenticated, "late")
        assertNull(editor.current(states.value))
    }
    @Test fun logoutIsolatesSameUserAndDifferentServer() = scenario { states, editor ->
        editor.open(authenticated, "private")
        states.value = State(session = 2)
        assertNull(editor.value.value)
        states.value = authenticated.copy(session = 2, server = "https://other.example.org/api")
        editor.open(authenticated, "late")
        assertNull(editor.value.value)
        editor.open(states.value, "new")
        assertEquals("new", editor.current(states.value))
    }
}
