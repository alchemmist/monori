package io.monori.app

import kotlinx.serialization.json.*
import okhttp3.*
import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit
import java.time.YearMonth

fun destination(raw: String): HttpUrl {
    val s = raw.trim().trimEnd('/')
    require(s.startsWith("https://") && s.none { it.isWhitespace() || it in "@?#\\%" })
    require(s.length > 8 && s[8] != '/' && s.substring(8).split('/').none { it == "." || it == ".." || it.isEmpty() })
    val url = s.toHttpUrl()
    return if (url.pathSegments.last() == "api") url else url.newBuilder().addPathSegment("api").build()
}
class Failure(val status: Int, val retrySeconds: Long? = null, val field: Problem? = null) : Exception()

// Only disclose recognized field names. Neither raw HTML nor server-provided
// validation text (which may contain submitted secrets) goes into UI state.
private fun Response.failure(): Failure {
    val field = if (code == 401 || code == 422) runCatching {
        val detail = wire.parseToJsonElement(peekBody(8192).string()).jsonObject.getValue("detail")
        if (code == 401) when (detail.jsonPrimitive.contentOrNull) {
            "no account is registered for this email" -> Problem.EMAIL
            "incorrect password" -> Problem.WRONG_PASSWORD
            else -> null
        } else when (detail.jsonArray.first().jsonObject.getValue("loc").jsonArray.last().jsonPrimitive.contentOrNull) {
            "amount", "openingBalance" -> Problem.AMOUNT
            "date", "openingDate", "startDate" -> Problem.DATE
            "categoryId" -> Problem.CATEGORY
            "accountId", "fromAccountId", "toAccountId" -> Problem.ACCOUNT
            else -> null
        }
    }.getOrNull() else null
    return Failure(code, header("Retry-After")?.toLongOrNull(), field)
}
data class Write(val path: String, val data: JsonObject? = null, val method: String = "POST", val multipart: MultipartBody? = null)
data class Revision(val book: Book, val cursor: String?, val owner: Any = Any())
class Api(val base: HttpUrl) {
    private val owner = Any()
    private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
        .retryOnConnectionFailure(false).readTimeout(35, TimeUnit.SECONDS).callTimeout(60, TimeUnit.SECONDS).build()
    var token: String? = null
        private set
    fun restore(saved: Saved) {
        require(base.toString() == saved.server)
        token = saved.bearer
    }
    fun identity() = wire.decodeFromString<User>(call("auth/me").first)
    private val polling = client.newBuilder().dispatcher(Dispatcher()).build()
    fun stopPoll() = polling.dispatcher.cancelAll()
    fun cancel() { stopPoll(); client.dispatcher.cancelAll() }
    private fun call(path: String, method: String = "GET", body: RequestBody? = null, since: String? = null, hiddenOffset: Int? = null): Pair<String, String?> {
        val url = base.newBuilder().addPathSegments(path).apply {
            if (path.endsWith("/refund-suggestions")) addQueryParameter("include_all", "true")
            if (path == "transfers/suggestions") addQueryParameter("reviewAccounts", "true")
            if (path == "rules/preview") addQueryParameter("pending", "true")
            if (hiddenOffset != null) {
                addQueryParameter("hidden", "true"); addQueryParameter("limit", "200"); addQueryParameter("offset", hiddenOffset.toString())
            }
            if (since != null) addQueryParameter("since", since)
        }.build()
        // OkHttp can follow a 503 + Retry-After: 0 even with connection retry disabled.
        val once = body?.let { source -> object : RequestBody() {
            override fun contentType() = source.contentType()
            override fun contentLength() = source.contentLength()
            override fun isOneShot() = true
            override fun writeTo(sink: okio.BufferedSink) = source.writeTo(sink)
        } }
        val request = Request.Builder().url(url).method(method, once).apply {
            if (path != "currencies") token?.let { header("Authorization", "Bearer $it") }
        }.build()
        return (if (since == null) client else polling).newCall(request).execute().use {
            if (!it.isSuccessful) throw it.failure()
            checkNotNull(it.body).string() to it.header("X-Monori-Cursor")
        }
    }
    private fun json(body: JsonObject) = body.toString().toRequestBody("application/json".toMediaType())
    fun currencies() = CurrencyCatalog(wire.decodeFromString<List<CurrencyEntry>>(call("currencies").first))
    fun policy() = wire.decodeFromString<Policy>(call("auth/oidc/status").first)
    fun startOidc(callbackHost: String, now: Long): OidcFlow {
        token = null
        val response = call("auth/oidc/start", "POST", ByteArray(0).toRequestBody()).first
        return OidcFlow.start(wire.parseToJsonElement(response).jsonObject, callbackHost, now)
    }
    fun finishOidc(body: JsonObject): User {
        val response = call("auth/oidc/finish", "POST", json(body)).first
        token = wire.parseToJsonElement(response).jsonObject.text("access_token")
        return identity()
    }
    fun signIn(email: String, password: String, register: Boolean): User {
        token = null
        if (register) call("auth/register", "POST", json(buildJsonObject {
            put("email", email); put("password", password)
        }))
        val form = FormBody.Builder().add("username", email).add("password", password).build()
        token = wire.parseToJsonElement(call("auth/token", "POST", form).first).jsonObject.text("access_token")
        return identity()
    }
    fun read(period: YearMonth, account: Long? = null): Revision {
        val (body, cursor) = call("snapshot")
        val data = wire.decodeFromString<Snapshot>(body)
        return Revision(Kernel.project(data, period, account?.takeIf { id -> data.accounts.any { it.id == id } }), cursor, owner)
    }
    fun poll(cursor: String) = wire.decodeFromString<Changes>(call("changes", since = cursor).first)
    fun previewWorkbook(file: WorkbookFile): WorkbookReview {
        val response = call("import/workbook/preview", "POST", file.form().build()).first
        return WorkbookReview(file, wire.decodeFromString<WorkbookSummary>(response))
    }
    fun workbook(): ByteArray {
        val url = base.newBuilder().addPathSegments("export/xlsx").build()
        val request = Request.Builder().url(url).header("Authorization", "Bearer ${checkNotNull(token)}").build()
        return client.newCall(request).execute().use {
            if (!it.isSuccessful) throw Failure(it.code)
            val body = checkNotNull(it.body)
            require(body.contentType()?.subtype == "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            body.bytes()
        }
    }
    fun candidates() = wire.decodeFromString<Candidates>(call("transfers/suggestions").first)
    fun receipts(accountId: Long) = wire.decodeFromString<List<BalanceReceipt>>(call("accounts/$accountId/reconciles").first)
    fun hidden(): Hidden {
        val rows = mutableListOf<Tx>()
        do {
            val page = wire.decodeFromString<Hidden>(call("transactions", hiddenOffset = rows.size).first)
            rows.addAll(page.rows)
            if (rows.size >= page.total || page.rows.isEmpty()) return Hidden(page.total, rows.filter { it.hidden }.distinctBy { it.id })
        } while (true)
    }
    fun connectors() = Capabilities(wire.decodeFromString<List<Connector>>(call("connections/available").first))
    fun preview(account: Account, range: Window): BankPreview {
        val path = "connections/${requireNotNull(account.connectionId)}/sync"
        val body = buildJsonObject {
            put("accountId", account.id)
            putJsonObject("period") { put("kind", "custom"); put("start", range.start); put("end", range.end) }
        }
        val scope = wire.decodeFromString<List<Scope>>(call("$path/preview", "POST", json(body)).first).single()
        require(scope.accountId == account.id && scope.requested == range)
        return BankPreview(account, range, Write(path, body))
    }
    fun purchases(id: Long) = wire.decodeFromString<Purchases>(call("transactions/$id/refund-suggestions").first)
    fun createLink(ids: Set<Long>): PrivateLink {
        require(ids.size in 1..10000 && ids.all { it > 0 })
        val body = json(buildJsonObject { put("ids", wire.encodeToJsonElement(ids.sorted())) })
        val key = wire.parseToJsonElement(call("transaction-links", "POST", body).first).jsonObject.text("link")
        return PrivateLink(base.transactionLink(key))
    }
    fun resolveLink(input: String): LinkedRows {
        val key = base.linkKey(input)
        return wire.decodeFromString(call("transaction-links/$key").first)
    }
    fun rules() = wire.decodeFromString<RuleSet>(call("rules").first)
    fun predictions(set: RuleSet) = wire.decodeFromString<Predictions>(call("rules/preview", "POST",
        json(wire.encodeToJsonElement(set).jsonObject)).first)
    fun recurring() = wire.decodeFromString<Schedules>(call("recurring").first)
    fun statement(text: String, account: Long) = wire.decodeFromString<Statement>(call("import/preview", "POST",
        json(buildJsonObject { put("text", text); put("accountId", account) })).first)
    fun recheck(batch: Statement): Statement {
        val body = json(buildJsonObject { put("rows", wire.encodeToJsonElement(batch.rows)) })
        val checks = wire.decodeFromString<StatementChecks>(call("import/duplicates", "POST", body).first)
        return batch.checked(checks)
    }
    fun write(edit: Write): JsonObject {
        val body = edit.multipart ?: edit.data?.let(::json) ?: ByteArray(0).toRequestBody()
        val ack = wire.parseToJsonElement(call(edit.path, edit.method, body).first).jsonObject
        when {
            edit.path.endsWith("/reconcile") -> ack.text("delta").toLong()
            edit.path.endsWith("/with-legs") -> require(ack.text("deleted") == "2")
            edit.path.endsWith("/sync") -> ack.text("status")
            edit.path == "budgets/bulk" -> require(ack.text("set").toInt() == edit.data!!.getValue("cells").jsonArray.size)
            edit.path == "transactions/bulk" -> require(ack.text("affected").toInt() == edit.data!!.getValue("ids").jsonArray.size)
            edit.path.endsWith("/reorder") -> require(ack.getValue("ok").jsonPrimitive.boolean)
            edit.path == "rules" -> ack.text("revision").toLong()
            edit.path == "rules/apply" -> require(ack.text("updated").toInt() == edit.data!!.getValue("ids").jsonArray.size)
            edit.path == "import/commit" || edit.path == "import/workbook/commit" -> { ack.text("inserted").toInt(); ack.text("skipped").toInt() }
            edit.path == "recurring/process" -> ack.getValue("rows").jsonArray
            edit.path.endsWith("/splits") -> ack.getValue("splits").jsonArray
            edit.path == "transfers/suggestions/dismiss" -> require(ack.getValue("ok").jsonPrimitive.boolean)
            edit.path == "transfers/detect" -> ack.getValue("merged").jsonArray
            edit.createsTransfer -> require(ack.text("transfer_id").isNotBlank())
            edit.method == "POST" -> ack.text("id").toLong()
            else -> check(ack.getValue("ok").jsonPrimitive.boolean)
        }
        return ack
    }
}
