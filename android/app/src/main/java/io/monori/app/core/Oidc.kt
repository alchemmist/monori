package io.monori.app

import kotlinx.serialization.json.*
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull

class InvalidSso : Exception()
class WrongRedirect : Exception()

// Only the authorization URL leaves the process. The signed transaction contains
// the server's PKCE verifier and must never be placed in an Intent or saved state.
class OidcFlow private constructor(
    val authorization: String, private val transaction: String, private val state: String,
    private val redirect: String, private val expires: Long
) {
    companion object {
        fun start(body: JsonObject, callbackHost: String, now: Long): OidcFlow {
            val url = body.text("url").toHttpUrlOrNull() ?: throw InvalidSso()
            if (!url.isHttps || url.username.isNotEmpty() || url.password.isNotEmpty() || url.fragment != null) throw InvalidSso()
            val redirect = "https://$callbackHost/oidc/callback"
            if (url.one("redirect_uri") != redirect) throw WrongRedirect()
            if (url.one("response_type") != "code" || url.one("code_challenge_method") != "S256") throw InvalidSso()
            url.one("code_challenge")
            val transaction = body.text("transaction")
            if (transaction.length !in 1..8192) throw InvalidSso()
            return OidcFlow(url.toString(), transaction, url.one("state"), redirect, now + 300)
        }
        private fun HttpUrl.one(key: String) = queryParameterValues(key).singleOrNull()?.takeIf { it.isNotBlank() } ?: throw InvalidSso()
    }
    fun finish(raw: String, now: Long): JsonObject {
        if (now >= expires || raw.length > 32768 || raw.substringBefore('?') != redirect) throw InvalidSso()
        val url = raw.toHttpUrlOrNull() ?: throw InvalidSso()
        if (url.fragment != null || "error" in url.queryParameterNames || url.one("state") != state) throw InvalidSso()
        val code = url.one("code")
        if (code.length > 8192) throw InvalidSso()
        return buildJsonObject { put("transaction", transaction); put("state", state); put("code", code) }
    }
}
