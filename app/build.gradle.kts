plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
    id("com.chaquo.python")
}

android {
    namespace = "com.manekdm13.jarvis"
    compileSdk = 36

    defaultConfig {
        // Match the original JARVIS package so a correctly signed release upgrades in place.
        applicationId = "com.manekdm13.jarvis"
        minSdk = 26
        targetSdk = 36
        val versionNameValue = providers.gradleProperty("jarvisVersionName")
            .orElse("0.3.3").get()
        val versionParts = versionNameValue.split(".")
        require(
            versionParts.size == 3 &&
                versionParts.all { it.matches(Regex("0|[1-9][0-9]*")) } &&
                (versionParts[0].toIntOrNull() ?: Int.MAX_VALUE) in 0..9_999 &&
                (versionParts[1].toIntOrNull() ?: Int.MAX_VALUE) in 0..99 &&
                (versionParts[2].toIntOrNull() ?: Int.MAX_VALUE) in 0..99
        ) {
            "jarvisVersionName must be MAJOR.MINOR.PATCH with major 0..9999 and minor/patch 0..99."
        }
        versionCode = versionParts[0].toInt() * 10_000 +
            versionParts[1].toInt() * 100 +
            versionParts[2].toInt()
        versionName = versionNameValue
        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"
        ndk {
            // The owner target is ARM64; x86_64 keeps the CI emulator supported.
            abiFilters += listOf("arm64-v8a", "x86_64")
        }
    }

    signingConfigs {
        create("release") {
            val storePath = System.getenv("JARVIS_STORE_FILE")
            if (!storePath.isNullOrBlank()) {
                storeFile = file(storePath)
                storePassword = System.getenv("JARVIS_STORE_PASSWORD")
                keyAlias = System.getenv("JARVIS_KEY_ALIAS")
                keyPassword = System.getenv("JARVIS_KEY_PASSWORD")
            }
        }
    }

    buildTypes {
        getByName("release") {
            isMinifyEnabled = false
            if (!System.getenv("JARVIS_STORE_FILE").isNullOrBlank()) {
                signingConfig = signingConfigs.getByName("release")
            }
        }
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

}

kotlin {
    compilerOptions {
        jvmTarget.set(org.jetbrains.kotlin.gradle.dsl.JvmTarget.fromTarget("17"))
    }
}

chaquopy {
    defaultConfig {
        // Python is bundled in the APK; use only the standard library in this foundation.
        version = "3.13"
        // Compile app sources to bytecode at build time. CI and local builders
        // must provide this exact Python minor version; never silently defer to
        // device-side source compilation with slower startup and larger storage.
        buildPython("python3.13")
        pyc {
            src = true
        }
    }
}

dependencies {
    implementation(platform("androidx.compose:compose-bom:2025.10.00"))
    implementation("androidx.activity:activity-compose:1.11.0")
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.9.4")
    implementation("androidx.core:core-ktx:1.17.0")
    implementation("androidx.work:work-runtime-ktx:2.10.1")
    implementation("com.google.ai.edge.litertlm:litertlm-android:0.21.0")
    constraints {
        implementation("com.google.guava:guava:33.7.2-android") {
            version { strictly("33.7.2-android") }
            because("Pins the reviewed, patched Guava version for LiteRT-LM; fail the build on an incompatible request.")
        }
    }

    testImplementation("junit:junit:4.13.2")

    androidTestImplementation(platform("androidx.compose:compose-bom:2025.10.00"))
    androidTestImplementation("androidx.compose.ui:ui-test-junit4")
    androidTestImplementation("androidx.test.ext:junit:1.2.1")
    androidTestImplementation("androidx.test:runner:1.6.2")
    androidTestImplementation("androidx.test:rules:1.6.1")
    androidTestImplementation("androidx.test.espresso:espresso-core:3.6.1")
    debugImplementation("androidx.compose.ui:ui-tooling")
    debugImplementation("androidx.compose.ui:ui-test-manifest")
}
