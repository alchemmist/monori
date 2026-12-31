package io.monori.app

import android.content.Intent
import android.content.pm.verify.domain.DomainVerificationManager
import androidx.core.net.toUri
import android.os.Build
import android.provider.Settings
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource as tr
import androidx.lifecycle.compose.LifecycleResumeEffect

@Composable fun BrowserLogin(state: State, session: Session) {
    val context = LocalContext.current
    val host = BuildConfig.CALLBACK_HOST
    var allowed by remember { mutableStateOf(Build.VERSION.SDK_INT < 31) }
    LifecycleResumeEffect(host) {
        if (Build.VERSION.SDK_INT >= 31) {
            val links = context.getSystemService(DomainVerificationManager::class.java)
                ?.getDomainVerificationUserState(context.packageName)
            allowed = links?.isLinkHandlingAllowed == true && (links.hostToStateMap[host] ?: 0) != 0
        }
        onPauseOrDispose { }
    }
    when {
        state.server?.toUri()?.host != host -> Text(tr(R.string.sso_host))
        !allowed && Build.VERSION.SDK_INT >= 31 -> {
            Text(tr(R.string.sso_setup))
            Button({
                val pkg = "package:${context.packageName}".toUri()
                runCatching { context.startActivity(Intent(Settings.ACTION_APP_OPEN_BY_DEFAULT_SETTINGS, pkg)) }
                    .onFailure { context.startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, pkg)) }
            }) { Text(tr(R.string.sso_settings)) }
        }
        state.waitingForSso -> {
            Text(tr(R.string.sso_wait))
            TextButton({ session.cancelSso() }) { Text(tr(R.string.cancel)) }
        }
        else -> Button({
            session.beginSso(host) { url ->
                runCatching {
                    // A null session requests a browser Custom Tab without binding to a provider.
                    val tab = Intent(Intent.ACTION_VIEW, url.toUri()).addCategory(Intent.CATEGORY_BROWSABLE)
                    tab.putExtras(android.os.Bundle().apply { putBinder("android.support.customtabs.extra.SESSION", null) })
                    context.startActivity(tab)
                }.isSuccess
            }
        }, enabled = !state.busy) { Text(tr(R.string.sso)) }
    }
}
