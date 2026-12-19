package cfd.furai.authsample

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.Response
import okio.BufferedSink
import org.json.JSONObject

class ApiReply(val status: Int, val body: String, val retryAfterSeconds: Int = 3) {
    fun json(): JSONObject = try { JSONObject(body) } catch (_: Exception) { throw ProtocolFailure() }
    override fun toString() = "ApiReply(status=$status, body=[redacted])"
}

interface MobileApi {
    suspend fun request(method: String, path: String, json: JSONObject? = null, access: String? = null): ApiReply
}

/** No logging interceptor, HTTP cache, redirect, retry, custom CA or permissive verifier. */
class HttpsMobileApi(
    private val policy: EndpointPolicy,
    private val hasNetwork: () -> Boolean = { true },
) : MobileApi {
    private val client = OkHttpClient.Builder()
        .followRedirects(false)
        .followSslRedirects(false)
        .retryOnConnectionFailure(false)
        .callTimeout(25, TimeUnit.SECONDS)
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(15, TimeUnit.SECONDS)
        .cache(null)
        .build()

    override suspend fun request(method: String, path: String, json: JSONObject?, access: String?): ApiReply =
        withContext(Dispatchers.IO) {
            // Distinguish a known-offline device from an ambiguous lost reply.
            if (!hasNetwork()) throw Offline()
            val bytes = json?.toString()?.toByteArray(Charsets.UTF_8)
            // isOneShot also forbids OkHttp's HTTP 408/503 follow-up of consuming requests.
            val body = bytes?.let { data -> object : RequestBody() {
                override fun contentType() = "application/json; charset=utf-8".toMediaType()
                override fun contentLength() = data.size.toLong()
                override fun isOneShot() = true
                override fun writeTo(sink: BufferedSink) { sink.write(data) }
            } }
            val builder = Request.Builder().url(policy.api(path))
                .header("Accept", if (path.endsWith("/subscription")) "text/plain" else "application/json")
                .header("Cache-Control", "no-store")
                .header("User-Agent", "FURAI-Android/${BuildConfig.VERSION_NAME}")
                .method(method, body)
            if (access != null) builder.header("Authorization", "Bearer $access")
            try {
                client.newCall(builder.build()).execute().use { response ->
                    ApiReply(response.code, boundedBody(response),
                        response.header("Retry-After")?.toIntOrNull()?.coerceIn(1, 900) ?: 3)
                }
            } finally {
                bytes?.fill(0)
            }
        }

    private fun boundedBody(response: Response): String {
        val body = response.body ?: throw IOException("Empty response")
        val source = body.source()
        val maximum = 2L * 1024 * 1024
        if (source.request(maximum + 1) && source.buffer.size > maximum) throw IOException("Response too large")
        return source.readUtf8()
    }
}
