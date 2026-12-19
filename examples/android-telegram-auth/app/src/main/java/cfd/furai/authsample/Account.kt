package cfd.furai.authsample

import java.util.Base64
import org.json.JSONArray
import org.json.JSONObject

/** Fixed *navigation* requests. No API credentials, identifiers or actions in a bot URL. */
internal enum class ShopSection(val route: String) {
    PLANS("sub"), DEVICES("devs"), SETUP("connect"), SUPPORT("support");

    fun link(username: String): String? {
        if (!Regex("[A-Za-z0-9_]{5,32}").matches(username)) return null
        return "https://t.me/$username?start=mobile_$route"
    }
}

internal enum class AccessState {
    NEW, PREPARING, ACTIVE, GRACE, TELEGRAM_ONLY, EXPIRED, TRAFFIC_LIMIT, BLOCKED, VIP
}

internal enum class LocationState { MAINTENANCE, UNAVAILABLE, VERIFIED, UNKNOWN }

private fun JSONObject.label(key: String): String =
    if (isNull(key)) "" else optString(key).trim().take(160)

private fun JSONObject.count(key: String) = optLong(key).coerceAtLeast(0)

private fun <T> JSONArray?.objects(parse: (JSONObject) -> T): List<T> {
    val items = this ?: return emptyList()
    return (0 until items.length()).mapNotNull { i -> items.optJSONObject(i)?.let(parse) }
}

internal class DeviceInfo(it: JSONObject) {
    val id = it.count("id")
    val model = it.label("model")
    val name = it.label("nickname").ifBlank { model.ifBlank { it.label("app") } }
    val platform = listOf(it.label("os"), it.label("os_version")).filter(String::isNotEmpty).joinToString(" ")
    val app = it.label("app")
    val importedAt = it.count("last_import_at")
}

internal class SessionInfo(it: JSONObject) {
    val id = it.label("id").also { value ->
        if (!Regex("[0-9a-f]{32}").matches(value)) throw ProtocolFailure()
    }
    val name = it.label("device_name")
    val deviceId = it.count("device_id")
    val current = it.optBoolean("current")
    val createdAt = it.count("created_at")
    val lastUsedAt = it.count("last_used_at")
    val expiresAt = it.count("expires_at")

    companion object {
        fun list(rows: JSONArray): List<SessionInfo> =
            rows.objects(::SessionInfo).sortedWith(compareByDescending<SessionInfo> { it.current }.thenByDescending { it.lastUsedAt })
    }
}

internal class LocationInfo(it: JSONObject) {
    val name = it.label("name")
    val country = it.label("country").uppercase().takeIf { code -> Regex("[A-Z]{2}").matches(code) }.orEmpty()
    val alternate = it.label("alternate")
    val maintenanceEnd = it.count("maintenance_until")
    private val maintenanceStart = it.count("maintenance_from")
    private val unavailable = it.optBoolean("down") || it.optBoolean("incident")
    private val verifiedUntil = it.count("vpn_verified_until")
    val metered = it.optBoolean("bypass")

    fun state(now: Long): LocationState = when {
        maintenanceStart > 0 && now in maintenanceStart until maintenanceEnd -> LocationState.MAINTENANCE
        unavailable -> LocationState.UNAVAILABLE
        verifiedUntil > now -> LocationState.VERIFIED
        else -> LocationState.UNKNOWN
    }
}

internal class LoyaltyInfo(json: JSONObject, current: JSONObject) {
    val name = current.label("name")
    val discount = current.optInt("percent").coerceIn(0, 100)
    val currency = json.label("currency")
    val nextName = json.optJSONObject("next")?.label("name").orEmpty()
    val remaining = ((json.optJSONObject("next")?.optDouble("threshold", 0.0) ?: 0.0) -
        json.optDouble("spent", 0.0)).coerceAtLeast(0.0)
}

/** Copy only display fields. Never retain the original API response in an Activity. */
internal class Account(json: JSONObject) {
    init {
        if (!json.has("active") || json.optJSONArray("devices") == null) throw ProtocolFailure()
    }

    val name = json.label("first_name").ifBlank { json.label("username") }
    val bot = json.label("bot_username")
    val plan = json.optJSONObject("plan")?.label("name").orEmpty()
    val englishPlan = json.optJSONObject("plan")?.label("name_en").orEmpty().ifBlank { plan }
    val expiresAt = json.count("expires_at")
    val graceUntil = json.count("grace_until")
    val telegramUntil = json.count("tg_only_until")
    val serverTime = json.count("server_time")
    val devices = json.optJSONArray("devices").objects(::DeviceInfo)
    val removed = json.optJSONArray("removed_devices").objects(::DeviceInfo)
    val deviceLimit = json.count("device_limit")
    val currentDevice = json.count("current_device_id")
    val traffic = json.count("traffic_used")
    val limit = json.count("traffic_limit")
    val extra = json.count("bypass_used")
    val extraLimit = json.count("bypass_limit")
    val locations = json.optJSONArray("locations").objects(::LocationInfo)
    val loyalty = json.optJSONObject("loyalty")?.let { tier ->
        tier.optJSONObject("current")?.let { LoyaltyInfo(tier, it) }
    }
    val preparing = json.optBoolean("subscription_preparing")
    private val blocked = json.optBoolean("blocked")
    private val trafficBlocked = json.optBoolean("traffic_blocked")
    private val vip = json.optBoolean("vip")
    private val active = json.optBoolean("active")

    fun state(now: Long): AccessState = when {
        blocked -> AccessState.BLOCKED
        trafficBlocked -> AccessState.TRAFFIC_LIMIT
        vip && active -> AccessState.VIP
        active && expiresAt > now -> AccessState.ACTIVE
        preparing -> AccessState.PREPARING
        graceUntil > now -> AccessState.GRACE
        telegramUntil > now -> AccessState.TELEGRAM_ONLY
        expiresAt > 0 -> AccessState.EXPIRED
        else -> AccessState.NEW
    }

    fun isCurrent(device: DeviceInfo) = currentDevice > 0 && device.id == currentDevice
    fun canImport(now: Long) = state(now) in setOf(AccessState.ACTIVE, AccessState.GRACE, AccessState.VIP)
    fun daysRemaining(now: Long) = ((expiresAt - now).coerceAtLeast(0) + 86_399) / 86_400
}

/** Count delivered records without exposing keys or interpreting them as a running tunnel.
 * VPN Seller also sends HTTP 200 for a message-only subscription (a special null VLESS row).
 */
internal fun subscriptionRecords(encoded: String): Int {
    val bytes = try { Base64.getDecoder().decode(encoded.trim()) } catch (_: IllegalArgumentException) {
        throw ProtocolFailure()
    }
    try {
        val notices = "vless://00000000-0000-0000-0000-000000000000@0.0.0.0:1?"
        val record = Regex("[a-zA-Z][a-zA-Z0-9+.-]{0,23}://\\S+")
        var count = 0
        var hasNotice = false
        for (line in bytes.toString(Charsets.UTF_8).lineSequence()) {
            if (line.isBlank()) continue
            if (line.startsWith(notices)) hasNotice = true
            else if (record.matches(line)) count++
            else throw ProtocolFailure()
        }
        if (count == 0 && !hasNotice) throw ProtocolFailure()
        return count
    } finally {
        bytes.fill(0)
    }
}
