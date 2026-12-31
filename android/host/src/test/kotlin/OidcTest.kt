package io.monori.app

import kotlinx.serialization.json.*
import org.junit.Assert.*
import org.junit.Test

class OidcTest {
    private val host = "monori.alchemmist.xyz"
    private val redirect = "https://$host/oidc/callback"
    private fun start(callback: String = redirect) = OidcFlow.start(buildJsonObject {
        put("transaction", "synthetic-only")
        put("url", "https://id.example.org/authorize?response_type=code&state=nonce&code_challenge_method=S256&code_challenge=synthetic&redirect_uri=$callback")
    }, host, 100)
    @Test fun contract() {
        val flow = start()
        assertFalse(flow.authorization.contains("synthetic-only"))
        val result = flow.finish("$redirect?state=nonce&code=a%2Bb%3D", 110)
        assertEquals("a+b=", result.text("code"))
        assertEquals("synthetic-only", result.text("transaction"))
        assertEquals("nonce", result.text("state"))
    }
    @Test fun rejectUnboundResponses() {
        val flow = start()
        val good = "$redirect?state=nonce&code=test"
        for (invalid in listOf(good.replace(host, "other.example.org"), good.replace("https", "http"),
            good.replace("nonce", "wrong"), "$good&state=nonce", "$good&code=x", "$good&error=denied", "$good#fragment")) {
            assertThrows(InvalidSso::class.java) { flow.finish(invalid, 110) }
        }
        assertThrows(InvalidSso::class.java) { flow.finish(good, 400) }
        assertThrows(WrongRedirect::class.java) { start("https://other.example.org/oidc/callback") }
    }
}
