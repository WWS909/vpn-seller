package cfd.furai.authsample

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/** One instance per app process, including all Activities and the VPN service. */
class FuraiAuth(
    private val api: MobileApi,
    private val store: CredentialStore,
    private val clock: Clock,
    private val policy: EndpointPolicy,
) {
    private val mutex = Mutex()
    private var access: String? = null
    private var accessUntil = 0L
    private var refreshNotBefore = 0L
    private var startNotBefore = 0L
    private var pending: Pending? = null

    private class Pending(
        val id: String, val verifier: String, val prompt: LoginPrompt,
        var expiresAt: Long, var nextCheckAt: Long,
    )

    /** Remaining time survives a rotation / return from Telegram, never process death. */
    suspend fun loginPrompt(): LoginPrompt? = mutex.withLock {
        val attempt = pending ?: return@withLock null
        val now = clock.elapsedMs()
        if (now >= attempt.expiresAt) {
            pending = null
            return@withLock null
        }
        LoginPrompt(attempt.prompt.telegramUrl, attempt.prompt.verificationCode,
            secondsUntil(attempt.expiresAt), if (now < attempt.nextCheckAt) secondsUntil(attempt.nextCheckAt) else 0)
    }

    suspend fun hasSession(): Boolean = mutex.withLock {
        withContext(Dispatchers.IO) {
            val current = store.read() ?: return@withContext false
            if (current.expiresAt > clock.epochSeconds()) return@withContext true
            clearLocal()
            false
        }
    }

    suspend fun beginLogin(deviceName: String): LoginPrompt = mutex.withLock {
        withContext(NonCancellable + Dispatchers.IO) {
            if (clock.elapsedMs() < startNotBefore) throw RateLimited(secondsUntil(startNotBefore))
            check(store.read() == null) { "Sign out before changing accounts" }
            pending = null
            val verifier = Pkce.verifier()
            val body = JSONObject().put("code_challenge", Pkce.challenge(verifier))
                .put("code_challenge_method", "S256").put("installation_id", store.installationId())
                .put("device_name", deviceName.take(64))
            val reply = api.request("POST", "/api/mobile/auth/start", body)
            if (reply.status == 429) {
                startNotBefore = clock.elapsedMs() + reply.retryAfterSeconds * 1000L
                throw RateLimited(reply.retryAfterSeconds)
            }
            if (reply.status != 200) throw ApiFailure(reply.status)
            try {
                val json = reply.json()
                val id = json.getString("login_id")
                val code = json.getString("verification_code")
                require(Regex("[0-9]{4}[ -]?[0-9]{4}").matches(code))
                val lifetime = json.getInt("expires_in").also { require(it in 1..600) }
                val interval = json.getInt("interval").also { require(it in 1..30) }
                val prompt = LoginPrompt(policy.telegram(json.getString("telegram_url"), id), code, lifetime, interval)
                pending = Pending(id, verifier, prompt, clock.elapsedMs() + lifetime * 1000L,
                    clock.elapsedMs() + interval * 1000L)
                prompt
            } catch (_: Exception) {
                throw ProtocolFailure()
            }
        }
    }

    /** Manual check or foreground return from Telegram. A 202 is safe to poll again. */
    suspend fun checkLogin(): LoginCheck = mutex.withLock {
        withContext(NonCancellable + Dispatchers.IO) {
            val attempt = pending ?: throw LoginExpired()
            val now = clock.elapsedMs()
            if (now >= attempt.expiresAt) {
                pending = null
                throw LoginExpired()
            }
            if (now < attempt.nextCheckAt) return@withContext LoginCheck.Pending(secondsUntil(attempt.nextCheckAt))
            val reply = try {
                api.request("POST", "/api/mobile/auth/exchange", proof(attempt))
            } catch (offline: Offline) {
                throw offline // preflight only, no HTTP request was made
            } catch (_: Exception) {
                // The server may already have consumed the challenge. Never repeat this exchange.
                pending = null
                throw LoginOutcomeUnknown()
            }
            when (reply.status) {
                202 -> {
                    val interval = try {
                        val body = reply.json()
                        if (body.has("expires_in")) {
                            val remaining = body.getInt("expires_in").coerceIn(0, 600)
                            attempt.expiresAt = minOf(attempt.expiresAt, clock.elapsedMs() + remaining * 1000L)
                        }
                        body.getInt("interval").coerceIn(1, 30)
                    } catch (_: Exception) { pending = null; throw ProtocolFailure() }
                    attempt.nextCheckAt = clock.elapsedMs() + interval * 1000L
                    LoginCheck.Pending(interval)
                }
                429 -> {
                    attempt.nextCheckAt = clock.elapsedMs() + reply.retryAfterSeconds * 1000L
                    LoginCheck.Pending(reply.retryAfterSeconds)
                }
                200 -> {
                    pending = null
                    try { accept(TokenPair(reply.json())) }
                    catch (_: Exception) { clearLocal(); throw LoginOutcomeUnknown() }
                    LoginCheck.SignedIn
                }
                409 -> {
                    // Server guarantees the grant is still unconsumed. Free a session first.
                    attempt.nextCheckAt = clock.elapsedMs() + 3000
                    throw SessionLimitReached()
                }
                401, 403, 410 -> { pending = null; throw LoginExpired() }
                else -> { pending = null; throw LoginOutcomeUnknown() }
            }
        }
    }

    suspend fun cancelLogin() = mutex.withLock {
        withContext(NonCancellable + Dispatchers.IO) {
            val attempt = pending
            pending = null
            if (attempt != null) {
                val reply = api.request("POST", "/api/mobile/auth/cancel", proof(attempt))
                if (reply.status !in setOf(200, 401, 410)) throw ApiFailure(reply.status)
            }
        }
    }

    suspend fun profile(): JSONObject = authorizedRequest("GET", "/api/mobile/me").json()

    /** Pass to the VPN core's validator, then atomically replace a config only on valid success. */
    suspend fun subscription(): String = authorizedRequest("GET", "/api/mobile/subscription").body

    suspend fun sessions(): JSONArray = authorizedRequest("GET", "/api/mobile/sessions").json().getJSONArray("sessions")

    suspend fun revokeSession(id: String) {
        require(Regex("[0-9a-f]{32}").matches(id))
        authorizedRequest("DELETE", "/api/mobile/sessions/$id") { reply ->
            if (!reply.json().optBoolean("ok")) throw ProtocolFailure()
            if (store.read()?.sessionId == id) clearLocal()
        }
    }

    suspend fun revokeAllSessions() {
        authorizedRequest("DELETE", "/api/mobile/sessions") { reply ->
            if (!reply.json().optBoolean("ok")) throw ProtocolFailure()
            pending = null
            clearLocal()
        }
    }

    // Keep self-revocation and local cleanup in the same non-cancellable critical
    // section. A new Activity must never refresh a session just revoked here.
    private suspend fun authorizedRequest(
        method: String, path: String, onSuccess: (ApiReply) -> Unit = {},
    ): ApiReply = mutex.withLock {
        // Complete any one-use refresh and persist its successor even if the screen is destroyed.
        withContext(NonCancellable + Dispatchers.IO) {
            val token = validAccess()
            var result = api.request(method, path, access = token)
            if (result.status == 401) {
                access = null
                // GET is read-only; DELETE session is idempotent. Neither consumes a login grant.
                result = api.request(method, path, access = validAccess())
            }
            when (result.status) {
                200 -> result.also(onSuccess)
                401, 403 -> { clearLocal(); throw ReauthenticationRequired() }
                429 -> throw RateLimited(result.retryAfterSeconds)
                else -> throw ApiFailure(result.status, result.retryAfterSeconds)
            }
        }
    }

    /** Refresh credential can revoke even when the short access token has expired. */
    suspend fun logout(): LogoutResult = mutex.withLock {
        withContext(NonCancellable + Dispatchers.IO) {
            val credential = store.read()
            pending = null
            try {
                if (credential != null) {
                    val reply = api.request("POST", "/api/mobile/auth/logout",
                        JSONObject().put("refresh_token", credential.token))
                    if (reply.status != 200) throw ApiFailure(reply.status)
                }
                if (credential == null) LogoutResult.ALREADY_SIGNED_OUT else LogoutResult.REVOKED
            } finally {
                // If offline, tell the user server revocation is unconfirmed. Telegram can revoke it.
                clearLocal()
            }
        }
    }

    private suspend fun validAccess(): String {
        access?.let { if (clock.elapsedMs() + 30_000 < accessUntil) return it }
        if (clock.elapsedMs() < refreshNotBefore) throw RateLimited(secondsUntil(refreshNotBefore))
        val old = store.read() ?: throw ReauthenticationRequired()
        if (old.expiresAt <= clock.epochSeconds()) {
            clearLocal()
            throw ReauthenticationRequired()
        }
        val reply = try {
            api.request("POST", "/api/mobile/auth/refresh", JSONObject().put("refresh_token", old.token))
        } catch (offline: Offline) {
            throw offline // no request left this phone; the credential is still unused
        } catch (_: Exception) {
            clearLocal()
            throw ReauthenticationRequired() // server outcome unknown; reusing old refresh would revoke family
        }
        if (reply.status == 429) {
            refreshNotBefore = clock.elapsedMs() + reply.retryAfterSeconds * 1000L
            throw RateLimited(reply.retryAfterSeconds) // documented pre-consumption rejection
        }
        if (reply.status != 200) {
            clearLocal()
            throw ReauthenticationRequired()
        }
        try { accept(TokenPair(reply.json())) }
        catch (_: Exception) { clearLocal(); throw ReauthenticationRequired() }
        return access ?: throw ReauthenticationRequired()
    }

    private fun accept(pair: TokenPair) {
        // Durable atomic successor write precedes publishing the access token to other requests.
        store.write(RefreshCredential(pair.refresh, pair.sessionId, clock.epochSeconds() + pair.refreshLifetime))
        access = pair.access
        accessUntil = clock.elapsedMs() + pair.lifetime * 1000
        refreshNotBefore = 0
    }

    private fun clearLocal() {
        access = null
        accessUntil = 0
        refreshNotBefore = 0
        store.clear()
    }

    private fun proof(attempt: Pending) = JSONObject().put("login_id", attempt.id).put("code_verifier", attempt.verifier)
    private fun secondsUntil(at: Long) = ((at - clock.elapsedMs() + 999) / 1000).coerceAtLeast(1).toInt()
}
