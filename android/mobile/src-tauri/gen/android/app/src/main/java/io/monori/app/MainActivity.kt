package io.monori.app

import android.content.Intent
import androidx.activity.result.contract.ActivityResultContracts
import android.net.Uri
import android.os.Bundle
import android.view.WindowManager
import android.webkit.WebView
import androidx.activity.enableEdgeToEdge
import androidx.activity.OnBackPressedCallback
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat.Type
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import org.json.JSONObject

class MainActivity : TauriActivity() {
    override val handleBackNavigation = false
    private val session by lazy { MobileSession(this) }

    private var save: ((Uri?) -> Unit)? = null
    private val picker = registerForActivityResult(ActivityResultContracts.CreateDocument(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )) { uri ->
        val result = save
        save = null
        result?.invoke(uri?.takeIf { it.scheme == "content" })
    }
    fun export(result: (Uri?) -> Unit) {
        if (save != null) return result(null)
        save = result
        try { picker.launch("Monori.xlsx") } catch (_: Exception) { save = null; result(null) }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        intent.data = null
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        val content = findViewById<android.view.View>(android.R.id.content)
        ViewCompat.setOnApplyWindowInsetsListener(content) { view, insets ->
            val padding = insets.getInsets(Type.systemBars() or Type.displayCutout() or Type.ime())
            view.setPadding(padding.left, padding.top, padding.right, padding.bottom)
            insets
        }
    }

    override fun onWebViewCreate(webView: WebView) {
        super.onWebViewCreate(webView)
        onBackPressedDispatcher.addCallback(this, object: OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                webView.evaluateJavascript("window.monoriBack?.()") { handled ->
                    if (!isDestroyed && handled != "true") {
                        if (webView.canGoBack()) webView.goBack() else moveTaskToBack(true)
                    }
                }
            }
        })
        webView.isSaveEnabled = false
        webView.settings.allowFileAccess = false
        webView.settings.allowContentAccess = false
        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG)
        if (!WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)) return
        WebViewCompat.addWebMessageListener(webView, "MonoriNative", setOf("https://tauri.localhost")) {
            _, message, _, main, reply ->
            // Chromium can deliver queued messages after configuration changes destroy the owner.
            if (!main || isDestroyed || isFinishing) return@addWebMessageListener
            val input = runCatching { JSONObject(message.data ?: "") }.getOrNull() ?: return@addWebMessageListener
            session.handle(input) { result ->
                runOnUiThread {
                    if (!isDestroyed) reply.postMessage(result.put("id", input.optLong("id")).toString())
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        val callback = intent.dataString.takeIf { intent.action == Intent.ACTION_VIEW }
        intent.data = null
        super.onNewIntent(intent)
        if (callback != null) session.callback(callback)
    }

    override fun onDestroy() {
        session.close()
        super.onDestroy()
    }
}
