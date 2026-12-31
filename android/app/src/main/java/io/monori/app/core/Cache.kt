package io.monori.app

import java.util.Base64
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.jsonObject

// A single authenticated envelope binds server, identity, token and snapshot.
// Local expiry can shorten eligibility, never authorize a server request.
@Serializable class Saved(
    val version: Int, val server: String, val user: User, val bearer: String,
    val savedAt: Long, val snapshot: Snapshot
) {
    fun eligible(now: Long): Boolean = version == 1 && now >= savedAt && now - savedAt < 86400 &&
        expiry(bearer, user) > now && destination(server).toString() == server
}

internal fun expiry(bearer: String, user: User): Long {
    val parts = bearer.split('.')
    require(parts.size == 3)
    val payload = wire.parseToJsonElement(Base64.getUrlDecoder().decode(parts[1]).decodeToString()).jsonObject
    if (payload.text("sub") != user.id.toString()) return 0L
    return payload.text("exp").toLong()
}
interface Vault {
    fun read(): Saved?
    fun replace(saved: Saved)
    fun clear()
}
