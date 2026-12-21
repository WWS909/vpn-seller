package cfd.furai.authsample

import android.content.res.ColorStateList
import android.graphics.Canvas
import android.graphics.Path
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Build
import android.text.TextUtils
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowInsets
import android.view.inputmethod.EditorInfo
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import java.text.NumberFormat
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.roundToInt

internal enum class Page { OVERVIEW, DEVICES, LOCATIONS, SESSIONS, DIAGNOSTICS }

/** Plain Android views, including on Android 8. No browser, hosted fonts or third-party analytics. */
internal class AccountViews(private val host: MainActivity) {
    private val locale = host.resources.configuration.locales[0]
    private val density = host.resources.displayMetrics.density
    private fun dp(n: Int) = (n * density).roundToInt()
    private fun str(id: Int, vararg a: Any) = host.getString(id, *a)
    private fun color(id: Int) = host.getColor(id)
    private val ink = color(R.color.ink)
    private val muted = color(R.color.muted)
    private val accent = color(R.color.accent)
    private val danger = color(R.color.danger)
    private val surface = color(R.color.surface)
    private val soft = color(R.color.soft)
    private val line = color(R.color.line)
    private fun tile(fill: Int, radius: Int = 18) = GradientDrawable().apply {
        setColor(fill)
        cornerRadius = dp(radius).toFloat()
    }

    private val actions = mutableListOf<View>()
    private enum class LocationMode(val title: Int) {
        ALL(R.string.locations_all), CHECKED(R.string.locations_checked), COUNTRIES(R.string.locations_country)
    }
    private var mode = LocationMode.ALL
    private var search = ""
    private val picked = linkedSetOf<String>()
    private var availabilityChanged = false

    private fun clearLocations() {
        mode = LocationMode.ALL
        search = ""
        picked.clear()
        availabilityChanged = false
    }
    private val page = LinearLayout(host).apply { orientation = LinearLayout.VERTICAL }
    private val banner = TextView(host).apply {
        visibility = View.GONE
        textSize = 15f
        setPadding(dp(15), dp(13), dp(15), dp(13))
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val scroll = ScrollView(host).apply {
        setPadding(dp(18), dp(12), dp(18), dp(32))
        isVerticalScrollBarEnabled = false
        clipToPadding = false
        addView(LinearLayout(host).apply {
            orientation = LinearLayout.VERTICAL
            addView(banner, MATCH_PARENT, WRAP_CONTENT)
            addView(page, MATCH_PARENT, WRAP_CONTENT)
        }, MATCH_PARENT, WRAP_CONTENT)
    }
    private val progress = ProgressBar(host, null, android.R.attr.progressBarStyleHorizontal).apply {
        isIndeterminate = true
        visibility = View.GONE
    }
    private var timer: TextView? = null
    private var check: Button? = null
    private var manualReady = false
    private var busy = false
    private val root = FrameLayout(host).apply {
        setBackgroundColor(color(R.color.page))
        addView(scroll, MATCH_PARENT, MATCH_PARENT)
        addView(progress, MATCH_PARENT, dp(5))
        setOnApplyWindowInsetsListener { view, insets ->
            if (Build.VERSION.SDK_INT >= 30) {
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
            } else {
                @Suppress("DEPRECATION")
                view.setPadding(insets.systemWindowInsetLeft, insets.systemWindowInsetTop,
                    insets.systemWindowInsetRight, insets.systemWindowInsetBottom)
            }
            insets
        }
        scroll.addOnLayoutChangeListener { view, l, _, r, _, _, _, _, _ ->
            val side = maxOf(dp(18), (r - l - dp(540)) / 2)
            if (view.paddingLeft != side) view.setPadding(side, dp(12), side, dp(32))
        }
    }

    init {
        host.setContentView(root)
    }

    private fun reset() {
        page.removeAllViews()
        banner.visibility = View.GONE
        actions.clear()
        check = null
        timer = null
        scroll.scrollTo(0, 0)
    }

    fun keepPosition(redraw: () -> Unit) {
        val y = scroll.scrollY
        val message = banner.visibility
        redraw()
        banner.visibility = message
        scroll.scrollTo(0, y)
    }

    fun loading(loading: Boolean) {
        busy = loading
        progress.visibility = if (loading) View.VISIBLE else View.GONE
        actions.forEach {
            it.isEnabled = !loading && (it !== check || manualReady)
            it.alpha = if (it.isEnabled) 1f else 0.56f
        }
    }

    fun message(value: String, error: Boolean = true) {
        banner.text = value
        banner.setTextColor(if (error) danger else accent)
        banner.background = tile(if (error) color(R.color.dangerSoft) else soft, 14)
        banner.visibility = View.VISIBLE
        scroll.scrollTo(0, 0)
    }

    private fun LinearLayout.place(child: View, top: Int = 0, width: Int = MATCH_PARENT,
                                   height: Int = WRAP_CONTENT, weight: Float = 0f) {
        addView(child, LinearLayout.LayoutParams(width, height, weight).apply { topMargin = dp(top) })
    }

    private fun LinearLayout.row(top: Int = 0, build: LinearLayout.() -> Unit) {
        place(LinearLayout(host).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.CENTER_VERTICAL
            build()
        }, top)
    }

    private fun LinearLayout.card(top: Int = 12, build: LinearLayout.() -> Unit) {
        place(LinearLayout(host).apply {
            orientation = LinearLayout.VERTICAL
            background = tile(surface, 21)
            setPadding(dp(17), dp(16), dp(17), dp(16))
            build()
        }, top)
    }

    private fun LinearLayout.label(value: String, size: Int = 15, tint: Int = ink,
                                   bold: Boolean = false, top: Int = 0, center: Boolean = false): TextView {
        val textView = TextView(host).apply {
            text = value
            textSize = size.toFloat()
            setTextColor(tint)
            setLineSpacing(dp(1).toFloat(), 1.04f)
            if (bold) typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            if (center) gravity = Gravity.CENTER
            isSaveEnabled = false
        }
        place(textView, top)
        return textView
    }

    private fun LinearLayout.icon(id: Int, size: Int = 24, tint: Int? = accent) {
        place(ImageView(host).apply {
            setImageResource(id)
            if (tint != null) setColorFilter(tint)
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, width = dp(size), height = dp(size))
    }

    private fun LinearLayout.gap(size: Int) = place(View(host), width = dp(size), height = 1)

    private fun View.pressable(fill: Int, click: () -> Unit) {
        background = RippleDrawable(ColorStateList.valueOf(0x224A928B), tile(fill, 16), tile(Color.WHITE, 16))
        isFocusable = true
        isEnabled = !busy
        setOnClickListener { click() }
        actions.add(this)
    }

    private fun LinearLayout.button(title: Int, icon: Int = 0, primary: Boolean = false,
                                    destructive: Boolean = false, top: Int = 12, click: () -> Unit): Button {
        val tint = when {
            destructive -> danger
            primary -> color(R.color.onAccent)
            else -> accent
        }
        val button = Button(host, null, 0).apply {
            isAllCaps = false
            text = str(title)
            textSize = 16f
            minHeight = dp(54)
            setPadding(dp(18), dp(12), dp(18), dp(12))
            gravity = Gravity.CENTER
            typeface = Typeface.create("sans-serif-medium", Typeface.NORMAL)
            setTextColor(tint)
            if (icon != 0) {
                val drawable = host.getDrawable(icon)?.mutate()?.apply { setTint(tint) }
                compoundDrawablePadding = dp(10)
                setCompoundDrawablesRelativeWithIntrinsicBounds(drawable, null, null, null)
            }
            pressable(if (primary) accent else if (destructive) color(R.color.dangerSoft) else soft, click)
        }
        place(button, top)
        return button
    }

    private fun LinearLayout.tool(icon: Int, title: Int, click: () -> Unit) {
        place(ImageView(host).apply {
            setImageResource(icon)
            setColorFilter(ink)
            setPadding(dp(13), dp(13), dp(13), dp(13))
            contentDescription = str(title)
            pressable(surface, click)
        }, width = dp(48), height = dp(48))
    }

    private fun LinearLayout.header(title: String, back: Boolean = false, refresh: Boolean = false) {
        row(4) {
            if (back) tool(R.drawable.ic_back, R.string.back) { host.back() }
            else icon(R.drawable.furai, 42, null)
            gap(12)
            place(TextView(host).apply {
                text = title
                textSize = if (back) 20f else 21f
                setTextColor(ink)
                letterSpacing = if (back) 0f else .055f
                typeface = Typeface.DEFAULT_BOLD
                if (Build.VERSION.SDK_INT >= 28) isAccessibilityHeading = true
            }, width = 0, weight = 1f)
            if (refresh) tool(R.drawable.ic_refresh, R.string.refresh) { host.refresh() }
        }
    }

    private fun LinearLayout.link(icon: Int, title: String, detail: String = "", click: () -> Unit) {
        row(10) {
            pressable(surface, click)
            minimumHeight = dp(64)
            setPadding(dp(17), dp(13), dp(15), dp(13))
            icon(icon)
            gap(13)
            place(LinearLayout(host).apply {
                orientation = LinearLayout.VERTICAL
                label(title, 16, bold = true)
                if (detail.isNotBlank()) label(detail, 13, muted, top = 2)
            }, width = 0, weight = 1f)
            gap(6)
            icon(R.drawable.ic_arrow, 20, muted)
        }
    }

    private fun landscape(content: LinearLayout.() -> Unit) = object : FrameLayout(host) {
        private val clip = Path()
        override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
            super.onSizeChanged(w, h, oldw, oldh)
            val r = dp(24).toFloat()
            clip.reset()
            clip.addRoundRect(0f, 0f, w.toFloat(), h.toFloat(), r, r, Path.Direction.CW)
        }
        override fun dispatchDraw(canvas: Canvas) {
            val save = canvas.save()
            canvas.clipPath(clip)
            super.dispatchDraw(canvas)
            canvas.restoreToCount(save)
        }
    }.apply {
        background = tile(0xff0a3942.toInt(), 24)
        addView(ImageView(host).apply {
            setImageResource(R.drawable.island)
            scaleType = ImageView.ScaleType.FIT_XY
            importantForAccessibility = View.IMPORTANT_FOR_ACCESSIBILITY_NO
        }, MATCH_PARENT, MATCH_PARENT)
        addView(LinearLayout(host).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER_VERTICAL
            setPadding(dp(20), dp(20), dp(20), dp(20))
            minimumHeight = dp(190)
            content()
        }, MATCH_PARENT, WRAP_CONTENT)
    }

    fun checking() {
        reset()
        page.header(str(R.string.app_name))
        page.label(str(R.string.checking), 16, muted, top = 32, center = true)
    }

    fun welcome() {
        clearLocations()
        reset()
        with(page) {
            header(str(R.string.app_name))
            place(landscape {
                label("FURAI", 23, Color.WHITE, true).letterSpacing = .12f
                label("VPN", 15, 0xffabf4da.toInt(), true, top = 4).letterSpacing = .15f
            }, 22)
            label(str(R.string.welcome), 29, bold = true, top = 28)
            label(str(R.string.welcome_note), 17, muted, top = 9)
            button(R.string.sign_in, R.drawable.ic_send, primary = true, top = 24) { host.beginLogin() }
            label(str(R.string.private_login), 14, muted, top = 13, center = true)
            card(28) { label(str(R.string.account_only), 14, muted) }
        }
    }

    fun confirm(prompt: LoginPrompt) {
        reset()
        with(page) {
            header(str(R.string.app_name))
            label(str(R.string.compare), 28, bold = true, top = 28)
            label(str(R.string.compare_note), 16, muted, top = 10)
            card(22) {
                label(str(R.string.waiting), 15, muted, center = true)
                label(prompt.verificationCode.filter(Char::isDigit).chunked(4).joinToString(" "),
                    30, accent, true, 12, true).apply {
                    typeface = Typeface.MONOSPACE
                    importantForAutofill = View.IMPORTANT_FOR_AUTOFILL_NO
                    setAutoSizeTextTypeUniformWithConfiguration(18, 34, 1, android.util.TypedValue.COMPLEX_UNIT_SP)
                    maxLines = 1
                }
                timer = label("", 14, muted, top = 8, center = true)
            }
            button(R.string.telegram, R.drawable.ic_send, primary = true, top = 22) { host.openTelegram() }
            check = button(R.string.check_login, R.drawable.ic_refresh) { host.checkLogin() }
            button(R.string.cancel_login, destructive = true) { host.cancelLogin() }
        }
        tick(prompt)
    }

    fun tick(prompt: LoginPrompt) {
        val time = String.format(Locale.ROOT, "%d:%02d", prompt.expiresIn / 60, prompt.expiresIn % 60)
        timer?.text = str(R.string.code_remaining, time)
        manualReady = prompt.nextCheckIn == 0
        check?.apply {
            text = if (manualReady) str(R.string.check_login) else str(R.string.next_check, prompt.nextCheckIn)
            isEnabled = manualReady && !busy
            alpha = if (isEnabled) 1f else .56f
        }
    }

    fun unavailable() {
        reset()
        with(page) {
            header(str(R.string.app_name))
            label(str(R.string.refresh_failed), 22, bold = true, top = 24)
            button(R.string.try_again, R.drawable.ic_refresh, primary = true) { host.refresh() }
            button(R.string.sign_out, R.drawable.ic_logout, destructive = true) { host.signOut() }
        }
    }

    private fun date(seconds: Long, pattern: String = "d MMM yyyy, HH:mm"): String =
        if (seconds !in 1..253402300799L) "—"
        else DateTimeFormatter.ofPattern(pattern, locale).withZone(ZoneId.systemDefault())
            .format(Instant.ofEpochSecond(seconds))

    private fun number(value: Double) = NumberFormat.getNumberInstance(locale).apply {
        maximumFractionDigits = 2
    }.format(value)

    private fun bytes(value: Long): String {
        val gb = 1024.0 * 1024 * 1024
        return when {
            value in 1L..1023L -> str(R.string.bytes, value)
            value in 1024L..1048575L -> str(R.string.kb, number(value / 1024.0))
            value in 1048576L until gb.toLong() -> str(R.string.mb, number(value / (1024.0 * 1024)))
            else -> str(R.string.gb, number(value / gb))
        }
    }

    private fun LinearLayout.meter(title: Int, text: String, used: Long, limit: Long, top: Int = 0) {
        label(str(title), 14, muted, top = top)
        label(text, 18, bold = true, top = 3)
        if (limit > 0) {
            val amount = (used.toDouble() / limit).coerceIn(0.0, 1.0)
            val track = LinearLayout(host).apply {
                orientation = LinearLayout.HORIZONTAL
                background = tile(line, 6)
                weightSum = 1f
                if (amount > 0.0) place(View(host).apply {
                    background = tile(if (amount >= 1) danger else accent, 6)
                }, width = 0, height = MATCH_PARENT, weight = amount.toFloat())
            }
            place(track, 10, height = dp(7))
        }
    }

    private fun LinearLayout.hero(account: Account, now: Long) {
        val state = account.state(now)
        val title = when (state) {
            AccessState.NEW -> R.string.no_plan
            AccessState.ACTIVE -> R.string.days_remaining
            AccessState.VIP -> R.string.vip
            AccessState.PREPARING -> R.string.preparing
            AccessState.EXPIRED -> R.string.ended
            AccessState.GRACE -> R.string.grace
            AccessState.TELEGRAM_ONLY -> R.string.limited
            AccessState.BLOCKED -> R.string.blocked
            AccessState.TRAFFIC_LIMIT -> R.string.traffic_over
        }
        val end = when (state) {
            AccessState.ACTIVE -> str(R.string.until, date(account.expiresAt, "d MMM yyyy"))
            AccessState.GRACE -> str(R.string.until, date(account.graceUntil, "d MMM HH:mm"))
            AccessState.TELEGRAM_ONLY -> str(R.string.until, date(account.telegramUntil, "d MMM HH:mm"))
            AccessState.EXPIRED -> str(R.string.ended_on, date(account.expiresAt, "d MMM yyyy"))
            else -> ""
        }
        val plan = if (locale.language == "ru") account.plan else account.englishPlan
        place(landscape {
            val light = 0xffc2f6e4.toInt()
            // Reserve the bright side of the illustration for the mountain.
            setPaddingRelative(dp(18), dp(16), (host.resources.displayMetrics.widthPixels * .40).toInt()
                .coerceAtMost(dp(215)), dp(16))
            if (plan.isNotBlank()) label(plan, 15, light, true).apply {
                maxLines = 2
                ellipsize = TextUtils.TruncateAt.END
            }
            if (state == AccessState.ACTIVE) {
                label(account.daysRemaining(now).toString(), 44, Color.WHITE, true, 4)
                label(str(title), 15, light)
            } else {
                label(str(title), 21, Color.WHITE, true, 12)
            }
            if (end.isNotEmpty()) label(end, 14, Color.WHITE, true, 12)
        }, 14)
    }

    private fun LinearLayout.shop(account: Account, target: ShopSection, title: Int, primary: Boolean = false) {
        val url = target.link(account.bot) ?: return
        button(title, R.drawable.ic_send, primary) { host.openShop(url) }
    }

    fun overview(account: Account, now: Long, updated: Long) {
        clearLocations()
        reset()
        with(page) {
            header(str(R.string.app_name), refresh = true)
            if (account.name.isNotBlank()) label(account.name, 18, bold = true, top = 12)
            hero(account, now)
            if (account.preparing) label(str(R.string.pending_note), 15, muted, top = 14)
            when {
                account.canImport(now) -> shop(account, ShopSection.SETUP, R.string.connect_device, true)
                account.state(now) == AccessState.NEW -> shop(account, ShopSection.PLANS, R.string.choose_plan, true)
                account.state(now) == AccessState.BLOCKED -> Unit
                account.preparing -> shop(account, ShopSection.PLANS, R.string.payment_pending, true)
                else -> shop(account, ShopSection.PLANS, R.string.manage, true)
            }
            if (account.state(now) !in setOf(AccessState.NEW, AccessState.PREPARING)) {
                card {
                    meter(R.string.traffic, if (account.limit > 0)
                        str(R.string.usage, bytes(account.traffic), bytes(account.limit))
                        else bytes(account.traffic) + " · " + str(R.string.unlimited),
                        account.traffic, account.limit)
                    account.dailyBalance(now)?.let { label(str(R.string.daily_balance, bytes(it)), 14, accent, top = 9) }
                    if (account.extraLimit > 0) meter(R.string.extra, str(R.string.usage, bytes(account.extra),
                        bytes(account.extraLimit)), account.extra, account.extraLimit, 16)
                }
            }
            link(R.drawable.ic_device, str(R.string.devices), capacity(account)) { host.navigate(Page.DEVICES) }
            link(R.drawable.ic_globe, str(R.string.locations_count, account.locations.size)) { host.navigate(Page.LOCATIONS) }
            link(R.drawable.ic_shield, str(R.string.sessions), str(R.string.device_session)) { host.navigate(Page.SESSIONS) }
            link(R.drawable.ic_key, str(R.string.diagnostics), str(R.string.diagnostic_hint)) { host.navigate(Page.DIAGNOSTICS) }
            account.loyalty?.let { tier ->
                card {
                    label(str(R.string.tier), 14, muted)
                    label(if (tier.discount > 0) str(R.string.discount, tier.name, tier.discount)
                        else tier.name, 18, bold = true, top = 5)
                    if (tier.nextName.isNotBlank()) label(str(R.string.next_tier, number(tier.remaining),
                        tier.currency, tier.nextName), 14, muted, top = 6)
                }
            }
            if (account.state(now) in setOf(AccessState.ACTIVE, AccessState.GRACE)) {
                shop(account, ShopSection.PLANS, R.string.renew)
            }
            val support = ShopSection.SUPPORT.link(account.bot)
            if (support != null) link(R.drawable.ic_support, str(R.string.support)) { host.openShop(support) }
            else label(str(R.string.open_bot_hint), 15, muted, top = 16)
            button(R.string.sign_out, R.drawable.ic_logout, destructive = true) { host.signOut() }
            label(str(R.string.last_sync, date(updated, "HH:mm")), 13, muted, top = 14, center = true)
        }
    }

    private fun capacity(account: Account) = when {
        account.deviceLimit > 0 -> str(R.string.usage, account.devices.size.toString(), account.deviceLimit.toString())
        account.plan.isBlank() -> account.devices.size.toString()
        else -> account.devices.size.toString() + " · " + str(R.string.unlimited)
    }

    private fun LinearLayout.deviceRow(device: DeviceInfo, account: Account) {
        card {
            if (account.isCurrent(device)) label(str(R.string.this_phone), 14, accent, true)
            label(device.name.ifBlank { str(R.string.device) }, 17, bold = true)
            val info = listOf(device.model, device.platform, device.app)
                .filter { it.isNotBlank() && it != device.name }.distinct().joinToString(" · ")
            if (info.isNotBlank()) label(info, 14, muted, top = 5)
            if (device.importedAt > 0) label(str(R.string.device_import, date(device.importedAt)), 13, muted, top = 6)
        }
    }

    fun devices(account: Account, now: Long) {
        reset()
        with(page) {
            header(str(R.string.devices), back = true, refresh = true)
            val removedHere = account.removedHere
            val full = account.fullForThisPhone
            card(18) {
                if (account.canImport(now)) {
                    meter(R.string.devices, capacity(account), account.devices.size.toLong(), account.deviceLimit)
                }
                label(str(R.string.members_note), 14, muted, top = 12)
                if (account.canImport(now)) {
                    if (account.limit > 0 && account.remaining == 0L) label(str(R.string.traffic_over), 14, danger, top = 10)
                    else if (removedHere || full) label(str(if (removedHere) R.string.restore_first else R.string.slot_full),
                        14, danger, top = 10)
                    else button(R.string.verify_delivery, R.drawable.ic_key, primary = true) { host.verify() }
                }
            }
            shop(account, ShopSection.DEVICES, R.string.manage_devices)
            if (account.devices.isEmpty()) label(str(R.string.no_devices), 15, muted, top = 24, center = true)
            account.devices.forEach { deviceRow(it, account) }
            if (account.removed.isNotEmpty()) label(str(R.string.removed_devices), 17, bold = true, top = 22)
            account.removed.forEach { deviceRow(it, account) }
        }
    }

    fun diagnostics(account: Account, now: Long) {
        reset()
        val status = account.setupStatus(now)
        val advice = when (status) {
            SetupStatus.BLOCKED -> R.string.blocked
            SetupStatus.PLAN -> R.string.check_plan
            SetupStatus.WAIT -> R.string.pending_note
            SetupStatus.TRAFFIC -> R.string.traffic_over
            SetupStatus.RESTORE -> R.string.restore_first
            SetupStatus.FULL -> R.string.slot_full
            SetupStatus.IMPORT -> R.string.no_phone_import
            SetupStatus.NO_CHECK -> R.string.no_verification
            SetupStatus.OUTAGE -> R.string.some_unavailable
            SetupStatus.READY -> R.string.settings_ready
        }
        with(page) {
            header(str(R.string.diagnostics), back = true, refresh = true)
            card(18) {
                label(str(R.string.next_action), 14, if (status == SetupStatus.READY) accent else muted, true)
                label(str(advice), 17, bold = true, top = 6)
            }
            if (account.canImport(now)) {
                card {
                    label(str(R.string.this_phone), 14, muted)
                    val receipt = account.receivedHere
                    label(if (receipt > 0) str(R.string.device_import, date(receipt)) else str(R.string.phone_pending),
                        16, bold = true, top = 4)
                    label(str(R.string.slots_used, capacity(account)), 14, muted, top = 9)
                    if (account.limit > 0) label(str(R.string.balance, bytes(account.remaining)), 14, muted, top = 6)
                    account.dailyBalance(now)?.let { label(str(R.string.daily_balance, bytes(it)), 14, accent, top = 6) }
                }
                val locations = account.availableLocations()
                val verified = locations.count { it.state(now) == LocationState.VERIFIED }
                link(R.drawable.ic_globe, str(R.string.locations), str(R.string.checked_count, verified, locations.size)) {
                    host.navigate(Page.LOCATIONS)
                }
            }
            label(str(R.string.diagnostics_note), 14, muted, top = 13)
            when (status) {
                SetupStatus.BLOCKED -> shop(account, ShopSection.SUPPORT, R.string.support, true)
                SetupStatus.PLAN, SetupStatus.TRAFFIC -> shop(account, ShopSection.PLANS, R.string.manage, true)
                SetupStatus.RESTORE, SetupStatus.FULL -> shop(account, ShopSection.DEVICES, R.string.manage_devices, true)
                SetupStatus.IMPORT -> shop(account, ShopSection.SETUP, R.string.connect_device, true)
                SetupStatus.WAIT -> button(R.string.refresh, R.drawable.ic_refresh, primary = true) { host.refresh() }
                SetupStatus.OUTAGE -> shop(account, ShopSection.LOCATIONS, R.string.location_map, true)
                else -> Unit
            }
            if (account.bot.isBlank() || ShopSection.DIAGNOSTICS.link(account.bot) == null)
                label(str(R.string.open_bot_hint), 15, muted, top = 16)
            else shop(account, ShopSection.DIAGNOSTICS, R.string.check_in_shop,
                status == SetupStatus.READY || status == SetupStatus.NO_CHECK)
        }
    }

    private fun LinearLayout.locationTabs() {
        row(14) {
            LocationMode.entries.forEachIndexed { i, option ->
                if (i != 0) gap(5)
                val selected = mode == option
                place(Button(host, null, 0).apply {
                    text = str(option.title)
                    textSize = 13f
                    isAllCaps = false
                    gravity = Gravity.CENTER
                    minHeight = dp(48)
                    minWidth = 0
                    setPadding(dp(4), dp(9), dp(4), dp(9))
                    setTextColor(if (selected) color(R.color.onAccent) else ink)
                    isSelected = selected
                    pressable(if (selected) accent else surface) {
                        if (!selected) {
                            mode = option
                            search = ""
                            host.navigate(Page.LOCATIONS)
                        }
                    }
                }, width = 0, weight = if (option == LocationMode.ALL) .72f else 1.15f)
            }
        }
    }

    private fun LinearLayout.locationSearch(update: () -> Unit) {
        row(12) {
            val field = EditText(host).apply {
                isSaveEnabled = false
                isSingleLine = true
                inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS
                imeOptions = EditorInfo.IME_ACTION_DONE or EditorInfo.IME_FLAG_NO_EXTRACT_UI
                filters = arrayOf(android.text.InputFilter.LengthFilter(64))
                hint = str(R.string.search_locations)
                setText(search)
                setSelection(text.length)
                textSize = 15f
                setTextColor(ink)
                setHintTextColor(muted)
                background = tile(surface, 15)
                setPadding(dp(13), dp(9), dp(13), dp(9))
                minHeight = dp(48)
                isEnabled = !busy
                actions.add(this)
                addTextChangedListener(object : TextWatcher {
                    override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
                    override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) = Unit
                    override fun afterTextChanged(s: Editable?) {
                        search = s?.toString().orEmpty()
                        update()
                    }
                })
            }
            place(field, width = 0, weight = 1f)
            gap(6)
            place(Button(host, null, 0).apply {
                text = "×"
                textSize = 23f
                setTextColor(muted)
                setPadding(0, 0, 0, 0)
                gravity = Gravity.CENTER
                contentDescription = str(R.string.clear_locations)
                pressable(surface) { field.text.clear() }
            }, width = dp(48), height = dp(48))
        }
    }

    private fun LinearLayout.countryCards(
        account: Account, countries: List<LocationCountry>, register: (View, String, String) -> Unit
    ) {
        val official = account.comparisonEnabled(BuildConfig.FURAI_ORIGIN)
        label(str(R.string.countries_info), 14, muted, top = 14)
        if (countries.isEmpty()) return
        val choosing = official && countries.size >= 2
        label(str(if (choosing) R.string.countries_tip else R.string.country_more), 14, muted, top = 6)
        val status = if (choosing) label("", 15, accent, true, top = 11).apply {
            accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
        } else null
        val open = if (choosing) button(R.string.country_action, R.drawable.ic_arrow, primary = true) {
            host.compareCountries(account, picked.toList())
        } else null
        val cards = linkedMapOf<String, Pair<LinearLayout, TextView>>()
        fun refresh() {
            status?.text = if (availabilityChanged) str(R.string.countries_changed)
                else str(R.string.countries_picked, picked.size, picked.joinToString(" · "))
            open?.visibility = if (picked.size in 2..4 && !availabilityChanged) View.VISIBLE else View.GONE
            for ((code, views) in cards) {
                val (row, mark) = views
                row.isSelected = code in picked
                val fill = if (row.isSelected) soft else surface
                row.background = RippleDrawable(ColorStateList.valueOf(0x224A928B), tile(fill, 16), tile(Color.WHITE, 16))
                mark.text = if (!choosing) "›" else if (row.isSelected) "✓" else "+"
            }
        }
        for (item in countries) {
            val code = item.code
            val title = LocationCountry.name(code, locale)
            val count = str(R.string.country_count, item.verified)
            val load = item.lightest?.let { str(R.string.country_load, it) }
            val row = LinearLayout(host).apply {
                gravity = Gravity.CENTER_VERTICAL
                minimumHeight = dp(66)
                setPadding(dp(13), dp(10), dp(13), dp(10))
                contentDescription = listOf(title, count, item.lightest?.let { str(R.string.location_load, it) }
                    ?: str(R.string.no_load)).joinToString(", ")
                place(TextView(host).apply {
                    text = LocationCountry.flag(code)
                    textSize = 21f
                    setTextColor(ink)
                }, width = dp(36))
                gap(6)
                place(LinearLayout(host).apply {
                    orientation = LinearLayout.VERTICAL
                    label(title, 16, bold = true)
                    label(count, 13, muted, top = 2)
                }, width = 0, weight = 1f)
                gap(6)
                place(TextView(host).apply {
                    text = load ?: "—"
                    textSize = 15f
                    typeface = Typeface.DEFAULT_BOLD
                    setTextColor(ink)
                }, width = WRAP_CONTENT)
                gap(9)
                pressable(surface) {
                    if (!choosing) {
                        mode = LocationMode.CHECKED
                        search = code
                        host.navigate(Page.LOCATIONS)
                    } else if (code !in picked && picked.size == 4) {
                        status?.text = str(R.string.country_limit)
                    } else {
                        if (!picked.remove(code)) picked.add(code)
                        availabilityChanged = false
                        refresh()
                    }
                }
            }
            val mark = TextView(host).apply {
                textSize = 18f
                gravity = Gravity.CENTER
                setTextColor(accent)
            }
            row.place(mark, width = dp(20))
            cards[code] = row to mark
            place(row, top = 8)
            register(row, code, "")
        }
        refresh()
    }

    fun locations(account: Account, now: Long) {
        reset()
        val groups = account.comparisonCountries(now)
        if (!account.comparisonEnabled(BuildConfig.FURAI_ORIGIN)) picked.clear()
        if (!groups.map { it.code }.containsAll(picked)) {
            picked.clear()
            availabilityChanged = true
        }
        with(page) {
            header(str(R.string.locations), back = true, refresh = true)
            if (account.locations.isEmpty()) {
                label(str(R.string.no_locations), 15, muted, top = 16)
                shop(account, ShopSection.LOCATIONS, R.string.location_map)
                return
            }
            locationTabs()
            val rows = mutableListOf<Triple<View, String, String>>()
            val empty = TextView(host).apply {
                setTextColor(muted)
                textSize = 15f
                gravity = Gravity.CENTER
                accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
            }
            fun filter() {
                val matches = LocationCountry.search(search)
                var hits = 0
                for ((row, code, city) in rows) {
                    val include = matches(code, city)
                    row.visibility = if (include) View.VISIBLE else View.GONE
                    if (include) hits++
                }
                empty.visibility = if (hits > 0) View.GONE else View.VISIBLE
                empty.text = str(if (rows.isEmpty()) R.string.no_fresh else R.string.no_matches)
            }
            if (account.locations.size > 4 || search.isNotEmpty()) locationSearch(::filter)
            if (mode == LocationMode.COUNTRIES) {
                countryCards(account, groups) { row, code, name -> rows.add(Triple(row, code, name)) }
            } else {
                val visible = if (mode == LocationMode.CHECKED)
                    account.availableLocations().filter { it.state(now) == LocationState.VERIFIED }
                        .sortedBy { it.loadPercent(now) ?: 101 } else account.locations
                label(str(R.string.locations_note), 15, muted, top = 16)
                visible.forEach { location ->
                    val (info, tint) = when (location.state(now)) {
                        LocationState.MAINTENANCE -> str(R.string.maintenance, date(location.maintenanceEnd)) to muted
                        LocationState.UNAVAILABLE -> str(R.string.unavailable) to danger
                        LocationState.VERIFIED -> str(R.string.recently_verified) to accent
                        LocationState.UNKNOWN -> str(R.string.unverified) to muted
                    }
                    card {
                        val country = LocationCountry.name(location.country, locale)
                        label(listOf(country, location.name).filter(String::isNotBlank).distinct().joinToString(" · "),
                            17, bold = true)
                        label(info, 14, tint, top = 5)
                        location.loadPercent(now)?.let { label(str(R.string.location_load, it), 14, muted, top = 4) }
                        account.alternative(location, now)?.let { label(str(R.string.alternate, it.name), 14, top = 4) }
                        if (location.metered) label(str(R.string.metered), 13, muted, top = 4)
                        rows.add(Triple(this, location.country, location.name))
                    }
                }
            }
            place(empty, top = 17)
            filter()
            shop(account, ShopSection.LOCATIONS, R.string.location_map)
        }
    }

    fun sessions(account: Account, entries: List<SessionInfo>?) {
        reset()
        with(page) {
            header(str(R.string.sessions), back = true, refresh = true)
            if (entries == null) {
                label(str(R.string.no_session_data), 15, muted, top = 24)
                button(R.string.try_again) { host.refresh() }
                return
            }
            label(if (entries.isEmpty()) str(R.string.session_empty) else str(R.string.session_count, entries.size),
                16, bold = true, top = 18)
            label(str(R.string.session_warning), 14, muted, top = 8)
            entries.forEach { session ->
                card {
                    val device = account.devices.find { it.id == session.deviceId }
                    if (session.current) label(str(R.string.this_phone), 14, accent, true)
                    label(device?.name?.ifBlank { null } ?: session.name, 18, bold = true, top = 4)
                    if (device != null && device.name != session.name) label(session.name, 14, muted, top = 3)
                    label(str(R.string.session_created, date(session.createdAt)), 14, muted, top = 10)
                    label(str(R.string.session_used, date(session.lastUsedAt)), 14, muted, top = 4)
                    label(str(R.string.session_expiry, date(session.expiresAt)), 14, muted, top = 4)
                    button(R.string.end_session, destructive = true) { host.revoke(session) }
                }
            }
            button(R.string.end_all, R.drawable.ic_logout, destructive = true) { host.revoke(null) }
        }
    }
}
