package cfd.furai.authsample

import java.util.Base64
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class AccountTest {
    private fun account(fields: String) = Account(JSONObject("""{"devices":[],$fields}"""))

    @Test fun accessWindowsExpireOnTheirBoundaries() {
        val profile = account(""""active":true,"expires_at":100,"grace_until":110,"tg_only_until":120""")
        assertEquals(1L, profile.daysRemaining(99))
        assertEquals(AccessState.ACTIVE, profile.state(99))
        assertEquals(AccessState.GRACE, profile.state(100))
        assertTrue(profile.canImport(109))
        assertEquals(AccessState.TELEGRAM_ONLY, profile.state(110))
        assertFalse(profile.canImport(110))
        assertEquals(AccessState.EXPIRED, profile.state(120))
    }

    @Test fun restrictionsOverrideThePlan() {
        assertEquals(AccessState.NEW, account(""""active":false""").state(1))
        assertEquals(AccessState.PREPARING, account(""""active":false,"subscription_preparing":true""").state(1))
        assertEquals(AccessState.BLOCKED, account(""""active":true,"blocked":true,"vip":true""").state(1))
        assertEquals(AccessState.TRAFFIC_LIMIT, account(""""active":true,"traffic_blocked":true,"expires_at":10""").state(1))
        assertTrue(account(""""active":true,"vip":true""").canImport(1))
    }

    @Test fun locationVerificationExpires() {
        val loc = LocationInfo(JSONObject("""{"maintenance_from":10,"maintenance_until":20,"vpn_verified_until":30}"""))
        assertEquals(LocationState.MAINTENANCE, loc.state(10))
        assertEquals(LocationState.VERIFIED, loc.state(20))
        assertEquals(LocationState.UNKNOWN, loc.state(30))
    }

    @Test fun onlyKnownSectionsAndValidNames() {
        assertEquals("https://t.me/test_bot?start=mobile_devs", ShopSection.DEVICES.link("test_bot"))
        assertNull(ShopSection.SETUP.link("test_bot?start=x"))
        assertNull(ShopSection.SUPPORT.link("unknown/path"))
    }

    @Test fun subscriptionNoticesAreNotConnections() {
        fun count(value: String) = subscriptionRecords(Base64.getEncoder().encodeToString(value.toByteArray()))
        val notice = "vless://00000000-0000-0000-0000-000000000000@0.0.0.0:1?type=tcp#notice"
        assertEquals(0, count(notice))
        assertEquals(1, count("$notice\nvless://example.invalid\n"))
        assertThrows(ProtocolFailure::class.java) { count("<html>") }
        assertThrows(ProtocolFailure::class.java) { subscriptionRecords("!") }
    }
}
