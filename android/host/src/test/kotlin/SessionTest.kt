package io.monori.app

import kotlinx.coroutines.*
import kotlinx.coroutines.flow.first
import kotlinx.serialization.json.*
import okhttp3.mockwebserver.*
import org.junit.Assert.*
import org.junit.Test
import java.time.YearMonth
import java.util.concurrent.TimeUnit

class SessionTest {
    private val snapshot = """{"accounts":[{"id":1,"name":"Cash","type":"cash","archived":false,"openingBalance":100,"currency":"RUB","color":"#eeeeee","icon":"wallet"}],"groups":[],"categories":[],"transactions":[],"transactionsTotal":0,"budgets":[],"transfers":[]}"""
    private val write = Write("transactions", buildJsonObject { put("amount", -50) })
    private suspend fun Session.ready() = withTimeout(5000) { state.first { !it.busy } }
    private fun MockWebServer.send(body: String) = enqueue(MockResponse().setBody(body))
    private fun scenario(check: suspend (Session, MockWebServer, Revision) -> Unit) = runBlocking {
        MockWebServer().use { server ->
            server.send("""{"enabled":false}""")
            server.send("""{"access_token":"synthetic"}""")
            server.send("""{"id":1,"email":"test@example.org"}""")
            server.send(snapshot)
            val session = Session(this, apiFor = { Api(server.url("/api")) }, today = { YearMonth.of(2026,1) })
            session.connect("https://example.org"); session.ready()
            session.login("test@example.org", "synthetic", false)
            val revision = checkNotNull(session.ready().revision)
            try { check(session, server, revision) } finally { session.dispose() }
        }
    }
    @Test fun linkRefreshNeverFallsBackToAllRows() = scenario { session, server, _ ->
        val url = server.url("/api").transactionLink("a_b-123456789012345678")
        session.openLink("https://other.example.org/transactions?selection=a_b-123456789012345678")
        assertEquals(Problem.LINK, session.ready().error)
        assertEquals(4, server.requestCount)
        server.send(snapshot); server.send("""{"ids":[1,2],"size":2}""")
        session.openLink(url)
        assertEquals(setOf(1L, 2L), session.ready().filter.linked?.ids)
        server.send(snapshot); server.enqueue(MockResponse().setResponseCode(404))
        session.refresh()
        assertEquals(LinkedRows(emptySet(), 2), session.ready().filter.linked)
        session.filter(LedgerFilter()); server.send(snapshot); session.refresh()
        assertNull(session.ready().filter.linked)
        assertEquals(9, server.requestCount)
    }
    @Test fun reconciliationStopsWhenHistoryChanged() = scenario { session, server, revision ->
        server.send("[]")
        session.reconciliation(revision.book.accounts.getValue(1))
        val form = session.ready().review as Reconciliation
        server.send("""[{"id":9,"actualBalance":100,"computedBalance":100,"delta":0,"createdAt":"2026-03-01","adjustmentTxId":null}]""")
        session.save(checkNotNull(form.command("2.00")), revision)
        assertEquals(Problem.CHANGED, session.ready().error)
        assertEquals(6, server.requestCount)
        repeat(4) { server.takeRequest() }
        repeat(2) {
            val request = server.takeRequest()
            assertEquals("GET", request.method)
            assertEquals("/api/accounts/1/reconciles", request.path)
        }
    }
    @Test fun currencyFailureIsLocalAndRetriable() = scenario { session, server, revision ->
        server.enqueue(MockResponse().setResponseCode(503))
        session.currencies()
        val failed = withTimeout(3000) { session.state.first { it.currencyFailed } }
        assertFalse(failed.stale)
        assertSame(revision, failed.revision)
        server.send("""[{"code":"RUB","name":"Ruble","symbol":"₽","minorUnits":2,"accountPicker":true}]""")
        session.currencies()
        val loaded = withTimeout(3000) { session.state.first { it.catalog != null } }
        assertFalse(loaded.currencyFailed)
        repeat(4) { server.takeRequest() }
        repeat(2) {
            val request = server.takeRequest()
            assertEquals("/api/currencies", request.path)
            assertNull(request.getHeader("Authorization"))
        }
        session.logout()
        assertNull(session.state.value.catalog)
    }
    @Test fun browserLoginCompletesOnlyOnceAndChecksIdentity() = runBlocking {
        MockWebServer().use { server ->
            val host = "monori.alchemmist.xyz"
            val redirect = "https://$host/oidc/callback"
            val response = """{"transaction":"synthetic-only","url":"https://id.example.org/auth?code_challenge_method=S256&response_type=code&redirect_uri=$redirect&state=nonce&code_challenge=test"}"""
            server.send("""{"enabled":true,"ssoOnly":true}""")
            server.send(response); server.send(response)
            server.send("""{"access_token":"synthetic"}""")
            server.send("""{"id":1,"email":"test@example.org"}""")
            server.send(snapshot)
            val session = Session(this, apiFor = { Api(server.url("/api")) })
            try {
                session.connect("https://$host/"); session.ready()
                session.beginSso("other.example.org") { true }
                assertEquals(Problem.CALLBACK, session.ready().error)
                session.beginSso(host) { true }; session.ready()
                session.receiveSso("$redirect?state=bad&code=x")
                assertEquals(Problem.SSO, session.ready().error)
                assertEquals(2, server.requestCount)
                var launched = ""
                session.beginSso(host) { launched = it; true }
                assertTrue(session.ready().waitingForSso)
                assertTrue(launched.startsWith("https://id.example.org/auth?"))
                assertFalse(launched.contains("synthetic-only"))
                session.foreground(false); session.foreground(true)
                session.receiveSso("$redirect?code=ok&state=nonce")
                assertNotNull(session.ready().revision)
                assertEquals(1L, session.state.value.user?.id)
                session.receiveSso("$redirect?code=ok&state=nonce")
                assertEquals(6, server.requestCount)
                server.takeRequest()
                repeat(2) { assertEquals("/api/auth/oidc/start", server.takeRequest().path) }
                val finish = server.takeRequest()
                assertEquals("/api/auth/oidc/finish", finish.path)
                assertEquals("synthetic-only", wire.parseToJsonElement(finish.body.readUtf8()).jsonObject.text("transaction"))
                val me = server.takeRequest()
                assertEquals("/api/auth/me", me.path)
                assertEquals("Bearer synthetic", me.getHeader("Authorization"))
                assertEquals("/api/snapshot", server.takeRequest().path)
            } finally { session.dispose() }
        }
    }
    @Test fun noRetryAfterLostWrite() = scenario { session, server, revision ->
        server.enqueue(MockResponse().setSocketPolicy(SocketPolicy.DISCONNECT_AFTER_REQUEST))
        session.save(write, revision); session.save(write, revision)
        assertEquals(Problem.UNKNOWN, session.ready().error)
        session.save(write, revision)
        assertEquals(5, server.requestCount)
    }
    @Test fun noRetryOn503() = scenario { session, server, revision ->
        server.enqueue(MockResponse().setResponseCode(503).setHeader("Retry-After", "0"))
        server.send("{}")
        session.save(write, revision)
        assertEquals(Problem.UNKNOWN, session.ready().error)
        assertEquals(5, server.requestCount)
    }
    @Test fun acknowledgedButReadFailed() = scenario { session, server, revision ->
        server.send("""{"id":5}"""); server.enqueue(MockResponse().setResponseCode(500))
        session.save(write, revision)
        assertEquals(Problem.SAVED, session.ready().error)
        assertSame(revision, session.state.value.revision)
        assertTrue(session.state.value.stale)
        server.send(snapshot); session.refresh()
        assertFalse(session.ready().stale)
        assertEquals(7, server.requestCount)
    }
    @Test fun filtersSurviveRefreshButNotLogout() = scenario { session, server, _ ->
        val filter = LedgerFilter(account = 1, query = "synthetic", date = "2026-01", amount = "-1.25")
        session.filter(filter)
        session.toggleGroup(7)
        server.send(snapshot)
        session.refresh()
        assertEquals(filter, session.ready().filter)
        assertEquals(setOf(7L), session.state.value.collapsed)
        session.logout()
        assertEquals(LedgerFilter(), session.state.value.filter)
        assertTrue(session.state.value.collapsed.isEmpty())
    }
    @Test fun lateReadAfterLogout() = scenario { session, server, _ ->
        server.enqueue(MockResponse().setBody(snapshot).setBodyDelay(200, TimeUnit.MILLISECONDS))
        session.refresh()
        withTimeout(2000) { while (server.requestCount < 5) delay(5) }
        session.logout(); delay(300)
        assertNull(session.state.value.user)
        assertNull(session.state.value.revision)
    }
    @Test fun staleDraftAndExpiry() = scenario { session, server, old ->
        server.send(snapshot.replace("100", "200")); session.refresh(); session.ready()
        session.save(write, old)
        assertEquals(Problem.CHANGED, session.ready().error)
        assertEquals(5, server.requestCount)
        server.enqueue(MockResponse().setResponseCode(401)); session.refresh()
        assertEquals(Problem.EXPIRED, session.ready().error)
        assertNull(session.state.value.revision)
    }
    @Test fun equalDataOnDifferentServerIsNotTheSameSession() = scenario { session, server, original ->
        session.logout()
        server.send("""{"enabled":false}""")
        server.send("""{"access_token":"second"}""")
        server.send("""{"id":1,"email":"test@example.org"}""")
        server.send(snapshot)
        session.connect("https://other.example.org"); session.ready()
        session.login("test@example.org", "synthetic", false); session.ready()
        session.save(write, original)
        assertEquals(Problem.CHANGED, session.ready().error)
        assertEquals(8, server.requestCount)
    }
    @Test fun foregroundPollReplacesRevision() = scenario { session, server, _ ->
        server.enqueue(MockResponse().setBody(snapshot).setHeader("X-Monori-Cursor", "a&b"))
        server.send("""{"refresh":true,"cursor":"changed"}""")
        server.send(snapshot.replace("100", "300"))
        session.foreground(true)
        withTimeout(3000) { session.state.first { it.revision?.book?.balances?.get(1) == 300L } }
        session.foreground(false)
        assertEquals(7, server.requestCount)
        assertFalse(session.ready().stale)
    }
    @Test fun resumeAfterExpiryWipesWithoutNetwork() = runBlocking {
        var instant = 100L
        val payload = java.util.Base64.getUrlEncoder().encodeToString("""{"exp":120,"sub":"1"}""".toByteArray())
        MockWebServer().use { server ->
            server.send("""{"enabled":false}""")
            server.send("""{"access_token":"a.$payload.b"}""")
            server.send("""{"id":1,"email":"test@example.org"}""")
            server.send(snapshot)
            val session = Session(this, apiFor = { Api(server.url("/api")) }, now = { instant })
            try {
                session.connect("https://example.org"); session.ready()
                session.login("test@example.org", "synthetic", false)
                assertNotNull(session.ready().revision)
                session.foreground(false)
                instant = 120
                session.foreground(true)
                assertNull(session.ready().revision)
                assertEquals(Problem.EXPIRED, session.state.value.error)
                assertEquals(4, server.requestCount)
            } finally { session.dispose() }
        }
    }
    @Test fun unreadableCacheIsPurged() = runBlocking {
        val vault = object : Vault {
            var wiped = false
            override fun read(): Saved = throw java.security.InvalidKeyException()
            override fun clear() { wiped = true }
            override fun replace(saved: Saved) = error("unexpected write")
        }
        val session = Session(this, vault = vault)
        try {
            assertEquals(Problem.EXPIRED, session.ready().error)
            assertTrue(vault.wiped)
            assertNull(session.state.value.user)
        } finally { session.dispose() }
    }
    @Test fun cacheBounds() {
        val data = wire.decodeFromString<Snapshot>(snapshot)
        val payload = java.util.Base64.getUrlEncoder().encodeToString("""{"exp":200000,"sub":"1"}""".toByteArray())
        fun cache(id: Long) = Saved(1, "https://example.org/api", User(id, "test@example.org"), "a.$payload.b", 100, data)
        assertTrue(cache(1).eligible(101))
        assertFalse(cache(2).eligible(101))
        assertFalse(cache(1).eligible(99))
        assertFalse(cache(1).eligible(86500))
    }
}
