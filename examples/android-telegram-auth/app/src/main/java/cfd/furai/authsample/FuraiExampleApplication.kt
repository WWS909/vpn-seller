package cfd.furai.authsample

import android.app.Application
import android.net.ConnectivityManager
import android.os.SystemClock

class FuraiExampleApplication : Application() {
    lateinit var auth: FuraiAuth
        internal set

    override fun onCreate() {
        super.onCreate()
        // Point a preview build at your isolated HTTPS staging deployment before testing.
        // Never accept this origin from an Intent, QR code, server response or user-entered URL.
        val origin = BuildConfig.FURAI_ORIGIN
        val policy = EndpointPolicy(origin)
        val network = getSystemService(ConnectivityManager::class.java)
        val api = HttpsMobileApi(policy) { network?.activeNetwork != null }
        auth = FuraiAuth(api, KeystoreCredentialStore(this, origin), object : Clock {
            override fun elapsedMs() = SystemClock.elapsedRealtime()
            override fun epochSeconds() = System.currentTimeMillis() / 1000
        }, policy)
    }
}
