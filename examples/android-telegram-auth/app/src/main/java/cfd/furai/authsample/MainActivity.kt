package cfd.furai.authsample

import android.app.Activity
import android.app.AlertDialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.view.WindowManager
import android.window.OnBackInvokedCallback
import android.window.OnBackInvokedDispatcher
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** FURAI account, not a tunnel service. A user action is required to request VPN settings. */
class MainActivity : Activity() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val auth get() = (application as FuraiExampleApplication).auth
    private lateinit var ui: AccountViews
    private var account: Account? = null
    private var accountAt = 0L
    private var current = Page.OVERVIEW
    private var sessions: List<SessionInfo>? = null
    private var hasSession = false
    private var awaitingCode = false
    private var returningFromBot = false
    private var returningFromShop = false
    private var autoChecks = 0
    private var resumed = false
    private var pendingTimer: Job? = null
    private var displayTimer: Job? = null
    private var updateAt: Long? = null
    private var busy = false
    private var dialog: AlertDialog? = null
    private var backCallback: OnBackInvokedCallback? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        // Android 15 and later already enforce edge-to-edge for this target.
        if (Build.VERSION.SDK_INT in 30..34) {
            @Suppress("DEPRECATION")
            window.setDecorFitsSystemWindows(false)
        }
        ui = AccountViews(this)
        ui.checking()
        current = Page.entries.getOrNull(savedInstanceState?.getInt("page") ?: 0) ?: Page.OVERVIEW
        returningFromBot = savedInstanceState?.getBoolean("returnFromBot") == true
        perform {
            val prompt = auth.loginPrompt()
            when {
                prompt != null -> {
                    awaitingCode = true
                    ui.confirm(prompt)
                    watchLogin()
                }
                auth.hasSession() -> {
                    hasSession = true
                    readAccount()
                }
                else -> welcome()
            }
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        // Never serialize profile data, codes or credentials for Activity recreation.
        outState.putInt("page", current.ordinal)
        outState.putBoolean("returnFromBot", returningFromBot)
        super.onSaveInstanceState(outState)
    }

    override fun onResume() {
        super.onResume()
        if (returningFromBot) {
            returningFromBot = false
            autoChecks = 3
        }
        if (returningFromShop || (account != null && SystemClock.elapsedRealtime() - accountAt >= 60_000)) {
            returningFromShop = false
            if (hasSession && !busy) refresh()
        }
        resumed = true
        watchLogin()
        scheduleDisplay()
    }

    private fun watchLogin() {
        if (!resumed || !awaitingCode || pendingTimer?.isActive == true) return
        pendingTimer = scope.launch {
            while (isActive && awaitingCode) {
                if (!busy) {
                    val prompt = auth.loginPrompt()
                    if (prompt == null) {
                        welcome(R.string.expired)
                    } else {
                        ui.tick(prompt)
                        if (prompt.nextCheckIn == 0 && autoChecks > 0) {
                            autoChecks--
                            checkLogin(automatic = true)
                        }
                    }
                }
                delay(500)
            }
        }
    }

    override fun onPause() {
        resumed = false
        displayTimer?.cancel()
        pendingTimer?.cancel()
        autoChecks = 0
        super.onPause()
    }

    private fun welcome(note: Int? = null, error: Boolean = true) {
        displayTimer?.cancel()
        updateAt = null
        account = null
        hasSession = false
        sessions = null
        awaitingCode = false
        returningFromBot = false
        autoChecks = 0
        current = Page.OVERVIEW
        syncBack()
        ui.welcome()
        if (note != null) ui.message(getString(note), error)
    }

    internal fun beginLogin() = perform {
        val prompt = auth.beginLogin("FURAI Android · ${Build.MODEL}")
        awaitingCode = true
        ui.confirm(prompt)
        watchLogin()
    }

    internal fun openTelegram() = perform {
        val prompt = auth.loginPrompt() ?: throw LoginExpired()
        returningFromBot = openLink(prompt.telegramUrl)
    }

    internal fun openShop(url: String) {
        // Accept only a link reconstructed from the cached bot username and a known section.
        val bot = account?.bot ?: return
        if (ShopSection.entries.any { it.link(bot) == url }) returningFromShop = openLink(url)
    }

    internal fun compareCountries(profile: Account, codes: List<String>) {
        if (busy || current != Page.LOCATIONS || profile !== account) return
        val url = profile.comparisonUrl(BuildConfig.FURAI_ORIGIN, codes, serverTime(profile))
        if (url == null) {
            render()
            ui.message(getString(R.string.countries_changed))
            return
        }
        openLink(url, R.string.no_furai)
    }

    private fun openLink(url: String, problem: Int = R.string.no_telegram): Boolean = try {
        startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        true
    } catch (_: ActivityNotFoundException) {
        ui.message(getString(problem))
        false
    } catch (_: SecurityException) {
        ui.message(getString(problem))
        false
    }

    internal fun checkLogin(automatic: Boolean = false) = perform {
        if (!automatic) autoChecks = 0
        when (auth.checkLogin()) {
            LoginCheck.SignedIn -> {
                awaitingCode = false
                autoChecks = 0
                hasSession = true
                ui.checking()
                readAccount()
            }
            is LoginCheck.Pending -> {
                ui.tick(auth.loginPrompt() ?: throw LoginExpired())
                if (autoChecks == 0) ui.message(getString(R.string.not_confirmed), error = false)
            }
        }
    }

    internal fun cancelLogin() = perform {
        autoChecks = 0
        try {
            auth.cancelLogin()
            welcome()
        } catch (cancel: CancellationException) {
            throw cancel
        } catch (_: Exception) {
            welcome(R.string.cancel_uncertain)
        }
    }

    internal fun serverTime(profile: Account): Long = if (profile.serverTime > 0) {
        profile.serverTime + (SystemClock.elapsedRealtime() - accountAt).coerceAtLeast(0) / 1000
    } else System.currentTimeMillis() / 1000

    private suspend fun readAccount() {
        val snapshot = auth.profile()
        account = withContext(Dispatchers.Default) { Account(snapshot) }
        accountAt = SystemClock.elapsedRealtime()
        if (current == Page.SESSIONS) {
            sessions = null
            readSessions()
        } else render()
    }

    private suspend fun readSessions() {
        try {
            sessions = SessionInfo.list(auth.sessions())
        } catch (error: Exception) {
            sessions = null
            if (error !is CancellationException) render()
            throw error
        }
        render()
    }

    private fun render() {
        val user = account ?: return
        val now = serverTime(user)
        syncBack()
        when (current) {
            Page.OVERVIEW -> ui.overview(user, now, user.serverTime.takeIf { it > 0 }
                ?: System.currentTimeMillis() / 1000)
            Page.DEVICES -> ui.devices(user, now)
            Page.LOCATIONS -> ui.locations(user, now)
            Page.SESSIONS -> ui.sessions(user, sessions)
            Page.DIAGNOSTICS -> ui.diagnostics(user, now)
        }
        updateAt = if (current == Page.SESSIONS) null
            else user.nextChange(now, current == Page.LOCATIONS || current == Page.DIAGNOSTICS)
        scheduleDisplay()
    }

    private fun scheduleDisplay() {
        displayTimer?.cancel()
        if (!resumed) return
        val next = updateAt ?: return
        val profile = account ?: return
        displayTimer = scope.launch(start = kotlinx.coroutines.CoroutineStart.LAZY) {
            while (isActive && resumed && profile === account) {
                val wait = next - serverTime(profile)
                if (wait <= 0) {
                    ui.keepPosition { render() }
                    return@launch
                }
                delay(wait.coerceAtMost(86_400L) * 1000)
            }
        }
        displayTimer?.start()
    }

    internal fun navigate(page: Page) {
        if (busy) return
        current = page
        syncBack()
        if (page == Page.SESSIONS) perform { readSessions() } else render()
    }

    internal fun refresh() = perform { readAccount() }

    private fun confirm(title: String, note: Int, action: Int, yes: () -> Unit) {
        if (busy || dialog?.isShowing == true) return
        dialog = AlertDialog.Builder(this).setTitle(title).setMessage(note)
            .setNegativeButton(R.string.cancel, null).setPositiveButton(action) { _, _ -> yes() }
            .create().also {
                it.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
                it.show()
            }
    }

    internal fun signOut() = confirm(getString(R.string.log_out_confirm), R.string.log_out_note, R.string.sign_out) {
        perform {
            try {
                val message = when (auth.logout()) {
                    LogoutResult.REVOKED -> R.string.signed_out
                    LogoutResult.ALREADY_SIGNED_OUT -> R.string.already_out
                }
                welcome(message, error = false)
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (_: Exception) {
                welcome(R.string.logout_failed)
            }
        }
    }

    internal fun revoke(session: SessionInfo?) {
        val title = if (session == null) getString(R.string.end_all_question) else getString(R.string.end_question, session.name)
        confirm(title, if (session == null) R.string.end_all_note else R.string.session_warning,
            if (session == null) R.string.end_all else R.string.end_session) {
            perform {
                try {
                    if (session == null) auth.revokeAllSessions() else auth.revokeSession(session.id)
                } catch (cancel: CancellationException) {
                    throw cancel
                } catch (reauth: ReauthenticationRequired) {
                    throw reauth
                } catch (_: Exception) {
                    sessions = null
                    render()
                    ui.message(getString(R.string.end_failed))
                    return@perform
                }
                if (session == null || session.current) welcome(R.string.end_ok, error = false)
                else {
                    readSessions()
                    ui.message(getString(R.string.end_ok), error = false)
                }
            }
        }
    }

    internal fun verify() {
        confirm(getString(R.string.verify_delivery), R.string.verify_note, R.string.verify) {
            perform {
                // The confirmation can remain on screen past the subscription deadline.
                val profile = account ?: return@perform
                if (!profile.canImport(serverTime(profile)) || profile.removedHere || profile.fullForThisPhone ||
                    (profile.limit > 0 && profile.remaining == 0L)) {
                    current = Page.DIAGNOSTICS
                    render()
                    return@perform
                }
                val count = try {
                    withContext(Dispatchers.Default) { subscriptionRecords(auth.subscription()) }
                } catch (error: ApiFailure) {
                    if (error.status != 503) throw error
                    ui.message(getString(R.string.retry_delivery, error.retryInSeconds))
                    return@perform
                }
                // A successful request can fill a slot. Reload the source of truth.
                readAccount()
                if (count > 0) ui.message(getString(R.string.records, count), error = false)
                else ui.message(getString(R.string.no_records))
            }
        }
    }

    private fun perform(action: suspend () -> Unit) {
        if (busy) return
        busy = true
        ui.loading(true)
        scope.launch {
            try {
                action()
            } catch (cancel: CancellationException) {
                throw cancel
            } catch (error: Exception) {
                autoChecks = 0
                when (error) {
                    is ReauthenticationRequired -> welcome(R.string.signed_out_remote)
                    is LoginExpired -> welcome(R.string.expired)
                    is LoginOutcomeUnknown -> welcome(R.string.lost_reply)
                    else -> {
                        if (!hasSession && auth.loginPrompt() == null) welcome()
                        if (hasSession && account == null) ui.unavailable()
                        val message = when {
                            error is Offline -> getString(R.string.offline)
                            error is RateLimited -> getString(R.string.slow_down, error.retryInSeconds)
                            error is SessionLimitReached -> getString(R.string.cap_reached)
                            error is ProtocolFailure -> getString(R.string.bad_reply)
                            error is ApiFailure && error.status in listOf(404, 503) -> getString(R.string.login_unavailable)
                            else -> getString(R.string.network_problem)
                        }
                        ui.message(message) // never echo exception messages or network response bodies
                    }
                }
            } finally {
                busy = false
                ui.loading(false)
            }
        }
    }

    private fun syncBack() {
        if (Build.VERSION.SDK_INT < 33) return
        if (current == Page.OVERVIEW || account == null) {
            backCallback?.let { onBackInvokedDispatcher.unregisterOnBackInvokedCallback(it) }
            backCallback = null
        } else if (backCallback == null) {
            backCallback = OnBackInvokedCallback { back() }.also {
                onBackInvokedDispatcher.registerOnBackInvokedCallback(OnBackInvokedDispatcher.PRIORITY_DEFAULT, it)
            }
        }
    }

    internal fun back() {
        current = Page.OVERVIEW
        sessions = null
        render()
    }

    @Deprecated("Android 8–12 back navigation")
    override fun onBackPressed() {
        if (account != null && current != Page.OVERVIEW) back() else finish()
    }

    override fun onDestroy() {
        scope.cancel()
        dialog?.dismiss()
        if (Build.VERSION.SDK_INT >= 33) backCallback?.let { onBackInvokedDispatcher.unregisterOnBackInvokedCallback(it) }
        super.onDestroy()
    }
}
