package io.monori.app

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockWebServer
import org.junit.Assert.*
import org.junit.Test

class PrivateLinkTest {
    private val base = destination("https://example.org:9443/tenant/api")
    private val slug = "a_b-123456789012345678"

    @Test fun canonicalWebPathAndOptionalFocus() {
        val url = base.transactionLink(slug)
        assertEquals("https://example.org:9443/tenant/transactions?selection=$slug", url)
        assertEquals(slug, base.linkKey(url))
        assertEquals(slug, base.linkKey("$url&q=%23123"))
    }

    @Test fun untrustedTargetsAreRejectedBeforeNetwork() {
        MockWebServer().use { server ->
            val client = Api(server.url("/tenant/api"))
            val url = client.base.transactionLink(slug)
            for (bad in listOf(base.transactionLink(slug), url.replace("tenant", "other"),
                url.replace("http://", "http://user@"), "$url#fragment", "$url&selection=$slug",
                "$url%2F", "$url&q=secret", url.replace(slug, "../me"))) {
                assertThrows(InvalidLink::class.java) { client.resolveLink(bad) }
            }
            assertEquals(0, server.requestCount)
        }
    }

    @Test fun missingMembersNeverWidenFilter() = runBlocking {
        val tx = Tx(1, "2026-03-01", 1, -12, "Test", null, "", "manual", false, null, null, null, emptyList())
        val rows = listOf(tx, tx.copy(id = 2))
        assertEquals(listOf(tx), LedgerFilter(linked = LinkedRows(setOf(1), 3)).apply(rows))
        assertTrue(LedgerFilter(linked = LinkedRows(emptySet(), 3)).apply(rows).isEmpty())
    }
}
