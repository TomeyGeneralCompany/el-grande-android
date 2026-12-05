package com.tomeygeneral.elgrande

import android.Manifest
import android.annotation.SuppressLint
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.provider.OpenableColumns
import android.provider.Settings
import android.view.Gravity
import android.view.View
import android.webkit.CookieManager
import android.webkit.DownloadListener
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import androidx.activity.OnBackPressedCallback
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.chaquo.python.Python
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL

class MainActivity : AppCompatActivity() {

    private lateinit var webView: WebView
    private lateinit var splashOverlay: LinearLayout
    private lateinit var splashStatus: TextView
    private lateinit var aiPanel: ScrollView
    private lateinit var aiHealthText: TextView
    private lateinit var aiDownloadStatus: TextView
    private lateinit var aiProgressBar: ProgressBar
    private lateinit var lanUrlInput: EditText
    private val navButtons = mutableMapOf<String, TextView>()

    private var filePathCallback: ValueCallback<Array<Uri>>? = null
    private val handler = Handler(Looper.getMainLooper())
    private var initialLoaded = false

    private val fileChooserLauncher = registerForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val cb = filePathCallback
        filePathCallback = null
        if (cb == null) return@registerForActivityResult
        if (result.resultCode != RESULT_OK || result.data == null) {
            cb.onReceiveValue(null)
            return@registerForActivityResult
        }
        val data = result.data!!
        val uris = mutableListOf<Uri>()
        data.clipData?.let { clip ->
            for (i in 0 until clip.itemCount) {
                uris.add(clip.getItemAt(i).uri)
            }
        } ?: data.data?.let { uris.add(it) }
        cb.onReceiveValue(if (uris.isEmpty()) null else uris.toTypedArray())
    }

    private val ggufPickerLauncher = registerForActivityResult(
        ActivityResultContracts.OpenDocument()
    ) { uri ->
        if (uri == null) return@registerForActivityResult
        val name = queryDisplayName(uri) ?: "local-qwen.gguf"
        aiDownloadStatus.text = "Importing $name into app storage..."
        LocalAiManager.importLocalGguf(this, uri, name) { ok, msg ->
            runOnUiThread {
                aiDownloadStatus.text = msg
                Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
                refreshAiHealth()
            }
        }
    }

    private val notifPermLauncher = registerForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { _ -> }

    @SuppressLint("SetJavaScriptEnabled")
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            notifPermLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
        }

        ElGrandeForegroundService.start(this)
        setContentView(buildRootView())

        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (aiPanel.visibility == View.VISIBLE) {
                    showWebTab("desk", null)
                } else if (webView.canGoBack()) {
                    webView.goBack()
                } else {
                    moveTaskToBack(true)
                }
            }
        })

        pollUntilReady()
    }

    private fun dp(v: Int): Int = (v * resources.displayMetrics.density).toInt()

    private fun roundedBg(fillHex: String, strokeHex: String? = null, radiusDp: Int = 10): GradientDrawable {
        return GradientDrawable().apply {
            setColor(Color.parseColor(fillHex))
            cornerRadius = dp(radiusDp).toFloat()
            if (strokeHex != null) {
                setStroke(dp(2), Color.parseColor(strokeHex))
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun buildRootView(): View {
        val root = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.BLACK)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.MATCH_PARENT
            )
        }

        val contentFrame = FrameLayout(this).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f
            )
            setBackgroundColor(Color.BLACK)
        }

        // 1. Main WebView
        webView = WebView(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            settings.allowFileAccess = true
            settings.allowContentAccess = true
            settings.mixedContentMode = WebSettings.MIXED_CONTENT_ALWAYS_ALLOW
            settings.useWideViewPort = true
            settings.loadWithOverviewMode = true
            settings.builtInZoomControls = true
            settings.displayZoomControls = false
            CookieManager.getInstance().setAcceptCookie(true)
            CookieManager.getInstance().setAcceptThirdPartyCookies(this, true)

            webViewClient = object : WebViewClient() {
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    val uri = request.url
                    val scheme = uri.scheme?.lowercase() ?: ""
                    if (scheme == "tel" || scheme == "mailto" || scheme == "sms") {
                        try {
                            startActivity(Intent(Intent.ACTION_VIEW, uri))
                        } catch (_: Throwable) {
                            Toast.makeText(this@MainActivity, "No app available for $uri", Toast.LENGTH_SHORT).show()
                        }
                        return true
                    }
                    val host = uri.host?.lowercase() ?: ""
                    if (host == "127.0.0.1" || host == "localhost") {
                        return false
                    }
                    try {
                        startActivity(Intent(Intent.ACTION_VIEW, uri))
                    } catch (_: Throwable) {
                    }
                    return true
                }

                override fun onReceivedError(
                    view: WebView,
                    request: WebResourceRequest,
                    error: WebResourceError
                ) {
                    if (!request.isForMainFrame) return
                    val u = request.url?.toString() ?: return
                    if (u.startsWith("http://127.0.0.1:") || u.startsWith("http://localhost:")) {
                        handler.postDelayed({
                            try {
                                view.loadUrl(u)
                            } catch (_: Throwable) {
                            }
                        }, 1200L)
                    }
                }
            }

            webChromeClient = object : WebChromeClient() {
                override fun onShowFileChooser(
                    webView: WebView?,
                    filePathCallback: ValueCallback<Array<Uri>>?,
                    fileChooserParams: FileChooserParams?
                ): Boolean {
                    this@MainActivity.filePathCallback?.onReceiveValue(null)
                    this@MainActivity.filePathCallback = filePathCallback
                    val intent = Intent(Intent.ACTION_GET_CONTENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = "*/*"
                    }
                    fileChooserLauncher.launch(Intent.createChooser(intent, "Choose file"))
                    return true
                }
            }

            setDownloadListener(DownloadListener { url, _, contentDisposition, mimeType, _ ->
                downloadAndShareLocalFile(url, contentDisposition, mimeType)
            })
        }
        contentFrame.addView(webView)

        // 2. Native Local AI & Forever-Running Panel
        aiPanel = buildAiPanel()
        aiPanel.visibility = View.GONE
        contentFrame.addView(aiPanel)

        // 3. Splash overlay while local servers start
        splashOverlay = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            gravity = Gravity.CENTER
            setBackgroundColor(Color.BLACK)
            setPadding(dp(28), dp(28), dp(28), dp(28))
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
            val badgeFrame = FrameLayout(context).apply {
                background = roundedBg("#c9031e", "#00c4bf", 16)
                setPadding(dp(14), dp(14), dp(14), dp(14))
                layoutParams = LinearLayout.LayoutParams(dp(148), dp(148))
                val img = ImageView(context).apply {
                    setImageResource(R.drawable.tomey_badge)
                    scaleType = ImageView.ScaleType.FIT_CENTER
                }
                addView(img)
            }
            addView(badgeFrame)
            addView(TextView(context).apply {
                text = "EL GRANDE"
                setTextColor(Color.WHITE)
                textSize = 32f
                typeface = Typeface.DEFAULT_BOLD
                gravity = Gravity.CENTER
                setPadding(0, dp(20), 0, dp(6))
            })
            splashStatus = TextView(context).apply {
                text = "Starting local Desk, Outreach & Qwen Controller..."
                setTextColor(Color.parseColor("#00c4bf"))
                textSize = 15f
                gravity = Gravity.CENTER
            }
            addView(splashStatus)
            addView(ProgressBar(context).apply {
                setPadding(0, dp(20), 0, 0)
            })
        }
        contentFrame.addView(splashOverlay)
        root.addView(contentFrame)

        // 4. Compact pure-black + teal bottom navigation bar
        val navBar = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(Color.BLACK)
            setPadding(dp(6), dp(6), dp(6), dp(8))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            )
        }
        val tabs = listOf(
            Triple("desk", "Desk", "http://127.0.0.1:8765/"),
            Triple("prospects", "Prospects", "http://127.0.0.1:5050/prospects"),
            Triple("dialer", "Dialer", "http://127.0.0.1:5050/dialer"),
            Triple("templates", "Templates", "http://127.0.0.1:8765/settings/templates"),
            Triple("ai", "Local AI", null)
        )
        for ((key, label, url) in tabs) {
            val btn = TextView(this).apply {
                text = label
                setTextColor(Color.WHITE)
                textSize = 12f
                typeface = Typeface.DEFAULT_BOLD
                gravity = Gravity.CENTER
                setPadding(dp(4), dp(10), dp(4), dp(10))
                background = roundedBg("#00a9a2", "#ffffff", 8)
                layoutParams = LinearLayout.LayoutParams(0, LinearLayout.LayoutParams.WRAP_CONTENT, 1f).apply {
                    marginStart = dp(3)
                    marginEnd = dp(3)
                }
                setOnClickListener {
                    if (key == "ai") {
                        showAiTab()
                    } else {
                        showWebTab(key, url)
                    }
                }
            }
            navButtons[key] = btn
            navBar.addView(btn)
        }
        root.addView(navBar)
        highlightTab("desk")
        return root
    }

    private fun buildAiPanel(): ScrollView {
        val scroll = ScrollView(this).apply {
            setBackgroundColor(Color.BLACK)
            layoutParams = FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT,
                FrameLayout.LayoutParams.MATCH_PARENT
            )
        }
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(16), dp(18), dp(16), dp(28))
        }
        box.addView(TextView(this).apply {
            text = "On-Device Local Qwen AI & Phone Reliability"
            setTextColor(Color.WHITE)
            textSize = 22f
            typeface = Typeface.DEFAULT_BOLD
            setPadding(0, 0, 0, dp(12))
        })

        // Card 1: Live local service health
        val healthCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#00beb6", null, 12)
            setPadding(dp(16), dp(14), dp(16), dp(14))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        }
        healthCard.addView(TextView(this).apply {
            text = "Local Service Health"
            setTextColor(Color.WHITE)
            textSize = 17f
            typeface = Typeface.DEFAULT_BOLD
        })
        aiHealthText = TextView(this).apply {
            text = "Checking local services..."
            setTextColor(Color.WHITE)
            textSize = 14f
            setPadding(0, dp(6), 0, dp(10))
        }
        healthCard.addView(aiHealthText)
        healthCard.addView(styledBtn("Refresh Status") { refreshAiHealth() })
        box.addView(healthCard)

        // Card 2: One-time On-Device Qwen3 Model Download (works offline forever!)
        val modelCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#00beb6", null, 12)
            setPadding(dp(16), dp(14), dp(16), dp(14))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        }
        modelCard.addView(TextView(this).apply {
            text = "On-Device Qwen3 Model (100% Offline Forever)"
            setTextColor(Color.WHITE)
            textSize = 17f
            typeface = Typeface.DEFAULT_BOLD
        })
        modelCard.addView(TextView(this).apply {
            text = "Download a Qwen3 GGUF model once directly to this phone's internal storage. After download, El Grande drafts emails completely offline with zero GitHub or cloud dependency."
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding(0, dp(6), 0, dp(10))
        })

        aiDownloadStatus = TextView(this).apply {
            text = currentModelSummary()
            setTextColor(Color.WHITE)
            textSize = 14f
            typeface = Typeface.DEFAULT_BOLD
            setPadding(0, 0, 0, dp(8))
        }
        modelCard.addView(aiDownloadStatus)

        aiProgressBar = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply {
            max = 100
            progress = 0
            visibility = View.GONE
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(16)
            ).apply { bottomMargin = dp(10) }
        }
        modelCard.addView(aiProgressBar)

        for (preset in LocalAiManager.PRESETS) {
            modelCard.addView(styledBtn("Download ${preset.label} (${preset.sizeHint})") {
                startModelDownload(preset)
            })
        }
        modelCard.addView(styledBtn("Import .gguf model from phone storage") {
            ggufPickerLauncher.launch(arrayOf("*/*"))
        })
        modelCard.addView(styledBtn("Start / Restart On-Device Qwen Server") {
            LocalAiManager.useLocalDeviceAi(this)
            Toast.makeText(this, "Starting on-device Qwen server...", Toast.LENGTH_SHORT).show()
            handler.postDelayed({ refreshAiHealth() }, 1500)
        })
        box.addView(modelCard)

        // Card 3: Optional LAN Ollama URL (e.g. shop laptop over Wi-Fi)
        val lanCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#00beb6", null, 12)
            setPadding(dp(16), dp(14), dp(16), dp(14))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(14) }
        }
        lanCard.addView(TextView(this).apply {
            text = "Optional: Use Shop Laptop Ollama on Wi-Fi"
            setTextColor(Color.WHITE)
            textSize = 17f
            typeface = Typeface.DEFAULT_BOLD
        })
        lanCard.addView(TextView(this).apply {
            text = "Prefer offloading Qwen drafting to your desktop/laptop when on shop Wi-Fi? Enter its Ollama address below (leave blank to run directly on this phone)."
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding(0, dp(6), 0, dp(8))
        })
        lanUrlInput = EditText(this).apply {
            setText(LocalAiManager.getLanUrl(context))
            hint = "http://192.168.1.50:11434"
            setTextColor(Color.WHITE)
            setHintTextColor(Color.parseColor("#CCFFFFFF"))
            background = roundedBg("#008f8b", "#ffffff", 8)
            setPadding(dp(12), dp(10), dp(12), dp(10))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(10) }
        }
        lanCard.addView(lanUrlInput)
        lanCard.addView(styledBtn("Save LAN Ollama URL") {
            val url = lanUrlInput.text.toString().trim()
            if (url.isEmpty()) {
                LocalAiManager.useLocalDeviceAi(this)
                Toast.makeText(this, "Switched back to on-device Qwen AI.", Toast.LENGTH_SHORT).show()
            } else {
                LocalAiManager.useLanOllama(this, url)
                Toast.makeText(this, "Connected to LAN Ollama: $url", Toast.LENGTH_SHORT).show()
            }
            refreshAiHealth()
        })
        box.addView(lanCard)

        // Card 4: Battery optimization exemption (so Android never kills El Grande!)
        val keepAliveCard = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            background = roundedBg("#00beb6", null, 12)
            setPadding(dp(16), dp(14), dp(16), dp(14))
        }
        keepAliveCard.addView(TextView(this).apply {
            text = "Keep Running Forever (No Sleep / No Kill)"
            setTextColor(Color.WHITE)
            textSize = 17f
            typeface = Typeface.DEFAULT_BOLD
        })
        keepAliveCard.addView(TextView(this).apply {
            text = "Allow El Grande to run unrestricted in the background so Android battery saver never kills Autopilot or local servers."
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding(0, dp(6), 0, dp(10))
        })
        keepAliveCard.addView(styledBtn("Allow Unrestricted Background Running") {
            requestBatteryExemption()
        })
        box.addView(keepAliveCard)

        scroll.addView(box)
        return scroll
    }

    private fun styledBtn(label: String, onClick: () -> Unit): Button {
        return Button(this).apply {
            text = label
            isAllCaps = false
            setTextColor(Color.WHITE)
            typeface = Typeface.DEFAULT_BOLD
            background = roundedBg("#008f8b", "#ffffff", 8)
            setPadding(dp(14), dp(10), dp(14), dp(10))
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
            ).apply { bottomMargin = dp(8) }
            setOnClickListener { onClick() }
        }
    }

    private fun currentModelSummary(): String {
        val active = LocalAiManager.getActiveModelFile(this)
        return if (active != null) {
            val mb = active.length() / (1024L * 1024L)
            "Installed model: ${active.name} ($mb MB)"
        } else {
            "No on-device model downloaded yet."
        }
    }

    private fun startModelDownload(preset: LocalAiManager.ModelPreset) {
        if (LocalAiManager.isDownloading()) {
            LocalAiManager.cancelActiveDownload()
            aiDownloadStatus.text = "Download paused."
            return
        }
        aiProgressBar.visibility = View.VISIBLE
        aiProgressBar.progress = 0
        aiDownloadStatus.text = "Starting download of ${preset.filename}..."
        LocalAiManager.downloadPreset(
            this,
            preset,
            onProgress = { dl, total, status ->
                runOnUiThread {
                    val dlMb = dl / (1024L * 1024L)
                    if (total > 0) {
                        val totalMb = total / (1024L * 1024L)
                        val pct = ((dl * 100L) / total).toInt().coerceIn(0, 100)
                        aiProgressBar.progress = pct
                        aiDownloadStatus.text = "$status $dlMb / $totalMb MB ($pct%)"
                    } else {
                        aiDownloadStatus.text = "$status $dlMb MB downloaded"
                    }
                }
            },
            onDone = { ok, msg ->
                runOnUiThread {
                    aiProgressBar.visibility = View.GONE
                    aiDownloadStatus.text = if (ok) currentModelSummary() else msg
                    Toast.makeText(this, msg, Toast.LENGTH_LONG).show()
                    refreshAiHealth()
                }
            }
        )
    }

    @SuppressLint("BatteryLife")
    private fun requestBatteryExemption() {
        try {
            val pm = getSystemService(PowerManager::class.java)
            if (pm != null && pm.isIgnoringBatteryOptimizations(packageName)) {
                Toast.makeText(this, "Already set to Unrestricted background running!", Toast.LENGTH_SHORT).show()
                return
            }
            val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
                data = Uri.parse("package:$packageName")
            }
            startActivity(intent)
        } catch (_: Throwable) {
            try {
                startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
            } catch (_: Throwable) {
            }
        }
    }

    private fun showWebTab(key: String, url: String?) {
        aiPanel.visibility = View.GONE
        webView.visibility = View.VISIBLE
        highlightTab(key)
        if (url != null) {
            webView.loadUrl(url)
        }
    }

    private fun showAiTab() {
        webView.visibility = View.GONE
        aiPanel.visibility = View.VISIBLE
        highlightTab("ai")
        aiDownloadStatus.text = currentModelSummary()
        refreshAiHealth()
    }

    private fun highlightTab(activeKey: String) {
        for ((k, btn) in navButtons) {
            if (k == activeKey) {
                btn.background = roundedBg("#00beb6", "#ffffff", 8)
            } else {
                btn.background = roundedBg("#141414", "#008f8b", 8)
            }
        }
    }

    private fun pollUntilReady() {
        Thread({
            var attempts = 0
            while (!initialLoaded && attempts < 120) {
                attempts++
                try {
                    if (Python.isStarted()) {
                        val raw = Python.getInstance().getModule("android_runtime")
                            .callAttr("fast_ready_json").toString()
                        val obj = JSONObject(raw)
                        val deskOk = obj.optBoolean("desk_ok", false)
                        val outreachOk = obj.optBoolean("outreach_ok", false)
                        if (deskOk && outreachOk) {
                            initialLoaded = true
                            runOnUiThread {
                                splashOverlay.visibility = View.GONE
                                webView.loadUrl("http://127.0.0.1:8765/")
                            }
                            return@Thread
                        }
                        runOnUiThread {
                            splashStatus.text = "Booting local services (Desk: ${if (deskOk) "OK" else "..."}, Outreach: ${if (outreachOk) "OK" else "..."})..."
                        }
                    }
                } catch (_: Throwable) {
                }
                Thread.sleep(200)
            }
            runOnUiThread {
                splashOverlay.visibility = View.GONE
                webView.loadUrl("http://127.0.0.1:8765/")
            }
        }, "eg-boot-poll").start()
    }

    private fun refreshAiHealth() {
        Thread({
            try {
                if (!Python.isStarted()) return@Thread
                val raw = Python.getInstance().getModule("android_runtime")
                    .callAttr("health_json").toString()
                val obj = JSONObject(raw)
                val binOk = LocalAiManager.hasBundledLlamaBinary(this)
                val summary = buildString {
                    appendLine("Job Desk (:8765): ${if (obj.optBoolean("desk_ok")) "ONLINE" else "STARTING"}")
                    appendLine("Prospects & Outreach (:5050): ${if (obj.optBoolean("outreach_ok")) "ONLINE" else "STARTING"}")
                    appendLine("Qwen Controller (:8766): ${if (obj.optBoolean("controller_ok")) "ONLINE" else "STARTING"}")
                    appendLine("Local Qwen AI Engine: ${if (obj.optBoolean("ai_ok")) "READY" else "NOT LOADED YET"}")
                    appendLine("On-device llama-server binary: ${if (binOk) "BUNDLED" else "NOT BUNDLED"}")
                    appendLine("Active AI backend: ${obj.optString("ai_backend_url")} (${obj.optString("ai_backend_mode")})")
                    append("Autopilot schedule: ${if (obj.optBoolean("autopilot_enabled")) "RUNNING (15-min WorkManager)" else "PAUSED"}")
                    val errs = obj.optJSONObject("errors")
                    if (errs != null && errs.length() > 0) {
                        appendLine()
                        append("Service warnings: $errs")
                    }
                }
                runOnUiThread { aiHealthText.text = summary }
            } catch (t: Throwable) {
                runOnUiThread { aiHealthText.text = "Status check error: ${t.message}" }
            }
        }, "eg-health").start()
    }

    private fun downloadAndShareLocalFile(url: String, contentDisposition: String?, mimeType: String?) {
        Thread({
            try {
                val exportsDir = File(cacheDir, "exports").apply { mkdirs() }
                val rawName = Regex("filename=\"?([^\";]+)\"?")
                    .find(contentDisposition ?: "")?.groupValues?.get(1)
                    ?: Uri.parse(url).lastPathSegment
                    ?: "el-grande-export"
                val safeName = rawName.replace(Regex("[^a-zA-Z0-9._-]"), "_")
                val outFile = File(exportsDir, safeName)
                val conn = (URL(url).openConnection() as HttpURLConnection).apply {
                    connectTimeout = 15_000
                    readTimeout = 30_000
                    val cookie = CookieManager.getInstance().getCookie(url)
                    if (!cookie.isNullOrBlank()) setRequestProperty("Cookie", cookie)
                }
                conn.inputStream.use { input ->
                    FileOutputStream(outFile).use { out -> input.copyTo(out) }
                }
                conn.disconnect()
                val contentUri = FileProvider.getUriForFile(this, "$packageName.fileprovider", outFile)
                val type = mimeType?.takeIf { it.isNotBlank() }
                    ?: if (safeName.endsWith(".pdf", true)) "application/pdf"
                    else if (safeName.endsWith(".zip", true)) "application/zip"
                    else "*/*"
                val viewIntent = Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(contentUri, type)
                    addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
                runOnUiThread {
                    try {
                        startActivity(Intent.createChooser(viewIntent, "Open $safeName"))
                    } catch (_: Throwable) {
                        val shareIntent = Intent(Intent.ACTION_SEND).apply {
                            this.type = type
                            putExtra(Intent.EXTRA_STREAM, contentUri)
                            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                        }
                        startActivity(Intent.createChooser(shareIntent, "Save or share $safeName"))
                    }
                }
            } catch (t: Throwable) {
                runOnUiThread {
                    Toast.makeText(this, "Download failed: ${t.message}", Toast.LENGTH_LONG).show()
                }
            }
        }, "eg-download").start()
    }

    private fun queryDisplayName(uri: Uri): String? {
        return try {
            contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
                if (c.moveToFirst()) c.getString(0) else null
            }
        } catch (_: Throwable) {
            null
        }
    }
}
