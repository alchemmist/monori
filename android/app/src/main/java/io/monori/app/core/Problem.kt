package io.monori.app

import java.net.SocketTimeoutException
import javax.net.ssl.SSLException

enum class Problem {
    SSO, BROWSER, CALLBACK, STATEMENT, LINK, WORKBOOK, EMAIL, WRONG_PASSWORD, AMOUNT, DATE, CATEGORY, ACCOUNT,
    ADDRESS, PASSWORD, POLICY, CONFLICT, INVALID, MISSING, LIMIT, TIMEOUT, CERTIFICATE,
    NETWORK, PROTOCOL, EXPIRED, SAVED, UNKNOWN, REJECTED, CHANGED
}
fun problem(e: Throwable): Problem = when (e) {
    is InvalidSso -> Problem.SSO
    is WrongRedirect -> Problem.CALLBACK
    is InvalidLink -> Problem.LINK
    is InvalidStatement -> Problem.STATEMENT
    is InvalidWorkbook -> Problem.WORKBOOK
    is Failure -> e.field ?: when (e.status) {
        401 -> Problem.PASSWORD
        403 -> Problem.POLICY
        400 -> Problem.REJECTED
        404 -> Problem.MISSING
        409 -> Problem.CONFLICT
        422 -> Problem.INVALID
        429 -> Problem.LIMIT
        else -> Problem.NETWORK
    }
    is SSLException -> Problem.CERTIFICATE
    is SocketTimeoutException -> Problem.TIMEOUT
    is java.io.IOException -> Problem.NETWORK
    else -> Problem.PROTOCOL
}
