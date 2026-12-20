package cfd.furai.authsample

import android.app.AlertDialog
import android.content.DialogInterface
import android.graphics.Bitmap
import android.graphics.Canvas
import android.os.Looper
import android.os.SystemClock
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.TextView
import java.io.File
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import org.junit.runner.RunWith
import org.robolectric.Robolectric
import org.robolectric.RobolectricTestRunner
import org.robolectric.RuntimeEnvironment
import org.robolectric.Shadows.shadowOf
import org.robolectric.annotation.Config
import org.robolectric.annotation.GraphicsMode
import org.robolectric.shadows.ShadowAlertDialog

/** Only synthetic data. No request to Telegram, the shop or a VPN panel. */
@RunWith(RobolectricTestRunner::class)
@Config(sdk = [26, 35, 36], qualifiers = "ru-rRU-w390dp-h844dp-mdpi")
@GraphicsMode(GraphicsMode.Mode.NATIVE)
class AccountScreenTest {
    private class Fixture(signedIn: Boolean = true) : CredentialStore, MobileApi, Clock {
        val id = "a".repeat(32)
        val otherId = "b".repeat(32)
        private val refresh = "fmr_" + "R".repeat(43)
        private val access = "fma_" + "A".repeat(43)
        private val epoch = 1_800_000_000L
        var saved = if (signedIn) RefreshCredential(refresh, id, epoch + 86400) else null
        @Volatile var exchanges = 0
        @Volatile var other = true
        @Volatile var subscriptions = 0
        var offline = false
        val profile = JSONObject("""{
            "first_name":"Anna","bot_username":"shop_test_bot","active":true,"server_time":$epoch,
            "plan":{"name":"Семейный","name_en":"Family"},"expires_at":${epoch + 24 * 86400},
            "device_limit":3,"traffic_used":38654705664,"traffic_limit":107374182400,
            "devices":[{"id":7,"model":"Pixel 9","os":"Android","os_version":"15","last_import_at":${epoch - 350}},
                       {"id":8,"model":"MacBook Air","os":"macOS","last_import_at":${epoch - 3900}}],
            "current_device_id":7,
            "loyalty":{"current":{"name":"Pro","percent":7},"next":{"name":"Gold","threshold":2000},"spent":1800,"currency":"RUB"},
            "locations":[{"name":"Helsinki","country":"FI","vpn_verified_until":${epoch+300}},
                         {"name":"Amsterdam","country":"NL","incident":true,"alternate":"Berlin","alternate_id":3},
                         {"name":"Berlin","country":"DE","id":3,"vpn_verified_until":${epoch + 120}}]}""")

        override fun read() = saved
        override fun write(value: RefreshCredential) { saved = value }
        override fun clear() { saved = null }
        override fun installationId() = "7977eb8b-aa74-4b21-bc1d-4de4aa719297"
        override fun elapsedMs() = SystemClock.elapsedRealtime()
        override fun epochSeconds() = epoch + elapsedMs() / 1000

        private fun session(name: String, current: Boolean) = """{"id":"${if (current) id else otherId}",
            "device_name":"$name","current":$current,"created_at":${epoch-86400},
            "last_used_at":${epoch-60},"expires_at":${epoch+18000}}"""

        override suspend fun request(method: String, path: String, json: JSONObject?, access: String?): ApiReply {
            if (offline) throw Offline()
            return when (path.removePrefix("/api/mobile/")) {
                "auth/start" -> ApiReply(200, """{"login_id":"$id","telegram_url":"https://t.me/shop_test_bot?start=furai_$id",
                    "verification_code":"12345678","expires_in":300,"interval":3}""")
                "auth/refresh", "auth/exchange" -> {
                    if (path.endsWith("exchange")) exchanges++
                    ApiReply(200, """{"token_type":"Bearer","session_id":"$id","expires_in":900,
                        "refresh_expires_in":86400,"access_token":"${this.access}","refresh_token":"$refresh"}""")
                }
                "me" -> ApiReply(200, profile.toString())
                "sessions" -> if (method == "GET") {
                    val rows = listOfNotNull(session("Pixel 9", true), if (other) session("Galaxy S24", false) else null)
                    ApiReply(200, """{"sessions":[${rows.joinToString()}]}""")
                } else ApiReply(200, """{"ok":true,"revoked":1}""")
                "sessions/$otherId" -> { other = false; ApiReply(200, """{"ok":true}""") }
                "subscription" -> {
                    subscriptions++
                    ApiReply(200, java.util.Base64.getEncoder().encodeToString("vless://private-setting@example.invalid".toByteArray()))
                }
                "auth/logout" -> ApiReply(200, """{"ok":true}""")
                else -> error("Unexpected call")
            }
        }

        fun install() {
            (RuntimeEnvironment.getApplication() as FuraiExampleApplication).auth =
                FuraiAuth(this, this, this, EndpointPolicy("https://example.invalid/"))
        }
    }

    private val main get() = shadowOf(Looper.getMainLooper())
    private fun View.tree(): Sequence<View> = sequence {
        yield(this@tree)
        if (this@tree is ViewGroup) for (i in 0 until childCount) yieldAll(getChildAt(i).tree())
    }

    private fun MainActivity.root() = findViewById<ViewGroup>(android.R.id.content)
    private fun MainActivity.texts() = root().tree().filterIsInstance<TextView>().filter { it.isShown }
    private fun MainActivity.shows(text: String) = texts().any { it.text.contains(text) }
    private fun MainActivity.await(text: String) {
        val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(6)
        while (!shows(text) && System.nanoTime() < deadline) {
            main.idleFor(25, TimeUnit.MILLISECONDS)
            Thread.yield()
        }
        main.idleFor(32, TimeUnit.MILLISECONDS)
        assertTrue("Expected $text on the screen. Found ${texts().map { it.text }.toList()}", shows(text))
    }

    private fun MainActivity.tap(label: String) {
        var target: View = texts().first { it.text.toString() == label }
        while (!target.isClickable) target = target.parent as View
        assertTrue(target.isEnabled)
        assertTrue(target.performClick())
        main.idle()
    }

    private fun answer(approve: Boolean) {
        val dialog = ShadowAlertDialog.getLatestAlertDialog() as AlertDialog
        dialog.getButton(if (approve) DialogInterface.BUTTON_POSITIVE else DialogInterface.BUTTON_NEGATIVE).performClick()
        main.idle()
    }

    private fun MainActivity.capture(name: String) {
        val view = root()
        assertTrue(view.width > 0 && view.height > 0)
        val path = System.getProperty("furai.shots") ?: return
        val bitmap = Bitmap.createBitmap(view.width, view.height, Bitmap.Config.ARGB_8888)
        view.draw(Canvas(bitmap))
        File(path, "$name.png").outputStream().use { bitmap.compress(Bitmap.CompressFormat.PNG, 100, it) }
        bitmap.recycle()
    }

    @Test fun returningFromTelegramChecksOnceAfterTheIntervalAndSurvivesRotation() {
        val server = Fixture(signedIn = false).also { it.install() }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            with(controller.get()) {
                assertTrue(window.attributes.flags and WindowManager.LayoutParams.FLAG_SECURE != 0)
                await("Войти через Telegram")
                capture("android-welcome")
                tap("Войти через Telegram")
                await("1234 5678")
                capture("android-confirm")
            }
            controller.recreate()
            with(controller.get()) {
                await("1234 5678")
                tap("Открыть Telegram")
                val link = shadowOf(this).nextStartedActivity.dataString
                assertEquals("https://t.me/shop_test_bot?start=furai_${server.id}", link)
                controller.pause().stop()
                main.idleFor(10, TimeUnit.SECONDS)
                assertEquals(0, server.exchanges)
                controller.restart().start().resume().visible()
                await("Семейный")
                assertFalse(shows("1234 5678"))
                assertEquals(1, server.exchanges)
                assertNotNull(server.saved)
                tap("Настроить VPN")
                assertEquals("https://t.me/shop_test_bot?start=mobile_connect", shadowOf(this).nextStartedActivity.dataString)
            }
        }
    }

    @Test fun accountShowsLimitsAndExplicitDeliveryWithoutExposingKeys() {
        val server = Fixture().also { it.install() }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            with(controller.get()) {
                await("Семейный")
                assertTrue(shows("36 ГБ из 100 ГБ"))
                assertTrue(shows("2 из 3"))
                capture("android-overview")
                tap("Устройства")
                await("Этот телефон")
                capture("android-devices")
                tap("Проверить выдачу настроек")
                answer(false)
                assertEquals(0, server.subscriptions)
                tap("Проверить выдачу настроек")
                answer(true)
                await("Записей подключения")
                assertEquals(1, server.subscriptions)
                assertFalse(shows("private-setting"))
                back()
                tap("Локации · 3")
                await("Недавно проверена")
                assertTrue(shows("Можно выбрать «Berlin»"))
                capture("android-locations")
                main.idleFor(121, TimeUnit.SECONDS)
                assertFalse(shows("Можно выбрать «Berlin»"))
                assertTrue(shows("Нет свежей проверки"))
            }
        }
    }

    @Test fun diagnosticsRecheckTimeAndNavigateWithoutFetchingSettings() {
        val server = Fixture().also { it.install() }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            with(controller.get()) {
                await("Семейный")
                tap("Проверка связи")
                await("Недавно проверено · 2 из 3")
                assertTrue(shows("Карта в Telegram"))
                assertTrue(shows("64 ГБ"))
                assertTrue(shows("2,67 ГБ в день"))
                capture("android-diagnostics")
                main.idleFor(121, TimeUnit.SECONDS)
                await("Недавно проверено · 1 из 3")
                main.idleFor(181, TimeUnit.SECONDS)
                await("Свежих проверок нет")
                assertFalse(shows("Карта в Telegram"))
                assertFalse(shows(server.id))
                assertEquals(0, server.subscriptions)
                tap("Проверить в Mini App")
                assertEquals("https://t.me/shop_test_bot?start=mobile_diagnostics",
                    shadowOf(this).nextStartedActivity.dataString)
                assertEquals(0, server.subscriptions)
            }
        }
    }

    @Test fun accessIsRecheckedWhenAnOldConfirmationIsAccepted() {
        val server = Fixture().apply {
            profile.put("expires_at", profile.getLong("server_time") + 4)
            install()
        }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            with(controller.get()) {
                await("Семейный")
                tap("Устройства")
                tap("Проверить выдачу настроек")
                main.idleFor(6, TimeUnit.SECONDS)
                answer(true)
                await("Выберите или продлите")
                assertEquals(0, server.subscriptions)
            }
        }
    }

    @Test fun ownerCanCancelThenRevokeOtherAndAllSessions() {
        val server = Fixture().also { it.install() }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            with(controller.get()) {
                await("Семейный")
                tap("Сеансы")
                await("Galaxy S24")
                capture("android-sessions")
                texts().last { it.text.toString() == "Завершить сеанс" }.performClick()
                answer(false)
                assertTrue(server.other)
                texts().last { it.text.toString() == "Завершить сеанс" }.performClick()
                answer(true)
                await("Сеанс завершён")
                assertFalse(server.other)
                assertFalse(shows("Galaxy S24"))
                assertNotNull(server.saved)
                tap("Выйти на всех устройствах")
                answer(true)
                await("Войти через Telegram")
                assertNull(server.saved)
            }
        }
    }

    @Test
    @Config(qualifiers = "en-rUS-w320dp-h640dp-night-mdpi")
    fun compactOfflineAccountCanRecoverWithoutLoggingOut() {
        val server = Fixture().apply { offline = true; install() }
        Robolectric.buildActivity(MainActivity::class.java).setup().use { controller ->
            with(controller.get()) {
                await("Your phone is offline")
                assertNotNull(server.saved)
                server.offline = false
                tap("Try again")
                await("Family")
                capture("android-dark")
                tap("Sign out")
                server.offline = true
                answer(true)
                await("Local sign-in cleared")
                assertNull(server.saved)
            }
        }
    }
}
