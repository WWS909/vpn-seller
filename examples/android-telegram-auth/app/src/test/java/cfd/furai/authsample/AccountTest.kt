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
        assertEquals("https://t.me/test_bot?start=mobile_diagnostics", ShopSection.DIAGNOSTICS.link("test_bot"))
        assertEquals("https://t.me/test_bot?start=mobile_locs", ShopSection.LOCATIONS.link("test_bot"))
        assertNull(ShopSection.SETUP.link("test_bot?start=x"))
        assertNull(ShopSection.SUPPORT.link("unknown/path"))
    }

    @Test fun diagnosticsRequireAReceiptForTheCurrentPhone() {
        val raw = JSONObject("""{"active":true,"expires_at":400000,"device_limit":1,"current_device_id":9,
            "devices":[{"id":8,"last_import_at":45}],"traffic_limit":100,"traffic_used":80}""")
        fun status() = Account(raw).setupStatus(100)
        assertEquals(SetupStatus.FULL, status())
        raw.put("device_limit", 2)
        assertEquals(SetupStatus.IMPORT, status())
        raw.put("removed_devices", org.json.JSONArray("""[{"id":9}]"""))
        assertEquals(SetupStatus.RESTORE, status())
        raw.put("current_device_id", 8).put("device_limit", 1)
        assertEquals(SetupStatus.NO_CHECK, status())
        raw.put("locations", org.json.JSONArray("""[{"vpn_verified_until":200,"bypass":true}]"""))
        assertEquals(SetupStatus.NO_CHECK, status())
        raw.put("bypass_limit", 10)
        assertEquals(SetupStatus.READY, status())
        raw.put("traffic_used", 100)
        assertEquals(SetupStatus.TRAFFIC, status())
        raw.put("blocked", true)
        assertEquals(SetupStatus.BLOCKED, status())
    }

    @Test fun alternativesResolveWithinTheCurrentPlanAndExpire() {
        val profile = account(""""active":true,"vip":true,"locations":[
            {"id":1,"name":"A","incident":true,"alternate_id":2,"alternate":"not a matching name"},
            {"id":2,"name":"B","vpn_verified_until":120,"maintenance_from":80,"maintenance_until":100},
            {"id":3,"name":"B","vpn_verified_until":120,"bypass":true},
            {"id":4,"name":"C","down":true,"alternate":"B"},
            {"id":5,"name":"D","down":true,"alternate_id":3},
            {"id":6,"name":"E","down":true,"alternate_id":999,"alternate":"B"}]""")
        val src = profile.locations.first()
        assertEquals("B", profile.alternative(src, 79)?.name)
        assertEquals(80L, profile.nextChange(79, true))
        assertNull(profile.alternative(src, 80))
        assertEquals(100L, profile.nextChange(80, true))
        assertEquals("B", profile.alternative(src, 100)?.name)
        assertNull(profile.alternative(src, 120))
        assertNull(profile.nextChange(120, true))
        assertNull(profile.nextChange(79, false))
        assertNull(profile.alternative(LocationInfo(JSONObject("""{"down":true,"alternate_id":2}""")), 101))
        for (other in profile.locations.drop(1)) assertNull(profile.alternative(other, 101))
    }

    @Test fun dailyEstimateUsesOnlyATimedAllowance() {
        val plan = account(""""active":true,"expires_at":86411,"traffic_limit":80,"traffic_used":24""")
        assertEquals(2L, plan.daysRemaining(10))
        assertEquals(28L, plan.dailyBalance(10))
        assertEquals(11L, plan.nextChange(10, false))
        assertNull(plan.dailyBalance(11))
        assertNull(plan.dailyBalance(86411))
        assertNull(account(""""active":true,"vip":true,"expires_at":200000,"traffic_limit":40""").dailyBalance(1))
        assertEquals(1 + (Long.MAX_VALUE - 2) / 86400,
            account(""""active":true,"expires_at":${Long.MAX_VALUE}""").daysRemaining(1))
    }

    @Test fun countryListShowsOnlyVerifiedNonMeteredRowsAndFreshLoad() {
        val user = account(""""active":true,"expires_at":500,"locations":[
            {"id":1,"country":"JP","vpn_verified_until":180,"load":{"share":0.81},"load_until":190},
            {"id":2,"country":"jp","vpn_verified_until":150,"load":{"share":0.12},"load_until":105},
            {"id":3,"country":"DE","vpn_verified_until":250,"load":{"share":0},"load_until":108},
            {"id":4,"country":"FR","vpn_verified_until":250,"load":{"share":-0.01},"load_until":500},
            {"id":5,"country":"US","vpn_verified_until":250,"incident":true},
            {"id":6,"country":"XK","vpn_verified_until":250,"bypass":true},
            {"id":7,"country":"ES","vpn_verified_until":250,"maintenance_from":90,"maintenance_until":300},
            {"id":8,"country":"ZZ","vpn_verified_until":250},
            {"id":9,"country":"IT","vpn_verified_until":100} ]""")
        assertEquals(listOf(LocationCountry("DE",1,0),LocationCountry("JP",2,12),LocationCountry("FR",1,null)),
            user.comparisonCountries(100))
        assertEquals(105L, user.nextChange(100,true))
        assertEquals(500L, user.nextChange(100,false))
        assertEquals(81, user.comparisonCountries(105)[1].lightest)
        assertEquals(listOf("JP","DE","FR"), user.comparisonCountries(108).map { it.code })
        assertEquals(1, user.comparisonCountries(150).first().verified)
        assertNull(user.locations[0].loadPercent(180))
        assertTrue(user.comparisonCountries(250).isEmpty())
        assertTrue(LocationCountry.search("Берлин DE")("DE", "Берлин"))
        assertTrue(LocationCountry.search("japan")("JP", ""))
        assertTrue(LocationCountry.search("🇩🇪")("DE", ""))
        assertFalse(LocationCountry.search("DE")("US", "Denver"))
    }

    @Test fun nativeHandoffRechecksPlanBotAndOriginAndNeverTruncatesASelection() {
        val origin = "https://furai.cfd/"
        val base = """"active":true,"expires_at":500,"bot_username":"Furai_app","furai_android":true,
            "locations":[{"id":3,"country":"JP","vpn_verified_until":200},
                         {"id":4,"country":"DE","vpn_verified_until":110}]"""
        val profile = account(base)
        val countries = listOf("JP", "DE")
        assertEquals("https://furai.cfd/android/open/compare?countries=JP-DE",
            profile.comparisonUrl(origin, countries, 109))
        assertNull(profile.comparisonUrl(origin, countries, 110))
        for (codes in listOf(listOf("JP"), listOf("JP","JP"), listOf("ZZ","DE"), countries + "GB",
            countries + "secret=1", countries + listOf("GB","NL","FR"))) {
            assertNull(profile.comparisonUrl(origin, codes, 100))
        }
        for (url in listOf("http://furai.cfd/", "https://furai.cfd.example/", "https://shop.invalid/"))
            assertNull(profile.comparisonUrl(url, countries, 100))
        for (other in listOf(base.replace("Furai_app","another_bot"), base.replace("furai_android","unused"),
            base + ""","traffic_limit":5,"traffic_used":5""", base + ""","blocked":true""",
            base + ""","subscription_preparing":true""", base + ""","tg_only_until":150"""))
            assertNull(account(other).comparisonUrl(origin, countries, 100))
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
