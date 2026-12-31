package io.monori.app

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

class PrivateVault(private val context: Context) : Vault {
    private val file by lazy { AtomicFile(File(context.noBackupFilesDir, "session.v1")) }
    private val alias = "io.monori.app.session.v1"
    private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    private fun key() = store().getKey(alias, null) as SecretKey?
    private fun create(): SecretKey {
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).setKeySize(256).build()
        return KeyGenerator.getInstance("AES", "AndroidKeyStore").apply { init(spec) }.generateKey()
    }
    override fun read(): Saved? {
        val bytes = try { file.readFully() } catch (_: java.io.FileNotFoundException) { return null }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, checkNotNull(key()), GCMParameterSpec(128, bytes, 0, 12))
        return wire.decodeFromString<Saved>(cipher.doFinal(bytes, 12, bytes.size - 12).decodeToString())
    }
    override fun replace(saved: Saved) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key() ?: create())
        check(cipher.iv.size == 12)
        val sealed = cipher.doFinal(wire.encodeToString(saved).encodeToByteArray())
        val stream = file.startWrite()
        try {
            stream.write(cipher.iv); stream.write(sealed)
            file.finishWrite(stream)
        } catch (e: Exception) {
            file.failWrite(stream); throw e
        }
    }
    override fun clear() {
        file.delete()
        store().deleteEntry(alias)
    }
}
