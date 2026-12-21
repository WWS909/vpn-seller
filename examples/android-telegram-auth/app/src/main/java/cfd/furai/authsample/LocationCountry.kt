package cfd.furai.authsample

import java.util.Locale

/** A public summary. No panel addresses, server identifiers or subscription links. */
internal data class LocationCountry(val code: String, val verified: Int, val lightest: Int?) {
    companion object {
        val codes = Locale.getISOCountries().toSet() + "XK"
        private val ru = Locale.forLanguageTag("ru")

        fun flag(code: String) = if (code !in codes) "" else buildString {
            for (letter in code) appendCodePoint(0x1F1E6 + letter.code - 'A'.code)
        }

        fun name(code: String, locale: Locale) = when (code) {
            "" -> ""
            "XK" -> if (locale.language == "ru") "Косово" else "Kosovo"
            else -> Locale.Builder().setRegion(code).build().getDisplayCountry(locale)
        }

        fun search(query: String): (String, String) -> Boolean {
            val terms = query.trim().split(Regex("\\s+")).filter { it.isNotBlank() }
            if (terms.isEmpty()) return { _, _ -> true }
            return { code, label ->
                val fields = listOf(label, code, flag(code), name(code, ru), name(code, Locale.ENGLISH))
                terms.all { term ->
                    if (term.uppercase() in codes) code.equals(term, true)
                    else fields.any { it.contains(term, true) }
                }
            }
        }
    }
}
