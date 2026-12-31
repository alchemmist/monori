package io.monori.app

import kotlinx.serialization.Serializable
import okhttp3.HttpUrl

private val keyPattern = Regex("(?:[A-Za-z0-9_-]{22}|[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12})")
class InvalidLink : Exception()
class PrivateLink(val url: String) : Review

// A pasted URL is never a request destination. Only extract a validated opaque key
// for the existing authenticated client, including its configured proxy prefix.
fun HttpUrl.transactionLink(key: String): String {
    require(keyPattern.matches(key))
    return newBuilder().removePathSegment(pathSize - 1).addPathSegment("transactions")
        .addQueryParameter("selection", key).build().toString()
}
fun HttpUrl.linkKey(input: String): String {
    val text = input.trim()
    val key = text.substringAfter("?selection=", "").substringBefore('&')
    if (!keyPattern.matches(key)) throw InvalidLink()
    val canonical = transactionLink(key)
    val suffix = text.removePrefix(canonical)
    if (!text.startsWith(canonical) || (suffix.isNotEmpty() && !Regex("&q=%23[0-9]{1,19}").matches(suffix))) throw InvalidLink()
    return key
}

@Serializable data class LinkedRows(val ids: Set<Long>, val size: Int) {
    init { require(size in 1..10000 && ids.size <= size && ids.all { it > 0 }) }
}
