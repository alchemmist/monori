package io.monori.app

import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import java.io.File
import java.security.KeyStore
import java.util.concurrent.Executor
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Opt-in. Both enrollment and each unlock require a hardware-backed authentication operation. */
internal class Unlock(private val activity: MainActivity) {
    private val file = AtomicFile(File(activity.noBackupFilesDir,"unlock.v1"))
    private val alias = "io.monori.app.unlock.v1"
    private fun store() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
    fun exists() = file.baseFile.exists()
    fun available() = BiometricManager.from(activity).canAuthenticate(
        BiometricManager.Authenticators.BIOMETRIC_STRONG
    ) == BiometricManager.BIOMETRIC_SUCCESS

    @Synchronized fun remove() {
        file.delete()
        store().deleteEntry(alias)
    }

    private fun generate(): SecretKey {
        val spec = KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
            .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setUserAuthenticationRequired(true)
            .setInvalidatedByBiometricEnrollment(true)
            .setKeySize(256).build()
        return KeyGenerator.getInstance("AES", "AndroidKeyStore").apply { init(spec) }.generateKey()
    }

    @Synchronized private fun write(bytes: ByteArray, valid: () -> Boolean) {
        check(valid())
        val output=file.startWrite()
        try {
            output.write(bytes)
            file.finishWrite(output)
        } catch(e: Exception) {
            file.failWrite(output)
            throw e
        }
    }

    fun prompt(server: String, token: String?, executor: Executor, valid: () -> Boolean, done: (String?) -> Unit) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        val bytes = if (token == null) file.readFully() else null
        if (bytes != null) {
            cipher.init(Cipher.DECRYPT_MODE,store().getKey(alias,null),GCMParameterSpec(128,bytes,0,12))
        } else {
            cipher.init(Cipher.ENCRYPT_MODE,generate())
            check(cipher.iv.size == 12)
        }
        val ui = ContextCompat.getMainExecutor(activity)
        ui.execute {
            if (!valid() || activity.isDestroyed) return@execute
            val callback = object: BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationError(code: Int, message: CharSequence) = done(null)
                override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                    if (!valid()) return
                    executor.execute {
                        done(runCatching {
                            val unlocked = checkNotNull(result.cryptoObject?.cipher)
                            unlocked.updateAAD(server.encodeToByteArray())
                            if (bytes == null) {
                                write(unlocked.iv + unlocked.doFinal(checkNotNull(token).encodeToByteArray()),valid)
                                token
                            } else unlocked.doFinal(bytes,12,bytes.size-12).decodeToString()
                        }.getOrNull())
                    }
                }
            }
            val info=BiometricPrompt.PromptInfo.Builder().setTitle(if (token==null) "Unlock Monori" else "Enable biometric sign-in")
                .setSubtitle(server).setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG)
                .setNegativeButtonText("Cancel").build()
            BiometricPrompt(activity,ui,callback).authenticate(info,BiometricPrompt.CryptoObject(cipher))
        }
    }
}
