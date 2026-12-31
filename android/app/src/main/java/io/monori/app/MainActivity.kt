package io.monori.app

import android.os.Bundle
import android.content.Intent
import androidx.activity.viewModels
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.*
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalWindowInfo
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.text.input.*
import androidx.compose.ui.unit.dp
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.compose.*
import androidx.navigation.compose.*
import kotlinx.serialization.Serializable

class AppModel(app: android.app.Application) : AndroidViewModel(app) {
    val session = Session(viewModelScope, vault = PrivateVault(app))
    internal val editor = DraftSlot<Form>(viewModelScope, session.state)
    override fun onCleared() { editor.clear(); session.dispose() }
}
class MainActivity : ComponentActivity() {
    private val model by viewModels<AppModel>()
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleCallback(intent)
    }
    private fun handleCallback(incoming: Intent) {
        if (incoming.action != Intent.ACTION_VIEW) return
        val raw = incoming.dataString ?: return
        incoming.data = null
        model.session.receiveSso(raw)
    }
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        enableEdgeToEdge()
        handleCallback(intent)
        setContent {
            val session = model.session
            val state by session.state.collectAsStateWithLifecycle()
            LifecycleStartEffect(session) {
                session.foreground(true)
                onStopOrDispose { session.foreground(false) }
            }
            val palette = if (isSystemInDarkTheme()) darkColorScheme(primary = Color(0xffffb59b))
                else lightColorScheme(primary = Color(0xffad3912), background = Color(0xfff8faf9))
            MaterialTheme(colorScheme = palette) {
                Surface(Modifier.fillMaxSize()) {
                    key(state.session) {
                        Column(Modifier.safeDrawingPadding().imePadding()) {
                            if (state.busy) LinearProgressIndicator(Modifier.fillMaxWidth())
                            state.error?.let { Warning(it) }
                            if (state.user == null) Login(state, session)
                            else if (state.revision == null) Settings(state, session)
                            else Home(state, session, state.revision!!, model.editor)
                        }
                    }
                }
            }
        }
    }
}

@Composable fun Warning(problem: Problem) {
    val label = when (problem) {
        Problem.SSO -> R.string.sso_failed
        Problem.CALLBACK -> R.string.sso_host
        Problem.BROWSER -> R.string.sso_browser
        Problem.STATEMENT -> R.string.parse_error
        Problem.LINK -> R.string.link_invalid
        Problem.WORKBOOK -> R.string.workbook_invalid
        Problem.EMAIL -> R.string.email_error
        Problem.WRONG_PASSWORD -> R.string.wrong_password
        Problem.AMOUNT -> R.string.field_amount
        Problem.DATE -> R.string.field_date
        Problem.ACCOUNT -> R.string.field_account
        Problem.CATEGORY -> R.string.field_category
        Problem.ADDRESS -> R.string.address
        Problem.PASSWORD -> R.string.password_error
        Problem.POLICY -> R.string.policy
        Problem.CONFLICT -> R.string.conflict
        Problem.INVALID -> R.string.invalid
        Problem.MISSING -> R.string.missing
        Problem.LIMIT -> R.string.limit
        Problem.TIMEOUT -> R.string.timeout
        Problem.CERTIFICATE -> R.string.certificate
        Problem.NETWORK -> R.string.network
        Problem.PROTOCOL -> R.string.protocol
        Problem.EXPIRED -> R.string.expired
        Problem.SAVED -> R.string.saved
        Problem.UNKNOWN -> R.string.unknown
        Problem.REJECTED -> R.string.rejected
        Problem.CHANGED -> R.string.changed
    }
    Text(tr(label), Modifier.padding(12.dp), color = MaterialTheme.colorScheme.error)
}
@Composable fun Field(label: Int, value: String, keyboard: KeyboardType = KeyboardType.Text, modifier: Modifier = Modifier, change: (String) -> Unit) {
    OutlinedTextField(value, change, modifier.fillMaxWidth(), singleLine = true,
        label = { Text(tr(label)) }, keyboardOptions = KeyboardOptions(keyboardType = keyboard),
        visualTransformation = if (keyboard == KeyboardType.Password) PasswordVisualTransformation() else VisualTransformation.None)
}
@Composable private fun Login(state: State, session: Session) {
    var server by remember { mutableStateOf("https://") }
    var email by remember { mutableStateOf("") }
    var password by remember { mutableStateOf("") }
    Column(Modifier.verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
        Text("Monori", style = MaterialTheme.typography.displaySmall)
        if (state.server == null) {
            Text(tr(R.string.hint))
            Field(R.string.server, server, KeyboardType.Uri) { server = it }
            Button({ session.connect(server) }, enabled = !state.busy) { Text(tr(R.string.connect)) }
        } else {
            Text(state.server)
            if (state.policy?.enabled == true) BrowserLogin(state, session)
            else if (state.policy?.ssoOnly == true) Text(tr(R.string.sso_disabled))
            if (state.policy?.ssoOnly != true && !state.waitingForSso) {
                Field(R.string.email, email, KeyboardType.Email) { email = it }
                Field(R.string.password, password, KeyboardType.Password) { password = it }
                val ready = !state.busy && email.isNotBlank() && password.isNotEmpty()
                Button({ session.login(email, password, false); password = "" }, enabled = ready) { Text(tr(R.string.login)) }
                TextButton({ session.login(email, password, true); password = "" }, enabled = ready && password.length >= 8) { Text(tr(R.string.register)) }
            }
            TextButton({ session.logout() }) { Text(tr(R.string.change)) }
        }
    }
}
@Composable private fun Settings(state: State, session: Session) {
    Column(Modifier.verticalScroll(rememberScrollState()).padding(20.dp)) {
        Text(state.user?.email.orEmpty(), style = MaterialTheme.typography.titleLarge)
        Text(state.server.orEmpty())
        state.savedAt?.let { timestamp ->
            val locale = LocalConfiguration.current.locales[0]
            val formatted = java.time.format.DateTimeFormatter.ofLocalizedDateTime(java.time.format.FormatStyle.MEDIUM)
                .withLocale(locale).withZone(java.time.ZoneId.systemDefault()).format(java.time.Instant.ofEpochSecond(timestamp))
            Text(tr(R.string.last_read) + ": $formatted")
            Text(tr(when {
                state.stale -> R.string.stale
                state.busy -> R.string.sync_busy
                state.watching -> R.string.sync_watching
                else -> R.string.sync_manual
            }))
        }
        Button({ session.refresh() }, enabled = !state.busy) { Text(tr(R.string.refresh)) }
        TextButton({ session.logout() }) { Text(tr(R.string.logout)) }
        state.revision?.let { ToolMenu(session, state, it) }
    }
}
@Serializable object Overview
@Serializable object Ledger
@Serializable object Budget
@Serializable object Accounts
@Serializable object SettingsRoute

enum class Kind { TRANSACTION, ACCOUNT, BUDGET, GROUP, CATEGORY }
data class Editor(val kind: Kind, val id: Long? = null, val account: Long? = null, val category: Long? = null)

@Composable private fun Home(state: State, session: Session, revision: Revision, editor: DraftSlot<Form>) {
    val nav = rememberNavController()
    val back by nav.currentBackStackEntryAsState()
    val routes = listOf(Overview, Ledger, Budget, Accounts)
    val titles = listOf(R.string.overview, R.string.ledger, R.string.budget, R.string.accounts)
    val selected = routes.indexOfFirst { back?.destination?.route == it.javaClass.name }
    fun go(route: Any) = nav.navigate(route) {
        popUpTo(nav.graph.startDestinationId) { saveState = true }
        launchSingleTop = true
        restoreState = true
    }
    val draft by editor.value.collectAsStateWithLifecycle()
    val edit: (Editor) -> Unit = {
        if (it.kind != Kind.TRANSACTION || it.id == null || revision.book.transactions.containsKey(it.id)) editor.open(state, Form(it, revision))
    }
    fun browse(filter: LedgerFilter) {
        session.filter(filter)
        go(Ledger)
    }
    val book = revision.book
    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
        TextButton({ session.refresh() }, enabled = !state.busy) { Text(tr(R.string.refresh)) }
        TextButton({ nav.navigate(SettingsRoute) { launchSingleTop = true } }) { Text(tr(R.string.menu)) }
    }
    if (state.stale) Text(tr(R.string.stale) + " · " + state.savedAt?.let { java.util.Date(it * 1000).toString() }.orEmpty(), color = MaterialTheme.colorScheme.error)
    val wide = LocalWindowInfo.current.containerSize.width >= with(LocalDensity.current) { 720.dp.roundToPx() }
    val glyphs = listOf("◉", "⇅", "▤", "▣")
    Row {
    if (wide) NavigationRail {
        titles.forEachIndexed { index, title ->
            NavigationRailItem(selected == index, { go(routes[index]) },
                icon = { Text(glyphs[index]) }, label = { Text(tr(title)) })
        }
    }
    Scaffold(bottomBar = {
        if (!wide) NavigationBar {
            titles.forEachIndexed { index, title ->
                NavigationBarItem(selected == index, { go(routes[index]) },
                    icon = { Text(glyphs[index]) }, label = { Text(tr(title)) })
            }
        }
    }, floatingActionButton = {
        if (selected >= 0 && !state.stale) ExtendedFloatingActionButton(onClick = {
            edit(Editor(Kind.TRANSACTION, account = if (selected == 1) state.filter.account else book.scope, category = state.filter.category?.takeIf { selected == 1 && it > 0 }))
        }) { Text("+ " + tr(R.string.add)) }
    }) { padding ->
        NavHost(nav, startDestination = Overview, modifier = Modifier.padding(padding)) {
            composable<Overview> { Summary(book, session, edit, ::browse) }
            composable<Ledger> { LedgerPage(revision, session, state.filter, edit) }
            composable<Accounts> { AccountPage(book, edit, session::reconciliation, session::candidates, !state.stale && !state.busy) { browse(LedgerFilter(account = it)) } }
            composable<Budget> { BudgetPage(book, session, state.collapsed, edit) { browse(LedgerFilter(category = it, date = book.period.toString())) } }
            composable<SettingsRoute> { Settings(state, session) }
        }
    }
    }
    state.review?.takeUnless { it is Purchases }?.let { ReviewDialog(it, state, session, revision, ::browse) }
    draft?.takeIf { it === editor.current(state) }?.let { form ->
        EditDialog(form, state, session, { session.dismissReview(); editor.clear() }) { session.save(it, form.original) }
    }
}
