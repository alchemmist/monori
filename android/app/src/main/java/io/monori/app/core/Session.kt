package io.monori.app

import java.time.YearMonth
import javax.net.ssl.SSLException
import kotlinx.coroutines.*
import kotlinx.coroutines.flow.*
import kotlinx.serialization.json.encodeToJsonElement
import kotlinx.serialization.json.decodeFromJsonElement
import kotlin.random.Random
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

// All state transitions occur on the scope's single UI dispatcher. IO results
// publish only through their owning coroutine; a logout cancels that owner.
data class State(
    val waitingForSso: Boolean = false,
    val filter: LedgerFilter = LedgerFilter(), val collapsed: Set<Long> = emptySet(),
    val catalog: CurrencyCatalog? = null, val currencyFailed: Boolean = false, val watching: Boolean = false,
    val review: Review? = null, val outcome: Outcome? = null, val savedAt: Long? = null, val server: String? = null, val policy: Policy? = null, val user: User? = null,
    val revision: Revision? = null, val busy: Boolean = false, val stale: Boolean = false,
    val error: Problem? = null, val receipt: Int = 0, val session: Long = 0
)
class Session(
    private val scope: CoroutineScope,
    private val io: CoroutineDispatcher = Dispatchers.IO,
    private val apiFor: (okhttp3.HttpUrl) -> Api = ::Api,
    private val vault: Vault? = null,
    private val now: () -> Long = { java.time.Instant.now().epochSecond },
    private val today: () -> YearMonth = { YearMonth.now() }
) {
    private val mutable = MutableStateFlow(State())
    val state = mutable.asStateFlow()
    private var current: State
        get() = mutable.value
        set(value) { mutable.value = value }
    private var api: Api? = null
    private var task: Job? = null
    private var watcher: Job? = null
    private var catalogJob: Job? = null
    private var active = false
    private var recovery: Job? = null
    private var expiryCheck: Job? = null
    private var expiresAt = Long.MAX_VALUE

    private fun expired(): Boolean {
        val stamp = current.savedAt
        val instant = now()
        return instant >= expiresAt || (stamp != null && (instant < stamp || instant - stamp >= 86400))
    }

    private fun monitor(client: Api, owner: User) {
        // Opaque tokens remain server-authorized only and cannot unlock cold storage.
        expiresAt = runCatching { expiry(checkNotNull(client.token), owner) }.getOrDefault(Long.MAX_VALUE)
        expiryCheck?.cancel()
        expiryCheck = scope.launch {
            while (isActive && api === client) {
                val deadline = minOf(expiresAt, current.savedAt?.plus(86400) ?: Long.MAX_VALUE)
                delay((deadline - now()).coerceIn(1, 60) * 1000)
                if (expired()) { logout(Problem.EXPIRED); break }
            }
        }
    }
    private var failures = 0
    private var period = today()

    private val storage = Mutex()
    private var oidc: OidcFlow? = null
    private var verified = false
    private var activeLink: String? = null
    init {
        if (vault != null) {
            current = State(busy = true)
            task = scope.launch {
                try {
                    val saved = withContext(io) { storage.withLock {
                        vault.read()?.also { require(it.eligible(now())) }
                    } }
                    if (saved == null) { current = State(); return@launch }
                    val client = apiFor(destination(saved.server))
                    api = client
                    client.restore(saved)
                    val cached = withContext(io) { Kernel.project(saved.snapshot, period) }
                    current = State(user = saved.user, server = saved.server, revision = Revision(cached, null),
                        savedAt = saved.savedAt, stale = true)
                    monitor(client, saved.user)
                    refresh()
                } catch (e: CancellationException) { throw e }
                catch (_: Exception) { logout(Problem.EXPIRED) }
                catch (_: LinkageError) { logout(Problem.PROTOCOL) }
            }
        }
    }
    fun dispose() { task?.cancel(); watcher?.cancel(); catalogJob?.cancel(); recovery?.cancel(); expiryCheck?.cancel(); api?.cancel() }
    fun logout(reason: Problem? = null) {
        task?.cancel(); watcher?.cancel(); catalogJob?.cancel(); recovery?.cancel(); expiryCheck?.cancel(); api?.cancel(); api = null
        oidc = null
        verified = false
        activeLink = null
        expiresAt = Long.MAX_VALUE
        current = State(error = reason, session = current.session + 1, busy = vault != null)
        if (vault != null) task = scope.launch {
            val wiped = withContext(NonCancellable + io) { storage.withLock { runCatching { vault.clear() }.isSuccess } }
            if (isActive) current = current.copy(busy = false, error = if (wiped) reason else Problem.PROTOCOL)
        }
        failures = 0
        period = today()
    }
    fun toggleGroup(id: Long) {
        if (current.user == null) return
        val hidden = current.collapsed
        current = current.copy(collapsed = if (id in hidden) hidden - id else hidden + id)
    }
    fun filter(value: LedgerFilter) {
        if (current.user == null) return
        if (value.linked == null) activeLink = null
        current = current.copy(filter = value)
    }
    fun foreground(start: Boolean) {
        active = start
        if (!start) { stopPoll(); recovery?.cancel() }
        else if (current.user != null) {
            if (expired()) logout(Problem.EXPIRED) else refresh()
        }
    }
    private fun stopPoll() {
        watcher?.cancel(); watcher = null
        current = current.copy(watching = false)
        api?.stopPoll()
    }
    fun currencies() {
        val client = api ?: return
        if (current.user == null || current.catalog != null || catalogJob?.isActive == true) return
        current = current.copy(currencyFailed = false)
        catalogJob = scope.launch {
            try {
                val catalog = withContext(io) { client.currencies() }
                current = current.copy(catalog = catalog)
            } catch (e: CancellationException) { throw e }
            catch (_: Exception) {
                ensureActive()
                if (api === client) current = current.copy(currencyFailed = true)
            }
        }
    }
    fun connect(raw: String) {
        if (current.busy) return
        val url = runCatching { destination(raw) }.getOrNull()
        if (url == null) { current = current.copy(error = Problem.ADDRESS); return }
        api = apiFor(url)
        launch { client ->
            val policy = withContext(io) { client.policy() }
            current = current.copy(server = url.toString(), policy = policy)
        }
    }
    fun beginSso(host: String, openBrowser: (String) -> Boolean) {
        if (current.policy?.enabled != true || current.user != null || current.busy) return
        cancelSso()
        launch { client ->
            val origin = destination(checkNotNull(current.server))
            if (origin.host != host || origin.port != 443 || !origin.isHttps) throw WrongRedirect()
            val flow = withContext(io) { client.startOidc(host, now()) }
            oidc = flow
            current = current.copy(waitingForSso = true)
            if (!openBrowser(flow.authorization)) {
                cancelSso()
                current = current.copy(error = Problem.BROWSER)
            }
        }
    }
    fun cancelSso() {
        oidc = null
        current = current.copy(waitingForSso = false)
    }
    fun receiveSso(url: String) {
        val flow = oidc ?: return
        if (current.busy || current.user != null) return
        cancelSso()
        launch { client ->
            val body = flow.finish(url, now())
            val user = withContext(io) {
                try { client.finishOidc(body) }
                catch (e: Failure) { if (e.status in listOf(400, 401)) throw InvalidSso() else throw e }
            }
            signedIn(client, user)
        }
    }
    fun login(email: String, password: String, register: Boolean) = launch { client ->
        cancelSso()
        signedIn(client, withContext(io) { client.signIn(email.trim(), password, register) })
    }
    private suspend fun signedIn(client: Api, user: User) {
        verified = true
        current = current.copy(user = user)
        monitor(client, user)
        load(client, period)
    }
    fun refresh(month: YearMonth = period): Unit = launch { client ->
        try { load(client, month) }
        catch (e: Exception) {
            currentCoroutineContext().ensureActive()
            current = current.copy(stale = true)
            if (active && failures < 4 && (e is java.io.IOException && e !is SSLException ||
                    e is Failure && (e.status == 429 || e.status in 500..599))) {
                val retry = (e as? Failure)?.retrySeconds?.coerceIn(0, 86400) ?: 0
                val wait = maxOf(1000L shl failures++, retry * 1000) + Random.nextLong(500)
                recovery = scope.launch { delay(wait); if (active) refresh(month) }
            }
            throw e
        }
    }
    private suspend fun load(client: Api, month: YearMonth, opening: String? = null) {
        val owner = checkNotNull(current.user)
        if (!verified) {
            if (withContext(io) { client.identity() } != owner) throw Failure(401)
            verified = true
        }
        val link = opening ?: activeLink
        val selected = current.revision?.book?.scope
        val result = withContext(io) { client.read(month, selected) }
        // Resolve against the live UUID selection, never retain a deleted numeric ID.
        val membership = if (link == null) null else try {
            withContext(io) { client.resolveLink(link) }
        } catch (e: Failure) {
            if (e.status != 404 || opening != null) throw e
            LinkedRows(emptySet(), current.filter.linked?.size ?: 1)
        }
        val timestamp = now()
        if (vault != null) withContext(io) {
            storage.withLock {
                ensureActive()
                try {
                    vault.replace(Saved(1, client.base.toString(), owner, checkNotNull(client.token), timestamp, result.book.snapshot))
                } catch (_: Exception) { runCatching { vault.clear() } }
            }
        }
        failures = 0
        period = month
        val nextFilter = when {
            opening != null -> {
                activeLink = opening
                LedgerFilter(linked = membership)
            }
            link != null && link == activeLink -> current.filter.copy(linked = membership)
            else -> current.filter
        }
        current = current.copy(review = null, revision = result, stale = false, savedAt = timestamp, filter = nextFilter)
    }
    private fun review(block: (Api) -> Review) = launch { client ->
        val result = withContext(io) { block(client) }
        current = current.copy(review = result, outcome = null)
    }
    fun analyze(account: Long?) {
        val revision = current.revision ?: return
        launch {
            val report = withContext(io) { Kernel.project(revision.book.snapshot, period, account) }
            current = current.copy(revision = revision.copy(book = report))
        }
    }
    fun explain(book: Book) = review { Kernel.explain(book) }
    fun plan(book: Book, category: Category, months: Int) = review { Kernel.distribute(book, category, months) }
    fun annual() {
        val book = current.revision?.book ?: return
        review { Kernel.annual(book) }
    }
    fun export(store: (ByteArray) -> Unit) {
        val generation = current.session
        scope.launch {
            task?.join()
            if (generation == current.session && !current.stale) launch { client ->
                val bytes = withContext(io) { client.workbook() }
                withContext(io) { store(bytes) }
                current = current.copy(outcome = Outcome(exported = true))
            }
        }
    }
    fun candidates() {
        val book = current.revision?.book ?: return
        launch { client ->
            val pairs = withContext(io) { client.candidates().takeIf { it.matches(book) } }
            current = if (pairs == null) current.copy(error = Problem.CHANGED, stale = true)
                else current.copy(review = pairs, outcome = null)
        }
    }
    fun reconciliation(account: Account) = review { client -> Reconciliation(account, client.receipts(account.id)) }
    fun hidden() = review { it.hidden() }
    fun connectors() = review { it.connectors() }
    fun preview(account: Account, range: Window) = review { it.preview(account, range) }
    fun purchases(id: Long) = review { it.purchases(id) }
    fun split(tx: Tx, parts: List<Part>, original: Revision) {
        if (current.busy) return
        val generation = current.session
        scope.launch {
            val valid = parts.isEmpty() || withContext(io) { Kernel.validSplit(tx.amount, parts) }
            if (generation != current.session) return@launch
            if (!valid) { current = current.copy(error = Problem.INVALID); return@launch }
            save(Write("transactions/${tx.id}/splits", kotlinx.serialization.json.buildJsonObject {
                put("parts", wire.encodeToJsonElement(parts))
            }, "PUT"), original)
        }
    }
    fun createLink(ids: Set<Long>) {
        val book = current.revision?.book ?: return
        if (!current.stale && ids.all { it in book.transactions }) review { it.createLink(ids) }
    }
    fun openLink(input: String) {
        if (current.user == null || current.stale) return
        launch { client ->
            val canonical = client.base.transactionLink(client.base.linkKey(input))
            load(client, period, opening = canonical)
        }
    }
    fun rules() = review { it.rules() }
    fun previewDraft(origin: RuleSet, proposed: RuleSet, index: Int) = review {
        DraftPreview(origin, proposed, index, it.predictions(proposed))
    }
    fun predict(set: RuleSet) = review { it.predictions(set) }
    fun recurring() = review { it.recurring() }
    fun workbook(read: () -> WorkbookFile) {
        val generation = current.session
        scope.launch {
            task?.join()
            if (generation == current.session && !current.stale) launch { client ->
                val file = withContext(io) {
                    try { read() } catch (_: java.io.IOException) { throw InvalidWorkbook() }
                    catch (_: SecurityException) { throw InvalidWorkbook() }
                }
                // Returning to the owning coroutine before upload checks for logout during file IO.
                val reviewed = withContext(io) { client.previewWorkbook(file) }
                current = current.copy(review = reviewed, outcome = null)
            }
        }
    }
    fun updateStatement(draft: StatementDraft) {
        if (!current.busy && (current.review as? StatementDraft)?.reviewed === draft.reviewed) {
            current = current.copy(review = draft)
        }
    }
    fun recheck(draft: StatementDraft) {
        if (current.review !== draft || current.stale) return
        launch { client ->
            val updated = withContext(io) { client.recheck(draft.rows()) }
            current = current.copy(review = StatementDraft(updated), error = null)
        }
    }
    fun statement(account: Long, readText: () -> String) {
        val generation = current.session
        scope.launch {
            task?.join()
            if (generation == current.session && !current.stale) launch { client ->
                val text = withContext(io) {
                    try { readText() } catch (_: java.io.IOException) { throw InvalidStatement() }
                    catch (_: SecurityException) { throw InvalidStatement() }
                }
                val preview = withContext(io) { client.statement(text, account) }
                current = current.copy(review = StatementDraft(preview), outcome = null)
            }
        }
    }
    fun dismissReview() { current = current.copy(review = null, outcome = null) }
    fun save(write: Write, original: Revision) {
        if (current.stale || current.busy) return
        val latest = current.revision ?: return
        launch { client ->
            if (latest.owner !== original.owner || (latest !== original && withContext(io) { latest.book.snapshot != original.book.snapshot })) {
                current = current.copy(error = Problem.CHANGED); return@launch
            }
            val reconciliation = current.review as? Reconciliation
            if (write.path.endsWith("/reconcile")) {
                if (reconciliation == null || write.path != "accounts/${reconciliation.account.id}/reconcile" ||
                    withContext(io) { client.receipts(reconciliation.account.id) } != reconciliation.history) {
                    current = current.copy(error = Problem.CHANGED, review = null)
                    return@launch
                }
            }
            var acknowledged = false
            try {
                val ack = withContext(io) { client.write(write) }
                acknowledged = true
                load(client, period)
                if (write.path == "accounts" || write.path.matches(Regex("accounts/[0-9]+"))) {
                    val id = if (write.path == "accounts") ack.text("id").toLong() else write.path.substringAfter('/').toLong()
                    write.verifyAccount(id, checkNotNull(current.revision).book)
                }
                if (write.path == "budgets" || write.path == "budgets/bulk") {
                    val refreshed = checkNotNull(current.revision).book
                    withContext(io) { write.verifyBudget(refreshed.snapshot) }
                }
                if (write.createsTransfer) {
                    val refreshed = checkNotNull(current.revision).book
                    withContext(io) { write.verifyTransfer(refreshed, ack.text("transfer_id")) }
                }
                if (write.path == "transactions" && write.method == "POST") {
                    val id = ack.text("id").toLong()
                    check(id in current.revision!!.book.transactions)
                }
                val outcome = when (write.path) {
                    "import/commit" -> Outcome(inserted = ack.text("inserted").toInt(), skipped = ack.text("skipped").toInt(),
                        merged = ack.text("transfersMerged").toInt(), suggested = ack.text("transfersSuggested").toInt())
                    "rules/apply" -> Outcome(updated = ack.text("updated").toInt())
                    else -> if (write.path.endsWith("/sync")) Outcome(status = ack.text("status"),
                        inserted = ack["inserted"]?.toString()?.toIntOrNull(), skipped = ack["skipped"]?.toString()?.toIntOrNull()) else null
                }
                val processed = if (reconciliation != null && write.path.endsWith("/reconcile")) {
                    val refreshed = checkNotNull(current.revision).book
                    withContext(io) {
                        reconciliation.verify(write, ack.text("delta").toLong(), refreshed, client.receipts(reconciliation.account.id))
                    }
                } else when (write.path) {
                    "transfers/detect" -> {
                        val refreshed = checkNotNull(current.revision).book
                        withContext(io) { wire.decodeFromJsonElement<Detection>(ack).also { it.verify(refreshed) } }
                    }
                    "recurring/process" -> withContext(io) { wire.decodeFromJsonElement<Schedules>(ack) }
                    "import/workbook/commit" -> withContext(io) { wire.decodeFromJsonElement<WorkbookResult>(ack) }
                    else -> null
                }
                current = current.copy(receipt = current.receipt + 1, review = processed, outcome = outcome)
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (e is Failure && (e.status == 401 || (!acknowledged && e.status in 400..499))) throw e
                current = current.copy(review = null, stale = true, receipt = current.receipt + 1,
                    error = if (acknowledged) Problem.SAVED else Problem.UNKNOWN)
            }
        }
    }
    private fun launch(action: suspend (Api) -> Unit) {
        val client = api ?: return
        if (current.user != null && expired()) { logout(Problem.EXPIRED); return }
        if (current.busy) return
        stopPoll()
        recovery?.cancel()
        current = current.copy(busy = true, error = null)
        task = scope.launch request@{
            try { action(client) }
            catch (e: CancellationException) { throw e }
            catch (e: LinkageError) { current = current.copy(error = Problem.PROTOCOL, stale = true) }
            catch (e: Exception) {
                ensureActive()
                if (e is Failure && e.status == 401 && current.user != null) { logout(Problem.EXPIRED); return@request }
                val rejected = e is InvalidStatement || e is InvalidLink || e is InvalidWorkbook || (e is Failure && e.status in 400..499 && current.revision != null)
                current = current.copy(error = problem(e), stale = current.stale || (current.user != null && !rejected))
            } finally {
                if (isActive && api === client) {
                    current = current.copy(busy = false)
                    if (active && !current.stale) watch(client)
                }
            }
        }
    }
    private fun watch(client: Api) {
        var cursor = current.revision?.cursor?.takeIf { it.isNotBlank() } ?: return
        current = current.copy(watching = true)
        watcher = scope.launch {
            var wait = 1000L
            while (isActive) {
                try {
                    val change = withContext(io) { client.poll(cursor) }
                    if (change.refresh) { refresh(); break }
                    cursor = change.cursor
                    wait = 1000L
                    delay(300)
                } catch (e: CancellationException) { throw e }
                catch (e: Exception) {
                    ensureActive()
                    if (e is Failure && e.status == 401) { logout(Problem.EXPIRED); break }
                    current = current.copy(watching = false)
                    if (e is Failure && e.status == 404) break
                    current = current.copy(stale = true, error = problem(e))
                    val retry = (e as? Failure)?.retrySeconds?.coerceIn(0, 86400) ?: 0
                    delay(maxOf(retry * 1000, wait) + Random.nextLong(500))
                    wait = minOf(wait * 2, 60000L)
                    if (current.stale) { refresh(); break }
                }
            }
        }
    }
}
