import java.io.File

plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("com.chaquo.python")
}

android {
    namespace = "com.tomeygeneral.elgrande"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.tomeygeneral.elgrande"
        minSdk = 26
        targetSdk = 35
        versionCode = 1830
        versionName = "0.18.30"

        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    signingConfigs {
        create("release") {
            val ksPath = System.getenv("EL_GRANDE_KEYSTORE_PATH")
            if (!ksPath.isNullOrBlank() && File(ksPath).isFile) {
                storeFile = File(ksPath)
                storePassword = System.getenv("EL_GRANDE_KEYSTORE_PASS") ?: "elgrande2026"
                keyAlias = System.getenv("EL_GRANDE_KEY_ALIAS") ?: "elgrande"
                keyPassword = System.getenv("EL_GRANDE_KEY_PASS") ?: "elgrande2026"
            }
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            isShrinkResources = false
            val ksPath = System.getenv("EL_GRANDE_KEYSTORE_PATH")
            signingConfig = if (!ksPath.isNullOrBlank() && File(ksPath).isFile) {
                signingConfigs.getByName("release")
            } else {
                signingConfigs.getByName("debug")
            }
        }
        debug {
            isMinifyEnabled = false
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }

    packaging {
        jniLibs {
            useLegacyPackaging = true
        }
    }
}

chaquopy {
    defaultConfig {
        version = "3.11"
        buildPython("python3")
        pyc {
            src = false
        }
        pip {
            install("flask==3.0.3")
            install("httpx==0.27.2")
            install("dnspython==2.7.0")
            install("python-dotenv==1.0.1")
            install("pillow")
            install("reportlab==4.2.5")
            install("tzdata")
        }
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.appcompat:appcompat:1.7.0")
    implementation("androidx.activity:activity-ktx:1.9.3")
    implementation("androidx.work:work-runtime-ktx:2.10.0")
    implementation("androidx.webkit:webkit:1.12.1")
}
