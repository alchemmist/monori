package io.monori.app

import kotlinx.serialization.json.*
import okhttp3.mockwebserver.*
import org.junit.Assert.*
import org.junit.Test
import java.time.YearMonth

class ClientTest {
    @Test fun money() {
        assertEquals(123456L, minor("1 234,56"))
        assertEquals(-123456L, minor("-1\u00a0234.56"))
        assertEquals(Long.MAX_VALUE, minor(major(Long.MAX_VALUE)))
        listOf("12,345", "9999999999999999999", "1e9", "1 23").forEach { assertNull(minor(it)) }
    }
    @Test fun urls() {
        for (suffix in listOf("", "/", "/api/"))
            assertEquals("https://example.org/me/api", destination("https://example.org/me$suffix").toString())
        for (bad in listOf("http://example.org", "https://me@host", "https://host?abc", "https://host/#", "https://host/../x"))
            assertTrue(runCatching { destination(bad) }.isFailure)
    }
    @Test fun bankScopeMustMatchBeforeConfirmation() {
        MockWebServer().use { server ->
            val account = Account(7, "Test", "cash", false, 0, null, "RUB", false, "#eeeeee", "wallet", 2)
            val window = Window("2026-01-03", "2026-01-04")
            val api = Api(server.url("/api"))
            val scope = """[{"accountId":7,"requested":{"start":"2026-01-03","end":"2026-01-04"}}]"""
            server.enqueue(MockResponse().setBody(scope))
            server.enqueue(MockResponse().setBody(scope.replace(":7", ":8")))
            val reviewed = api.preview(account, window)
            assertEquals("connections/2/sync", reviewed.command.path)
            assertEquals("7", reviewed.command.data!!.text("accountId"))
            assertEquals("/api/connections/2/sync/preview", server.takeRequest().path)
            assertThrows(IllegalArgumentException::class.java) { api.preview(account, window) }
            assertEquals(2, server.requestCount)
        }
    }
    @Test fun validationEnvelope() {
        MockWebServer().use { server ->
            val api = Api(server.url("/api"))
            server.enqueue(MockResponse().setResponseCode(422).setBody("""{"detail":[{"loc":["body","amount"],"msg":"private input"}]}"""))
            val invalid = assertThrows(Failure::class.java) { api.write(Write("transactions", buildJsonObject {})) }
            assertEquals(Problem.AMOUNT, problem(invalid))
            assertNull(invalid.message)
            server.enqueue(MockResponse().setResponseCode(429).setHeader("Retry-After", "25"))
            val limited = assertThrows(Failure::class.java) { api.policy() }
            assertEquals(Problem.LIMIT, problem(limited))
            assertEquals(25L, limited.retrySeconds)
        }
    }
    @Test fun contract() {
        MockWebServer().use { server ->
            server.enqueue(MockResponse().setBody("""{"access_token":"synthetic"}"""))
            server.enqueue(MockResponse().setBody("""{"email":"a@b.test","id":1,"extra":true}"""))
            server.enqueue(MockResponse().setBody("""{"refresh":true,"cursor":"b"}"""))
            server.enqueue(MockResponse().setResponseCode(307).setHeader("Location", "/other"))
            val api = Api(server.url("/me/api"))
            assertEquals(1L, api.signIn("a@b.test", "a+b", false).id)
            assertTrue(api.poll("a&b").refresh)
            assertThrows(Failure::class.java) { api.write(Write("transactions", buildJsonObject {})) }
            with(server.takeRequest()) {
                assertEquals("/me/api/auth/token", path)
                assertEquals("username=a%40b.test&password=a%2Bb", body.readUtf8())
            }
            assertEquals("Bearer synthetic", server.takeRequest().getHeader("Authorization"))
            assertEquals("/me/api/changes?since=a%26b", server.takeRequest().path)
            assertEquals("POST", server.takeRequest().method)
            assertEquals(4, server.requestCount)
        }
    }
}
