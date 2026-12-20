plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "cfd.furai.authsample"
    compileSdk = 35
    defaultConfig {
        applicationId = "cfd.furai.authsample"
        minSdk = 26
        targetSdk = 35
        versionCode = 2
        versionName = "0.2.0"
        val origin = providers.gradleProperty("furaiOrigin").orElse("https://furai.cfd/").get()
        require(Regex("https://[A-Za-z0-9.-]+(:[0-9]{1,5})?/?").matches(origin)) {
            "furaiOrigin must be a fixed HTTPS origin"
        }
        buildConfigField("String", "FURAI_ORIGIN", "\"${origin.trimEnd('/')}/\"")
        testInstrumentationRunner = "android.test.InstrumentationTestRunner"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
    buildFeatures { buildConfig = true }
    testOptions { unitTests.isIncludeAndroidResources = true }
}

dependencies {
    implementation("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.10.2")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    testImplementation("junit:junit:4.13.2")
    // Real JSON implementation for JVM tests instead of Android's stub jar.
    testImplementation("org.json:json:20250517")
    testImplementation("org.robolectric:robolectric:4.16.1")
}
