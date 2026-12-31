package io.monori.app

import org.bouncycastle.crypto.params.Ed25519PrivateKeyParameters
import org.bouncycastle.crypto.signers.Ed25519Signer
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.security.SecureRandom

class UpdatesTest {
    private val secret = Ed25519PrivateKeyParameters(SecureRandom())
    private val key = secret.generatePublicKey().encoded
    private val base = "https://github.com/alchemmist/monori/releases/download/v1.0.0/"
    private val manifest = JSONObject("""{
        "schemaVersion":1,"channel":"stable","applicationId":"${BuildConfig.APPLICATION_ID}",
        "versionCode":${BuildConfig.VERSION_CODE + 1},"version":"1.0.0","minSdk":26,"releaseNotes":"test",
        "assets":[{"abi":"arm64-v8a","filename":"Monori-1.0.0-arm64-v8a.apk","url":"${base}Monori-1.0.0-arm64-v8a.apk",
        "size":8000000,"sha256":"${"a".repeat(64)}"}]
    }""")
    private fun sign(data: ByteArray) = Ed25519Signer().run {
        init(true, secret)
        update(data, 0, data.size)
        generateSignature()
    }
    private fun read(raw: ByteArray = manifest.toString().toByteArray(), signature: ByteArray = sign(raw)) =
        signedOffer(raw, signature, key, base, 36, listOf("arm64-v8a"))

    @Test fun acceptsOnlyNewerSignedVersions() {
        assertEquals("1.0.0", read()?.version)
        val original = manifest.toString().toByteArray()
        assertThrows(IllegalArgumentException::class.java) { read(original + 10.toByte(), sign(original)) }
        manifest.put("versionCode", BuildConfig.VERSION_CODE)
        assertNull(read())
        manifest.put("versionCode", BuildConfig.VERSION_CODE - 1)
        assertNull(read())
    }
    @Test fun rejectsWrongIdentityAndChannelEvenWhenSigned() {
        for ((field, value) in mapOf("schemaVersion" to 2,"applicationId" to "other", "channel" to "beta")) {
            val previous = manifest.get(field)
            manifest.put(field, value)
            assertThrows(IllegalArgumentException::class.java) { read() }
            manifest.put(field,previous)
        }
        manifest.getJSONArray("assets").getJSONObject(0).put("url", "https://example.org/Monori-1.0.0-arm64-v8a.apk")
        assertThrows(IllegalArgumentException::class.java) { read() }
    }
}
