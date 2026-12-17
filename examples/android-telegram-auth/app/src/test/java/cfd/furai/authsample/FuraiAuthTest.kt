package cfd.furai.authsample

import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class FuraiAuthTest {
    private class FakeClock : Clock {
        var time = 10_000L
        override fun elapsedMs() = time
        override fun epochSeconds() = 1_700_000_000L + time / 1000
    }
    private class MemoryStore : CredentialStore {
        var saved: RefreshCredential? = null
        var failWrite = false
        override fun installationId() = "7977eb8b-aa74-4b21-bc1d-4de4aa719297"
        override fun read() = saved
        override fun write(value: RefreshCredential) {
            if (failWrite) throw IOException("Storage unavailable")
            saved = value
        }
        override fun clear() { saved = null }
    }
    private class Call(val method: String, val path: String, val json: JSONObject?, val access: String?)
    private class FakeApi : MobileApi {
        val calls = mutableListOf<Call>()
        var respond: suspend (Call) -> ApiReply = { error("Unexpected request") }
        override suspend fun request(method: String, path: String, json: JSONObject?, access: String?): ApiReply {
            val call = Call(method, path, json, access)
            calls += call
            return respond(call)
        }
    }
    private class Fixture {
        val clock = FakeClock()
        val store = MemoryStore()
        val api = FakeApi()
        val auth = FuraiAuth(api, store, clock, EndpointPolicy("https://furai.cfd/"))
        fun loggedIn() {
            store.saved = RefreshCredential("fmr_" + "A".repeat(43), "a".repeat(32), clock.epochSeconds() + 3600)
        }
    }

    private fun start() = ApiReply(200, JSONObject().put("login_id", "a".repeat(32))
        .put("telegram_url", "https://t.me/shop_test_bot?start=furai_" + "a".repeat(32))
        .put("verification_code", "1234 5678").put("expires_in", 300).put("interval", 3).toString())
    private fun pair() = ApiReply(200, JSONObject().put("token_type", "Bearer")
        .put("access_token", "fma_" + "B".repeat(43)).put("refresh_token", "fmr_" + "C".repeat(43))
        .put("session_id", "a".repeat(32)).put("expires_in", 900).put("refresh_expires_in", 3600).toString())
    private fun profile() = ApiReply(200, "{\"first_name\":\"Test\",\"loyalty\":{}}")

    @Test fun verifierIsSentOnlyToExchangeAndSuccessfulGrantIsNotReplayed() = runBlocking {
        val f = Fixture()
        f.api.respond = { if (it.path.endsWith("/start")) start() else pair() }
        val prompt = f.auth.beginLogin("FURAI Android")
        val startBody = f.api.calls.single().json!!
        assertFalse(startBody.has("code_verifier"))
        assertEquals("S256", startBody.getString("code_challenge_method"))
        f.clock.time += 3000
        assertEquals(LoginCheck.SignedIn, f.auth.checkLogin())
        val verifier = f.api.calls.last().json!!.getString("code_verifier")
        assertEquals(Pkce.challenge(verifier), startBody.getString("code_challenge"))
        assertFalse(prompt.telegramUrl.contains(verifier))
        try { f.auth.checkLogin(); fail("Consumed login must be forgotten") } catch (_: LoginExpired) {}
        assertEquals(2, f.api.calls.size)
        assertNotNull(f.store.saved)
    }

    @Test fun pendingAndRateLimitResponsesRespectPollInterval() = runBlocking {
        val f = Fixture()
        f.api.respond = { if (it.path.endsWith("/start")) start() else ApiReply(202, "{\"interval\":3}") }
        f.auth.beginLogin("Phone")
        assertEquals(LoginCheck.Pending(3), f.auth.checkLogin())
        assertEquals(1, f.api.calls.size)
        f.clock.time += 3000
        assertEquals(LoginCheck.Pending(3), f.auth.checkLogin())
        assertEquals(LoginCheck.Pending(3), f.auth.checkLogin())
        assertEquals(2, f.api.calls.size)
        f.clock.time += 3000
        f.api.respond = { ApiReply(429, "{}", 60) }
        assertEquals(LoginCheck.Pending(60), f.auth.checkLogin())
        assertEquals(LoginCheck.Pending(60), f.auth.checkLogin())
        assertEquals(3, f.api.calls.size)
    }

    @Test fun expiredPendingIsNotSentToServer() = runBlocking {
        val f = Fixture()
        f.api.respond = { start() }
        f.auth.beginLogin("Phone")
        f.clock.time += 300_000
        try { f.auth.checkLogin(); fail() } catch (_: LoginExpired) {}
        assertEquals(1, f.api.calls.size)
    }

    @Test fun lostExchangeReplyRequiresNewLoginWithoutReplay() = runBlocking {
        val f = Fixture()
        f.api.respond = { if (it.path.endsWith("/start")) start() else throw IOException("lost response") }
        f.auth.beginLogin("Phone")
        f.clock.time += 3000
        try { f.auth.checkLogin(); fail() } catch (_: LoginOutcomeUnknown) {}
        try { f.auth.checkLogin(); fail() } catch (_: LoginExpired) {}
        assertEquals(2, f.api.calls.size)
    }

    @Test fun sessionCap409KeepsUnconsumedAttemptForExplicitRetry() = runBlocking {
        val f = Fixture()
        f.api.respond = { if (it.path.endsWith("/start")) start() else ApiReply(409, "{}") }
        f.auth.beginLogin("Phone")
        f.clock.time += 3000
        try { f.auth.checkLogin(); fail() } catch (_: SessionLimitReached) {}
        assertNotNull(f.auth.loginPrompt())
        f.clock.time += 3000
        f.api.respond = { pair() }
        assertEquals(LoginCheck.SignedIn, f.auth.checkLogin())
        assertEquals(3, f.api.calls.size)
    }

    @Test fun concurrentProfileReadsPerformOnlyOneRefresh() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = {
            if (it.path.endsWith("/refresh")) { delay(20); pair() } else profile()
        }
        (1..20).map { async(Dispatchers.Default) { f.auth.profile() } }.awaitAll()
        assertEquals(1, f.api.calls.count { it.path.endsWith("/refresh") })
        assertEquals(20, f.api.calls.count { it.path.endsWith("/me") })
        assertTrue(f.api.calls.filter { it.path.endsWith("/me") }.all { it.access == "fma_" + "B".repeat(43) })
        assertEquals("fmr_" + "C".repeat(43), f.store.saved!!.token)
    }

    @Test fun invalidRefreshIsRemovedAndNeverTriedAgain() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { ApiReply(401, "{}") }
        repeat(2) { try { f.auth.profile(); fail() } catch (_: ReauthenticationRequired) {} }
        assertNull(f.store.saved)
        assertEquals(1, f.api.calls.size)
    }

    @Test fun ambiguousRefreshNetworkOutcomeIsNeverRetried() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { throw IOException("Lost response after server commit") }
        repeat(2) { try { f.auth.profile(); fail() } catch (_: ReauthenticationRequired) {} }
        assertNull(f.store.saved)
        assertEquals(1, f.api.calls.size)
    }

    @Test fun failedDurableRotationDoesNotPublishAccessOrReuseOldRefresh() = runBlocking {
        val f = Fixture().apply { loggedIn(); store.failWrite = true }
        f.api.respond = { pair() }
        repeat(2) { try { f.auth.profile(); fail() } catch (_: ReauthenticationRequired) {} }
        assertNull(f.store.saved)
        assertEquals(1, f.api.calls.size)
    }

    @Test fun refresh429KeepsCredentialButEnforcesCooldown() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { ApiReply(429, "{}", 60) }
        repeat(2) { try { f.auth.profile(); fail() } catch (e: RateLimited) { assertEquals(60, e.retryInSeconds) } }
        assertNotNull(f.store.saved)
        assertEquals(1, f.api.calls.size)
        f.clock.time += 60_000
        f.api.respond = { if (it.path.endsWith("/refresh")) pair() else profile() }
        f.auth.profile()
        assertEquals(2, f.api.calls.count { it.path.endsWith("/refresh") })
    }

    @Test fun temporarySubscriptionFailurePreservesSavedSession() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { if (it.path.endsWith("/refresh")) pair() else ApiReply(503, "temporarily unavailable", 300) }
        try { f.auth.subscription(); fail() } catch (e: ApiFailure) { assertEquals(503, e.status) }
        assertEquals("fmr_" + "C".repeat(43), f.store.saved!!.token)
    }

    @Test fun unauthorizedReadRefreshesOnceAndDoesNotLoop() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { if (it.path.endsWith("/refresh")) pair() else ApiReply(401, "{}") }
        try { f.auth.profile(); fail() } catch (_: ReauthenticationRequired) {}
        assertEquals(2, f.api.calls.count { it.path.endsWith("/refresh") })
        assertEquals(2, f.api.calls.count { it.path.endsWith("/me") })
        assertNull(f.store.saved)
    }

    @Test fun offlineLogoutClearsLocalCredentialAndReportsFailure() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { throw IOException("Offline") }
        try { f.auth.logout(); fail() } catch (_: IOException) {}
        assertNull(f.store.saved)
        assertEquals("/api/mobile/auth/logout", f.api.calls.single().path)
    }

    @Test fun logoutWithoutStoredCredentialDoesNotClaimServerRevocation() = runBlocking {
        val f = Fixture()
        assertEquals(LogoutResult.ALREADY_SIGNED_OUT, f.auth.logout())
        assertEquals(0, f.api.calls.size)
    }

    @Test fun revokingCurrentSessionClearsItsLocalCredential() = runBlocking {
        val f = Fixture().apply { loggedIn() }
        f.api.respond = { if (it.path.endsWith("/refresh")) pair() else ApiReply(200, "{\"ok\":true}") }
        f.auth.revokeSession("a".repeat(32))
        assertNull(f.store.saved)
        assertEquals("DELETE", f.api.calls.last().method)
    }
}
