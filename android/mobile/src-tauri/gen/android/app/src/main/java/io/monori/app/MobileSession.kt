package io.monori.app

import android.content.Intent
import android.net.Uri
import android.os.SystemClock
import android.util.Base64
import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

private typealias Reply = (JSONObject) -> Unit
private fun errorResult(message: String) = JSONObject().put("error", message)
private class Rejected(val reason: String) : Exception()

internal fun endpoint(input: String): HttpUrl {
    val raw = input.trim().trimEnd('/')
    require(raw.isNotEmpty() && raw.none { it.isWhitespace() || it in "@?#\\%" })
    val value = if ("://" in raw) raw else "https://$raw"
    require(value.substringAfter("://").split('/').none { it.isEmpty() || it == "." || it == ".." })
    require(value.substringAfter("://").substringBefore('/').let { !it.endsWith(":") && !it.startsWith(".") })
    val url = value.toHttpUrl()
    require(url.isHttps || (BuildConfig.DEBUG && url.host == "127.0.0.1" && url.port == 18419))
    return if (url.pathSegments.last() == "api") url else url.newBuilder().addPathSegment("api").build()
}

private class Connection(val base: HttpUrl) {
    val handle = UUID.randomUUID().toString()
    @Volatile var bearer: String? = null
    val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .connectionPool(ConnectionPool(4,3,TimeUnit.SECONDS)).retryOnConnectionFailure(false).callTimeout(50, TimeUnit.SECONDS).readTimeout(40, TimeUnit.SECONDS).build()
    fun auth(path: String, data: RequestBody? = null): JSONObject {
        val request = Request.Builder().url("$base/auth/$path").apply { if (data != null) post(data) }.build()
        return client.newCall(request).execute().use {
            if (!it.isSuccessful) throw Rejected(when (it.code) {
                401 -> "Check your email and password."
                403 -> "This sign-in method is not allowed."
                409 -> "This account already exists. Try signing in."
                422 -> "Check the email and password format."
                429 -> "Too many attempts. Try again later."
                else -> "Server unavailable. Check the address and try again."
            })
            JSONObject(it.body!!.string())
        }
    }
    fun authenticated(result: JSONObject): JSONObject {
        bearer = result.getString("access_token").also { require(it.isNotBlank()) }
        return JSONObject().put("token",handle)
    }
    fun request(input: JSONObject): JSONObject {
        val path = input.getString("path")
        require(path.startsWith("/api/") && '\\' !in path && '#' !in path)
        val url = (base.toString() + path.removePrefix("/api")).toHttpUrl()
        require(url.encodedPath.startsWith(base.encodedPath + "/"))
        val headers = input.getJSONObject("headers")
        val method = input.getString("method")
        val builder = Request.Builder().url(url)
        if (headers.has("authorization")) {
            require(headers.getString("authorization") == "Bearer $handle")
            builder.header("Authorization", "Bearer ${requireNotNull(bearer)}")
        }
        for (key in headers.keys()) if (key in setOf("accept", "if-none-match", "if-match", "content-type") || key.startsWith("x-monori-")) {
            builder.header(key,headers.getString(key))
        }
        val body = if (input.isNull("body")) null else Base64.decode(input.getString("body"), Base64.DEFAULT)
        builder.method(method, if (body != null || method in listOf("POST","PUT","PATCH")) (body ?: ByteArray(0)).toRequestBody(headers.optString("content-type").toMediaTypeOrNull()) else null)
        val transport = if (method == "GET") client.newBuilder().retryOnConnectionFailure(true).build() else client
        return transport.newCall(builder.build()).execute().use { response ->
            val out = JSONObject()
            for (name in response.headers.names()) if (name.lowercase() in setOf("content-type","etag","retry-after","content-disposition") || name.startsWith("x-monori-", true)) out.put(name,response.header(name))
            JSONObject().put("status",response.code).put("headers",out)
                .put("body",Base64.encodeToString(response.body!!.bytes(), Base64.NO_WRAP))
        }
    }
}

private fun JSONObject.body() = toString().toRequestBody("application/json".toMediaTypeOrNull())
private fun HttpUrl.one(key: String) = requireNotNull(queryParameterValues(key).singleOrNull()).also { require(it.isNotBlank()) }
private class Pending(val connection: Connection, val state: String, val browserState: String, val transaction: String, val reply: Reply) {
    val expiry = SystemClock.elapsedRealtime() + 300000
}

internal class MobileSession(private val activity: MainActivity) {
    private val updates = Updates(activity)
    private val unlock = Unlock(activity)
    @Volatile private var generation = 0L
    private val workers = Executors.newFixedThreadPool(6)
    private val preferences = activity.getSharedPreferences("address",0)
    @Volatile private var current: Connection? = null
    @Volatile private var pending: Pending? = null
    @Synchronized private fun reset() {
        generation++
        val previous = current
        current = null
        previous?.client?.dispatcher?.cancelAll()
        cancel()
    }
    @Synchronized fun close() { updates.close(); reset(); workers.shutdownNow() }
    private fun cancel() {
        val flow = pending
        pending = null
        flow?.reply?.invoke(errorResult("Sign-in cancelled."))
    }
    @Synchronized private fun work(reply: Reply, block: () -> JSONObject?) {
        if (workers.isShutdown) return
        workers.execute {
            val result = try { block() } catch (e: Exception) {
                errorResult(when(e) {
                    is Rejected -> e.reason
                    is SSLException -> "Could not verify the server certificate."
                    is java.io.IOException -> "Cannot reach the server. Check your connection."
                    else -> "Check the HTTPS address and try again."
                })
            }
            if (result != null) reply(result)
        }
    }
    fun handle(input: JSONObject, reply: Reply) {
        val action = input.optString("action")
        if (action == "connect" || action == "logout") reset()
        if (action == "cancel") { generation++; cancel() }
        val owner = current
        val epoch = generation
        work(reply) {
            when (action) {
                "cancel" -> JSONObject()
                "update" -> updates.handle(input)
                "linkSettings" -> {
                    val actionName = if (android.os.Build.VERSION.SDK_INT >= 31)
                        android.provider.Settings.ACTION_APP_OPEN_BY_DEFAULT_SETTINGS
                    else android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS
                    activity.startActivity(Intent(actionName,Uri.parse("package:${activity.packageName}")))
                    JSONObject()
                }
                "logout" -> { unlock.remove(); JSONObject() }
                "biometrics" -> JSONObject().put("available",unlock.available()).put("saved",unlock.exists())
                "enroll", "unlock" -> {
                    val server = requireNotNull(preferences.getString("server",null))
                    val client = if (action == "unlock") Connection(endpoint(server)) else requireNotNull(owner)
                    val token = if (action == "enroll") requireNotNull(client.bearer) else null
                    unlock.prompt(server, token, workers, { generation == epoch }) { value ->
                        synchronized(this) {
                            if (generation == epoch && value != null) {
                                client.bearer = value
                                current = client
                                reply(JSONObject().put("token",client.handle))
                            } else reply(errorResult("Biometric sign-in cancelled. Use your regular sign-in instead."))
                        }
                    }
                    null
                }
                "server" -> JSONObject().put("server", preferences.getString("server", ""))
                "connect" -> {
                    val client = Connection(endpoint(input.getString("address")))
                    val policy = client.auth("oidc/status")
                    val enabled = policy.getBoolean("enabled")
                    val only = policy.optBoolean("ssoOnly")
                    if (!enabled && only) throw Rejected("Sign-in is disabled on this server.")
                    val server = client.base.toString().removeSuffix("/api")
                    synchronized(this) {
                        require(epoch == generation)
                        if (unlock.exists()) unlock.remove()
                        preferences.edit().putString("server", server).apply()
                        current = client
                    }
                    JSONObject().put("server",server).put("enabled",enabled).put("ssoOnly",only)
                }
                else -> {
                    val client = requireNotNull(owner)
                    require(current === client)
                    val result = when(action) {
                        "login" -> {
                            val email = input.getString("email")
                            val password = input.getString("password")
                            if (input.optBoolean("register")) client.auth("register", JSONObject().put("email",email).put("password",password).body())
                            client.authenticated(client.auth("token",FormBody.Builder().add("username",email).add("password",password).build()))
                        }
                        "sso" -> start(client,reply,epoch)
                        "export" -> {
                            require(client.bearer != null)
                            val data = Base64.decode(input.getString("body"), Base64.DEFAULT)
                            require(data.size <= 24*1024*1024)
                            activity.runOnUiThread {
                                if (current === client) activity.export { uri ->
                                    work(reply) {
                                        if (uri != null && current === client) {
                                            checkNotNull(activity.contentResolver.openOutputStream(uri,"wt")).use { it.write(data) }
                                        }
                                        JSONObject()
                                    }
                                }
                            }
                            null
                        }
                        "request" -> { require(client.bearer != null); client.request(input) }
                        else -> throw Rejected("Unsupported action.")
                    }
                    require(client === current)
                    result
                }
            }
        }
    }
    private fun start(client: Connection, reply: Reply, epoch: Long): JSONObject? {
        if (client.base.host != BuildConfig.CALLBACK_HOST || client.base.port != 443) throw Rejected("This build does not support SSO for this server.")
        val result = client.auth("oidc/start",JSONObject().body())
        val url = result.getString("url").toHttpUrl()
        require(url.isHttps && url.username.isEmpty() && url.password.isEmpty() && url.fragment == null)
        require(url.one("redirect_uri") == "https://${BuildConfig.CALLBACK_HOST}/oidc/callback")
        require(url.one("code_challenge_method") == "S256" && url.one("response_type") == "code")
        url.one("code_challenge")
        // Route only the browser round trip. The signed server transaction still
        // binds the original random state; never derive it from a callback.
        val state = url.one("state")
        val browserState = (if (BuildConfig.APPLICATION_ID == "io.monori.app.debug") "monori-debug." else "monori-app.") + state
        val authorization = url.newBuilder().setQueryParameter("state",browserState).build()
        val flow = Pending(client,state,browserState,result.getString("transaction"),reply)
        activity.runOnUiThread {
            if (current !== client || epoch != generation) { reply(errorResult("Sign-in cancelled.")); return@runOnUiThread }
            pending = flow
            activity.window.decorView.postDelayed({ if (pending === flow) cancel() },300000)
            try { activity.startActivity(Intent(Intent.ACTION_VIEW,Uri.parse(authorization.toString())).addCategory(Intent.CATEGORY_BROWSABLE)) }
            catch (_: Exception) { pending = null; reply(errorResult("Install a browser and try again.")) }
        }
        return null
    }
    fun callback(raw: String) {
        val flow = pending ?: return
        if (raw.length > 32768 || raw.substringBefore('?') != "https://${BuildConfig.CALLBACK_HOST}/oidc/callback") return
        val url = runCatching { raw.toHttpUrl() }.getOrNull() ?: return
        if (url.fragment != null || url.queryParameterValues("state").singleOrNull() != flow.browserState) return
        pending = null
        work(flow.reply) {
            if (current !== flow.connection || SystemClock.elapsedRealtime() >= flow.expiry) throw Rejected("Sign-in expired. Try again.")
            if ("error" in url.queryParameterNames) throw Rejected("Sign-in cancelled.")
            val body = JSONObject().put("state",flow.state).put("transaction",flow.transaction).put("code",url.one("code"))
            flow.connection.authenticated(flow.connection.auth("oidc/finish",body.body()))
        }
    }
}
