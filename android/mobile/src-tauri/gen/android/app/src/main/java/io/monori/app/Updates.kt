package io.monori.app

import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.util.Base64
import androidx.core.content.FileProvider
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.ResponseBody
import org.bouncycastle.crypto.params.Ed25519PublicKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

private const val REPO = "alchemmist/monori"
private const val DOWNLOAD = "https://github.com/$REPO/releases/download/"
private const val MANIFEST = "android-latest.json"
private const val DAY = 86400000L
private class Problem(val reason: String) : Exception()
internal data class Offer(val code: Int, val version: String, val url: String, val size: Long,
                         val hash: String, val notes: String)
private fun JSONArray.objects() = (0 until length()).map { getJSONObject(it) }
private fun JSONObject.number(name: String): Long = get(name).let {
    require(it is Int || it is Long)
    it.toString().toLong()
}

internal fun signedOffer(raw: ByteArray, signature: ByteArray, key: ByteArray,
                         base: String, sdk: Int, abis: List<String>): Offer? {
    require(key.size == 32 && raw.size <= 16384)
    val verifier = Ed25519Signer()
    verifier.init(false, Ed25519PublicKeyParameters(key, 0))
    verifier.update(raw, 0, raw.size)
    require(signature.size == 64 && verifier.verifySignature(signature))
    val m = JSONObject(String(raw, Charsets.UTF_8))
    require(m.number("schemaVersion") == 1L && m.getString("channel") == "stable")
    require(m.getString("applicationId") == BuildConfig.APPLICATION_ID)
    val code = m.number("versionCode")
    require(code in 1L..2100000000L)
    if (code <= BuildConfig.VERSION_CODE) return null
    if (m.number("minSdk") !in 1L..sdk.toLong()) throw Problem("incompatible")
    val assets = m.getJSONArray("assets").objects().associateBy { it.getString("abi") }
    val a = (abis + "universal").firstNotNullOfOrNull { assets[it] }
        ?: throw Problem("incompatible")
    val file = a.getString("filename")
    val version = m.getString("version")
    require(base == "${DOWNLOAD}v$version/")
    require(file == "Monori-$version-${a.getString("abi")}.apk")
    require(file.matches(Regex("[A-Za-z0-9_-][A-Za-z0-9._+-]*\\.apk")) && a.getString("url") == base + file)
    val result = Offer(code.toInt(), m.getString("version"), base + file, a.number("size"),
        a.getString("sha256"), m.getString("releaseNotes").take(3000))
    require(result.hash.matches(Regex("[a-f0-9]{64}")) && result.size in 1..300000000L)
    require(result.version.matches(Regex("[0-9]+\\.[0-9]+\\.[0-9]+")))
    return result
}

@Suppress("DEPRECATION")
internal class Updates(private val activity: MainActivity) {
    private val prefs = activity.getSharedPreferences("updates", 0)
    private val client = OkHttpClient.Builder().followRedirects(false).callTimeout(180, TimeUnit.SECONDS).build()
    private val busy = AtomicBoolean()
    private val apk = File(activity.cacheDir, "updates/Monori.apk")
    init {
        if (prefs.getInt("cachedFor", 0) <= BuildConfig.VERSION_CODE ||
            System.currentTimeMillis() - apk.lastModified() > DAY) apk.delete()
    }
    @Volatile private var offer: Offer? = null
    @Volatile private var progress = -1
    @Volatile private var closed = false
    fun close() { closed = true; client.dispatcher.cancelAll() }

    private fun <T> read(url: String, consume: (ResponseBody) -> T): T {
        var request = Request.Builder().url(url).header("User-Agent", "Monori-Android").build()
        repeat(4) {
            check(!closed)
            client.newCall(request).execute().use { response ->
                if (response.code == 200) return consume(requireNotNull(response.body))
                if (!response.isRedirect) throw Problem(if (response.code in listOf(403,429)) "limit" else "unavailable")
                val next = requireNotNull(request.url.resolve(response.header("Location") ?: ""))
                require(next.isHttps && next.port == 443 && next.host in setOf("release-assets.githubusercontent.com", "objects.githubusercontent.com"))
                request = Request.Builder().url(next).build()
            }
        }
        throw Problem("unavailable")
    }

    private fun bytes(url: String, max: Long) = read(url) { body ->
        val source = body.source()
        require(!source.request(max + 1))
        source.readByteArray()
    }

    private fun discover(): Offer? {
        if (BuildConfig.UPDATE_KEY.isEmpty()) throw Problem("unconfigured")
        val releases = JSONArray(String(bytes("https://api.github.com/repos/$REPO/releases?per_page=100", 4000000), Charsets.UTF_8))
        val candidates = releases.objects().filter { r ->
            !r.getBoolean("draft") && !r.getBoolean("prerelease") &&
                r.getJSONArray("assets").objects().map { it.getString("name") }.containsAll(listOf(MANIFEST, "$MANIFEST.sig"))
        }
        if (candidates.isEmpty()) throw Problem("unavailable")
        var incompatible = false
        val best = candidates.mapNotNull { release ->
            try { candidate(release) } catch (e: Problem) {
                if (e.reason != "incompatible") throw e
                incompatible = true
                null
            }
        }.maxByOrNull { it.code }
        if (best == null && incompatible) throw Problem("incompatible")
        return best
    }

    private fun candidate(release: JSONObject): Offer? {
        val tag = release.getString("tag_name")
        require(tag.matches(Regex("[A-Za-z0-9_-][A-Za-z0-9._+-]*")))
        val base = "$DOWNLOAD$tag/"
        val raw = bytes(base + MANIFEST, 16384)
        val signature = bytes(base + MANIFEST + ".sig", 64)
        return signedOffer(raw, signature, Base64.decode(BuildConfig.UPDATE_KEY, Base64.DEFAULT),
            base, Build.VERSION.SDK_INT, Build.SUPPORTED_ABIS.toList())
    }

    private fun verify(o: Offer) {
        require(apk.length() == o.size)
        val digest = MessageDigest.getInstance("SHA-256")
        apk.inputStream().use { input ->
            val buffer = ByteArray(65536)
            while (true) {
                val n = input.read(buffer)
                if (n < 0) break
                digest.update(buffer, 0, n)
            }
        }
        require(digest.digest().joinToString("") { "%02x".format(it) } == o.hash)
        val pm = activity.packageManager
        val flags = if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES else PackageManager.GET_SIGNATURES
        fun signer(p: PackageInfo) = requireNotNull(if (Build.VERSION.SDK_INT >= 28)
            p.signingInfo?.apkContentsSigners else p.signatures).single()
        val target = requireNotNull(pm.getPackageArchiveInfo(apk.path, flags))
        require(target.packageName == activity.packageName && target.versionName == o.version)
        val code = if (Build.VERSION.SDK_INT >= 28) target.longVersionCode else target.versionCode.toLong()
        require(code == o.code.toLong() && code > BuildConfig.VERSION_CODE)
        require(signer(target) == signer(pm.getPackageInfo(activity.packageName, flags)))
    }

    private fun download(o: Offer) {
        apk.parentFile!!.mkdirs()
        prefs.edit().putInt("cachedFor", o.code).apply()
        progress = 0
        try {
            read(o.url) { body ->
                apk.outputStream().use { out ->
                    val input = body.byteStream()
                    val buffer = ByteArray(65536)
                    var total = 0L
                    while (true) {
                        val n = input.read(buffer)
                        if (n < 0) break
                        total += n
                        require(total <= o.size && !closed)
                        out.write(buffer, 0, n)
                        progress = (total * 100 / o.size).toInt()
                    }
                }
            }
            verify(o)
        } catch (e: Exception) { apk.delete(); throw e }
        finally { progress = -1 }
    }

    fun handle(input: JSONObject): JSONObject {
        val op = input.optString("op")
        val out = JSONObject().put("version", BuildConfig.VERSION_NAME)
            .put("auto", prefs.getBoolean("auto", false)).put("last", prefs.getLong("last",0))
            .put("progress", progress)
        if (op == "status") return out
        if (!busy.compareAndSet(false,true)) return out.put("issue","busy")
        try {
            when (op) {
                "auto" -> prefs.edit().putBoolean("auto", input.getBoolean("enabled")).apply()
                "check", "daily" -> {
                    val now = System.currentTimeMillis()
                    if (op == "daily" && (!out.getBoolean("auto") || now - prefs.getLong("last",0) < DAY)) return out
                    offer = null
                    val next = discover()
                    prefs.edit().putLong("last",now).apply()
                    out.put("last",now)
                    if (next != null) {
                        offer = next
                        out.put("available", next.version).put("size",next.size).put("notes",next.notes)
                    }
                }
                "download", "install" -> {
                    val next = requireNotNull(offer)
                    require(input.getString("version") == next.version)
                    if (op == "download") download(next) else {
                        verify(next)
                        if (!activity.packageManager.canRequestPackageInstalls()) {
                            activity.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${activity.packageName}")))
                            out.put("permission",true)
                        } else {
                            val uri = FileProvider.getUriForFile(activity, "${activity.packageName}.updates", apk)
                            activity.startActivity(Intent(Intent.ACTION_VIEW).setDataAndType(uri,"application/vnd.android.package-archive")
                                .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION))
                        }
                    }
                }
                else -> throw Problem("unavailable")
            }
        } catch (e: Exception) {
            out.put("issue", when(e) { is Problem -> e.reason; is IOException -> "network"; else -> "invalid" })
        } finally { busy.set(false) }
        return out
    }
}
