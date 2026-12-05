# El Grande for Android

Full standalone Android port of **El Grande** (`com.tomeygeneral.elgrande`, v0.18.30) — Desk, Jobs, POS, Invoices & PDFs, Inventory, Safe Count, Owner Vault, Email Templates, Prospects & Outreach, Business Email Logo uploader, Autopilot, Power Dialer, SMTP/IMAP live sending, and **on-device Local Qwen3 AI**.

Once installed on your phone, El Grande runs **100% locally forever** with **zero runtime dependency on GitHub**.

## Install on Your Android Phone

1. Download **`El-Grande-Android-v0.18.30.apk`** from the [Latest Release](https://github.com/TomeyGeneralCompany/el-grande-android/releases/latest) on your phone and tap to install (allow "Install unknown apps" for your browser/Files app if prompted).
2. Open **El Grande**, tap the **Local AI** tab in the bottom bar:
   - Tap **Download Qwen3 1.7B** (~1.1 GB, fast on 4–6 GB phones) or **Download Qwen3 4B** (~2.5 GB, desktop quality on 8 GB+ phones) **once**, OR import a `.gguf` model from your phone's Downloads folder, OR optionally point to a shop laptop running Ollama on your Wi-Fi.
   - Tap **Allow Unrestricted Background Running** so Android keeps your foreground service and 15-minute Autopilot active without killing the app.
3. Open **Settings** to save your Gmail SMTP/IMAP credentials and business website, upload your **Business Email Logo** & **Email Templates** in **Prospects**, and hit **Start Autopilot**.

## Architecture

- **Embedded Python 3.11 (Chaquopy)** running the exact El Grande Desk (`127.0.0.1:8765`), Qwen Controller (`127.0.0.1:8766`), Prospects & Outreach (`127.0.0.1:5050`), and Ollama Loopback Bridge (`127.0.0.1:11434`) inside private app storage (`context.filesDir`).
- **On-device Qwen3 Engine**: Statically linked ARM64 `llama-server` (`libllama_server.so`) launched locally on `127.0.0.1:11435` with automatic chat/prefill translation through the loopback bridge.
- **Always-on Persistence**: Android `ForegroundService` (`START_STICKY`) + `WorkManager` 15-minute periodic autopilot + `BootReceiver` auto-start after phone reboot.

- **Built-in Google Maps Browser Scraper**: Off-screen Android Chromium `WebView` (`AndroidWebViewScraper`) runs manual Lead Discovery and automatic Autopilot Google Maps scraping directly on the phone with zero external browser install.
