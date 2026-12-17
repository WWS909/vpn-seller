package cfd.furai.authsample

import android.app.Application
import android.os.SystemClock

class FuraiExampleApplication : Application() {
    lateinit var auth: FuraiAuth
        private set

    override fun onCreate() {
        super.onCreate()
        // Point a preview build at your isolated HTTPS staging deployment before testing.
        // Never accept this origin from an Intent, QR code, server response or user-entered URL.
        val origin = "https://furai.cfd/"
        val policy = EndpointPolicy(origin)
        auth = FuraiAuth(HttpsMobileApi(policy), KeystoreCredentialStore(this, origin), object : Clock {
            override fun elapsedMs() = SystemClock.elapsedRealtime()
            override fun epochSeconds() = System.currentTimeMillis() / 1000
        }, policy)
    }
}
