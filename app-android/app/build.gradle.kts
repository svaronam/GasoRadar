plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "com.sergio.gasoradar"
    compileSdk = 35
    defaultConfig {
        applicationId = "com.sergio.gasoradar"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "1.2.0"
    }
    // Clave fija (GitHub Secrets): así cada APK nueva se instala encima de la anterior sin desinstalar.
    signingConfigs {
        create("gasoradar") {
            storeFile = file("gasoradar.keystore")
            storePassword = System.getenv("KEYSTORE_PASSWORD")
            keyAlias = "gasoradar"
            keyPassword = System.getenv("KEYSTORE_PASSWORD")
        }
    }
    buildTypes {
        getByName("debug") { signingConfig = signingConfigs.getByName("gasoradar") }
        release {
            isMinifyEnabled = false
            signingConfig = signingConfigs.getByName("gasoradar")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions { jvmTarget = "17" }
}

dependencies {
    implementation("androidx.core:core-ktx:1.13.1")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.swiperefreshlayout:swiperefreshlayout:1.1.0")
    implementation("com.google.android.material:material:1.12.0")
}
