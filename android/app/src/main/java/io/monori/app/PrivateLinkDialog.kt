package io.monori.app

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.os.Build
import android.os.PersistableBundle
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource as tr
import androidx.compose.ui.text.input.KeyboardType

@Composable fun LinkInput(session: Session, book: Book, linked: LinkedRows?) {
    var expanded by remember(linked) { mutableStateOf(false) }
    var input by remember(linked) { mutableStateOf("") }
    if (linked != null) {
        val visible = remember(book, linked) { linked.ids.count { it in book.transactions } }
        Text(tr(R.string.link_visible) + ": $visible / ${linked.size}")
        TextButton({ session.filter(LedgerFilter()) }) { Text(tr(R.string.show_full)) }
    }
    TextButton({ expanded = !expanded; input = "" }) { Text(tr(R.string.private_link)) }
    if (expanded) {
        Field(R.string.private_link, input, KeyboardType.Uri) { input = it }
        Button({ session.openLink(input) }, enabled = input.isNotBlank()) { Text(tr(R.string.link_open)) }
    }
}

@Composable fun LinkResult(link: PrivateLink) {
    val context = LocalContext.current
    var copied by remember(link) { mutableStateOf(false) }
    Text(tr(R.string.link_hint))
    Button({
        val clip = ClipData.newPlainText("Monori", link.url)
        if (Build.VERSION.SDK_INT >= 33) {
            clip.description.extras = PersistableBundle().apply { putBoolean("android.content.extra.IS_SENSITIVE", true) }
        }
        (context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager).setPrimaryClip(clip)
        copied = true
    }) { Text(tr(if (copied) R.string.link_copied else R.string.link_copy)) }
}
