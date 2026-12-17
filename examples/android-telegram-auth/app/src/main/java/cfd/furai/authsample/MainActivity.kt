package cfd.furai.authsample

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

/** Small runnable UI for the integration. It is not the FURAI VPN tunnel implementation. */
class MainActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val auth get() = (application as FuraiExampleApplication).auth
    private lateinit var status: TextView
    private lateinit var code: TextView
    private lateinit var layout: LinearLayout
    private val actions = mutableListOf<Button>()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            val pad = (24 * resources.displayMetrics.density).toInt()
            setPadding(pad, pad, pad, pad)
            setOnApplyWindowInsetsListener { view, insets ->
                view.setPadding(pad, pad + insets.systemWindowInsetTop, pad, pad + insets.systemWindowInsetBottom)
                insets
            }
        }
        setContentView(ScrollView(this).apply { addView(layout) })
        text("FURAI · Вход через Telegram", 26f)
        text("Создайте запрос, сравните код в Telegram и подтвердите вход. Затем вернитесь сюда.", 17f)
        code = text("", 30f)
        code.importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
        status = text("Прототип входа. Рабочее VPN-подключение этот пример не запускает.", 16f)
        action("Начать вход") {
            if (auth.hasSession()) {
                status.text = "Сессия уже сохранена. Откройте профиль или выйдите для смены аккаунта."
            } else {
                auth.loginPrompt()?.let { auth.cancelLogin() }
                val prompt = auth.beginLogin("FURAI Android · ${Build.MODEL}")
                code.text = prompt.verificationCode
                status.text = "Проверьте этот код в личном чате бота. Срок запроса — ${prompt.expiresIn} сек."
            }
        }
        action("Открыть Telegram") {
            val prompt = auth.loginPrompt() ?: throw LoginExpired()
            try {
                startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(prompt.telegramUrl)))
            } catch (_: ActivityNotFoundException) {
                status.text = "Нет приложения для открытия HTTPS-ссылки. Установите Telegram или браузер."
            }
        }
        action("Я подтвердил — проверить") {
            when (val result = auth.checkLogin()) {
                LoginCheck.SignedIn -> { code.text = ""; showProfile() }
                is LoginCheck.Pending -> status.text = "Подтверждение пока не получено. Проверить снова можно через ${result.retryInSeconds} сек."
            }
        }
        action("Профиль и подписка") { showProfile() }
        action("Активные сессии") {
            val sessions = auth.sessions()
            val entries = (0 until sessions.length()).map { sessions.getJSONObject(it) }
            val labels = entries.map { entry -> entry.optString("device_name") +
                if (entry.optBoolean("current")) " · это устройство" else "" }.toTypedArray()
            AlertDialog.Builder(this).setTitle("Выберите сессию для отзыва")
                .setItems(labels) { _, position ->
                    val selected = entries[position]
                    AlertDialog.Builder(this).setTitle("Отозвать вход?")
                        .setMessage(selected.optString("device_name"))
                        .setNegativeButton("Отмена", null)
                        .setPositiveButton("Отозвать") { _, _ -> runAction {
                            auth.revokeSession(selected.getString("id"))
                            status.text = "Сессия отозвана."
                        } }.show()
                }.setNegativeButton("Закрыть", null).show()
        }
        action("Получить конфигурацию VPN") {
            val subscription = auth.subscription()
            // Integration seam: parse/validate with your VPN core, then atomically replace its profile.
            // No clipboard, share Intent, token URL, log or plain-text configuration file.
            status.text = "Конфигурация получена (${subscription.toByteArray().size} байт). " +
                "Пример не сохраняет и не показывает VPN-ключи. Передайте содержимое валидатору VPN-ядра."
        }
        action("Отменить запрос") {
            auth.cancelLogin()
            code.text = ""
            status.text = "Запрос входа отменён."
        }
        action("Выйти") {
            try {
                status.text = when (auth.logout()) {
                    LogoutResult.REVOKED -> "Сессия отозвана на сервере и удалена с телефона."
                    LogoutResult.ALREADY_SIGNED_OUT -> "Сохранённой сессии нет. Локальные данные входа удалены."
                }
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Exception) {
                status.text = "Сессия удалена с телефона. Серверный отзыв не подтверждён: " +
                    "откройте бота FURAI и отправьте /mobile_sessions, чтобы отозвать её."
            }
            code.text = ""
        }
        runAction { auth.loginPrompt()?.let { code.text = it.verificationCode } }
    }

    private suspend fun showProfile() {
        val profile = auth.profile()
        val plan = profile.optJSONObject("plan")?.optString("name").orEmpty().ifEmpty { "Без тарифа" }
        val active = if (profile.optBoolean("active")) "активна" else "неактивна"
        status.text = "Аккаунт: ${profile.optString("first_name")}\n" +
            "Тариф: $plan\nПодписка: $active\n" +
            "Лимит устройств: ${profile.optInt("device_limit")}\n" +
            "Уровни лояльности доступны в поле loyalty ответа профиля."
    }

    private fun text(value: String, size: Float): TextView = TextView(this).apply {
        text = value
        textSize = size
        setPadding(0, 8, 0, 16)
        this@MainActivity.layout.addView(this)
    }

    private fun action(label: String, block: suspend () -> Unit) {
        val button = Button(this).apply { text = label; setOnClickListener { runAction(block) } }
        actions += button
        layout.addView(button)
    }

    private fun runAction(block: suspend () -> Unit) {
        scope.launch {
            actions.forEach { it.isEnabled = false }
            try {
                block()
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (limited: RateLimited) {
                status.text = "Повторите через ${limited.retryInSeconds} сек."
            } catch (_: ReauthenticationRequired) {
                code.text = ""
                status.text = "Сессия закрыта или ответ обновления потерян. Начните новый вход."
            } catch (_: LoginExpired) {
                code.text = ""
                status.text = "Запрос входа закрыт. Начните новый вход."
            } catch (_: LoginOutcomeUnknown) {
                code.text = ""
                status.text = "Ответ входа потерян. Начните новый вход; старый запрос не будет повторён."
            } catch (_: SessionLimitReached) {
                status.text = "Достигнут лимит активных сессий. Отправьте /mobile_sessions боту FURAI, " +
                    "отзовите лишний вход и повторите проверку до истечения запроса."
            } catch (_: Exception) {
                // Don't display exception bodies: they may contain server internals or credentials.
                status.text = "Запрос не выполнен. Проверьте соединение и состояние сервера."
            } finally {
                actions.forEach { it.isEnabled = true }
            }
        }
    }

    override fun onDestroy() {
        scope.cancel()
        super.onDestroy()
    }
}
