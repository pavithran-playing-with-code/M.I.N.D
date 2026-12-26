plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "ai.mind.app"
    compileSdk = 36

    defaultConfig {
        applicationId = "ai.mind.app"
        minSdk = 26          // Android 8: notification channels and the keystore both need it
        targetSdk = 36
        versionCode = 11
        versionName = "1.11"
    }
    buildFeatures { buildConfig = true }   // (so the app can tell a test build from the real one)

    buildTypes {
        release {
            isMinifyEnabled = false   // (a tiny app: shrinking only makes crashes harder to read)
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("com.squareup.okhttp3:okhttp:4.12.0")
    implementation("androidx.biometric:biometric:1.1.0")
    // reads the QR code on the laptop screen; nothing of Google's, works with no internet
    implementation("com.journeyapps:zxing-android-embedded:4.3.0")
}
