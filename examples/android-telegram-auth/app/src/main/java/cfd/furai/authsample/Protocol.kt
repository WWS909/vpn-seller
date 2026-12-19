package cfd.furai.authsample

import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import okhttp3.HttpUrl
import okhttp3.HttpUrl.Companion.toHttpUrl
import org.json.JSONObject

/** PKCE S256, RFC 7636. This Telegram protocol is not an OAuth authorization server. */
object Pkce {
    fun verifier(): String = ByteArray(32).also(SecureRandom()::nextBytes).let(::base64Url)

    fun challenge(verifier: String): String {
        require(Regex("[A-Za-z0-9._~-]{43,128}").matches(verifier))
        return base64Url(MessageDigest.getInstance("SHA-256").digest(verifier.toByteArray(Charsets.US_ASCII)))
    }

    private fun base64Url(bytes: ByteArray) = Base64.getUrlEncoder().withoutPadding().encodeToString(bytes)
}

/** All authenticated requests use this fixed, operator-controlled origin. */
class EndpointPolicy(origin: String) {
    private val base = origin.toHttpUrl().also {
        require(it.scheme == "https" && it.username.isEmpty() && it.password.isEmpty())
        require(it.encodedPath == "/" && it.query == null && it.fragment == null)
    }

    fun api(path: String): HttpUrl {
        require(path.startsWith("/api/mobile/") && !path.contains(".."))
        require(!path.contains('%') && !path.contains('?') && !path.contains('#'))
        require(Regex("/[A-Za-z0-9_/-]+").matches(path))
        return base.newBuilder().encodedPath(path).build()
    }

    fun telegram(url: String, loginId: String): String {
        val link = url.toHttpUrl()
        require(Regex("[A-Za-z0-9_-]{32}").matches(loginId))
        require(link.scheme == "https" && link.host == "t.me" && link.port == 443)
        require(link.username.isEmpty() && link.password.isEmpty() && link.fragment == null)
        require(Regex("/[A-Za-z0-9_]{5,32}").matches(link.encodedPath))
        require(link.querySize == 1 && link.queryParameter("start") == "furai_$loginId")
        return link.toString()
    }
}

interface Clock {
    fun elapsedMs(): Long
    fun epochSeconds(): Long
}

interface CredentialStore {
    fun installationId(): String
    fun read(): RefreshCredential?
    fun write(value: RefreshCredential)
    fun clear()
}

// Regular classes, with redacted toString: no accidental data-class token dumps.
class RefreshCredential(val token: String, val sessionId: String, val expiresAt: Long) {
    override fun toString() = "RefreshCredential([redacted])"
}

internal class TokenPair(json: JSONObject) {
    val access = json.getString("access_token")
    val refresh = json.getString("refresh_token")
    val sessionId = json.getString("session_id")
    val lifetime = json.getLong("expires_in")
    val refreshLifetime = json.getLong("refresh_expires_in")
    init {
        require(json.getString("token_type") == "Bearer")
        require(Regex("fma_[A-Za-z0-9_-]{43}").matches(access))
        require(Regex("fmr_[A-Za-z0-9_-]{43}").matches(refresh))
        require(Regex("[0-9a-f]{32}").matches(sessionId))
        require(lifetime in 1..3600 && refreshLifetime in 1..(31L * 86400))
    }
    override fun toString() = "TokenPair([redacted])"
}

/** Safe to display. The verifier is not exposed to Activity, Intent, logs or saved state. */
class LoginPrompt(
    val telegramUrl: String, val verificationCode: String, val expiresIn: Int,
    val nextCheckIn: Int = 0,
) {
    override fun toString() = "LoginPrompt([redacted])"
}

sealed interface LoginCheck {
    data class Pending(val retryInSeconds: Int) : LoginCheck
    data object SignedIn : LoginCheck
}

class ReauthenticationRequired : Exception("Требуется новый вход через Telegram")
class LoginExpired : Exception("Запрос входа закрыт. Начните новый вход")
class LoginOutcomeUnknown : Exception("Ответ входа потерян. Начните новый вход через Telegram")
class SessionLimitReached : Exception("Достигнут лимит активных сессий")
class Offline : Exception("No network connection")
enum class LogoutResult { REVOKED, ALREADY_SIGNED_OUT }
class RateLimited(val retryInSeconds: Int) : Exception("Слишком частые запросы")
class ApiFailure(val status: Int, val retryInSeconds: Int = 0) : Exception("API вернул HTTP $status")
class ProtocolFailure : Exception("Некорректный ответ сервера")
