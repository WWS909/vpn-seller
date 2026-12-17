package cfd.furai.authsample

import org.junit.Assert.*
import org.junit.Test

class ProtocolTest {
    @Test fun rfc7636S256Vector() {
        assertEquals("E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
            Pkce.challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"))
    }

    @Test fun generatedVerifierHas256RandomBitsIn43UrlSafeCharacters() {
        val values = (1..32).map { Pkce.verifier() }
        assertEquals(32, values.toSet().size)
        values.forEach { assertTrue(Regex("[A-Za-z0-9_-]{43}").matches(it)) }
    }

    @Test fun invalidVerifierIsRejected() {
        listOf("short", "A".repeat(129), "é".repeat(43), " ".repeat(43)).forEach {
            assertThrows(IllegalArgumentException::class.java) { Pkce.challenge(it) }
        }
    }

    @Test fun onlyConfiguredHttpsOriginCanReceiveBearer() {
        listOf("http://furai.cfd/", "https://user:pass@furai.cfd/", "https://furai.cfd/path",
            "https://furai.cfd/?token=x", "https://furai.cfd/#x").forEach {
            assertThrows(IllegalArgumentException::class.java) { EndpointPolicy(it) }
        }
        val policy = EndpointPolicy("https://furai.cfd/")
        assertEquals("https://furai.cfd/api/mobile/me", policy.api("/api/mobile/me").toString())
        listOf("https://evil.test/api/mobile/me", "/api/mobile/../admin", "/api/mobile/%2e%2e/admin",
            "/api/mobile/me?token=x", "//evil.test/api/mobile/me").forEach {
            assertThrows(IllegalArgumentException::class.java) { policy.api(it) }
        }
    }

    @Test fun telegramHandoffContainsExactlyBoundPublicLoginId() {
        val policy = EndpointPolicy("https://furai.cfd/")
        val id = "a".repeat(32)
        val valid = "https://t.me/Furai_app?start=furai_$id"
        assertEquals(valid, policy.telegram(valid, id))
        listOf(valid.replace("t.me", "t.me.evil.test"), valid.replace("https", "http"),
            "$valid&refresh_token=secret", "$valid#secret", valid.replace("furai_", "wrong_"),
            valid.replace("t.me", "user:pass@t.me"), valid.replace("t.me", "t.me:8443")).forEach {
            assertThrows(IllegalArgumentException::class.java) { policy.telegram(it, id) }
        }
    }

    @Test fun credentialsAndResponseBodiesAreNotStringified() {
        val secret = "fmr_" + "secret".repeat(8)
        assertFalse(RefreshCredential(secret, "session", 100).toString().contains(secret))
        assertFalse(ApiReply(200, secret).toString().contains(secret))
        assertFalse(LoginPrompt("https://t.me/a?start=sensitive", "12345678", 300)
            .toString().contains("sensitive"))
    }
}
