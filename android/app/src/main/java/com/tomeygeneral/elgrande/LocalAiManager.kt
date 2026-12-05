package com.tomeygeneral.elgrande

import android.content.Context
import android.net.Uri
import android.util.Log
import com.chaquo.python.Python
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.atomic.AtomicBoolean

object LocalAiManager {
    private const val TAG = "ElGrandeLocalAI"
    private const val PREFS = "el_grande_ai_prefs"
    private const val KEY_MODE = "ai_mode" // "local" or "lan_ollama"
    private const val KEY_LAN_URL = "lan_ollama_url"
    private const val KEY_MODEL_FILE = "model_file"

    const val LOCAL_LLAMA_PORT = 11435
    const val LOCAL_LLAMA_URL = "http://127.0.0.1:$LOCAL_LLAMA_PORT"

    data class ModelPreset(
        val id: String,
        val label: String,
        val filename: String,
        val url: String,
        val sizeHint: String
    )

    val PRESETS = listOf(
        ModelPreset(
            id = "qwen3-1.7b",
            label = "Qwen3 1.7B (Fast — best for 4-6 GB phones)",
            filename = "Qwen3-1.7B-Q4_K_M.gguf",
            url = "https://huggingface.co/unsloth/Qwen3-1.7B-GGUF/resolve/main/Qwen3-1.7B-Q4_K_M.gguf",
            sizeHint = "~1.1 GB"
        ),
        ModelPreset(
            id = "qwen3-4b",
            label = "Qwen3 4B (Desktop quality — 8 GB+ phones)",
            filename = "Qwen3-4B-Q4_K_M.gguf",
            url = "https://huggingface.co/unsloth/Qwen3-4B-GGUF/resolve/main/Qwen3-4B-Q4_K_M.gguf",
            sizeHint = "~2.5 GB"
        )
    )

    @Volatile
    private var serverProc: Process? = null
    private val procLock = Any()
    private val downloading = AtomicBoolean(false)
    private val cancelDownload = AtomicBoolean(false)

    fun modelsDir(context: Context): File {
        return File(context.filesDir, "models").apply { mkdirs() }
    }

    fun getMode(context: Context): String {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_MODE, "local") ?: "local"
    }

    fun getLanUrl(context: Context): String {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_LAN_URL, "") ?: ""
    }

    fun getConfiguredBackendUrl(context: Context): String {
        val mode = getMode(context)
        val lan = getLanUrl(context).trim()
        return if (mode == "lan_ollama" && lan.isNotEmpty()) lan else LOCAL_LLAMA_URL
    }

    fun getActiveModelFile(context: Context): File? {
        val prefs = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
        val saved = prefs.getString(KEY_MODEL_FILE, null)
        if (!saved.isNullOrBlank()) {
            val f = File(saved)
            if (f.isFile && f.length() > 10_000_000L) return f
        }
        val dir = modelsDir(context)
        val existing = dir.listFiles { f -> f.isFile && f.name.endsWith(".gguf", ignoreCase = true) && f.length() > 10_000_000L }
            ?.sortedByDescending { it.lastModified() }
            ?.firstOrNull()
        if (existing != null) {
            prefs.edit().putString(KEY_MODEL_FILE, existing.absolutePath).apply()
        }
        return existing
    }

    fun hasBundledLlamaBinary(context: Context): Boolean {
        val bin = File(context.applicationInfo.nativeLibraryDir, "libllama_server.so")
        return bin.isFile && bin.canExecute()
    }

    fun isServerRunning(): Boolean {
        val p = serverProc ?: return false
        return try {
            p.isAlive
        } catch (_: Throwable) {
            false
        }
    }

    fun isDownloading(): Boolean = downloading.get()

    fun cancelActiveDownload() {
        cancelDownload.set(true)
    }

    fun useLanOllama(context: Context, url: String) {
        val clean = url.trim().trimEnd('/')
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_MODE, "lan_ollama")
            .putString(KEY_LAN_URL, clean)
            .apply()
        stopLocalServer()
        syncBackendToPython(clean, "ollama")
    }

    fun useLocalDeviceAi(context: Context) {
        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
            .putString(KEY_MODE, "local")
            .apply()
        syncBackendToPython(LOCAL_LLAMA_URL, "llama_cpp")
        startLocalServerIfReady(context)
    }

    fun syncBackendToPython(url: String, mode: String = "auto") {
        try {
            if (Python.isStarted()) {
                Python.getInstance().getModule("android_runtime")
                    .callAttr("set_ai_backend", url, mode)
            }
        } catch (t: Throwable) {
            Log.w(TAG, "Could not sync AI backend to Python yet: ${t.message}")
        }
    }

    fun startLocalServerIfReady(context: Context): Boolean {
        if (getMode(context) == "lan_ollama" && getLanUrl(context).isNotBlank()) {
            syncBackendToPython(getLanUrl(context), "ollama")
            return true
        }
        val bin = File(context.applicationInfo.nativeLibraryDir, "libllama_server.so")
        if (!bin.isFile) {
            Log.w(TAG, "libllama_server.so not found in ${context.applicationInfo.nativeLibraryDir}")
            return false
        }
        val model = getActiveModelFile(context) ?: run {
            Log.i(TAG, "No GGUF model downloaded yet; waiting for user download.")
            return false
        }
        synchronized(procLock) {
            if (isServerRunning()) return true
            return try {
                val cores = (Runtime.getRuntime().availableProcessors() / 2).coerceIn(2, 4)
                val pb = ProcessBuilder(
                    bin.absolutePath,
                    "-m", model.absolutePath,
                    "--host", "127.0.0.1",
                    "--port", LOCAL_LLAMA_PORT.toString(),
                    "-c", "4096",
                    "-t", cores.toString(),
                    "--parallel", "1"
                )
                pb.directory(context.filesDir)
                pb.environment()["LD_LIBRARY_PATH"] = context.applicationInfo.nativeLibraryDir
                pb.redirectErrorStream(true)
                val proc = pb.start()
                serverProc = proc
                Thread({
                    try {
                        proc.inputStream.bufferedReader().useLines { lines ->
                            lines.forEach { line -> Log.d(TAG, line) }
                        }
                    } catch (_: Throwable) {
                    }
                }, "eg-llama-log").apply { isDaemon = true; start() }
                syncBackendToPython(LOCAL_LLAMA_URL, "llama_cpp")
                Log.i(TAG, "Started on-device llama-server with ${model.name} ($cores threads)")
                true
            } catch (t: Throwable) {
                Log.e(TAG, "Failed to start libllama_server.so", t)
                false
            }
        }
    }

    fun stopLocalServer() {
        synchronized(procLock) {
            try {
                serverProc?.destroy()
                serverProc = null
            } catch (_: Throwable) {
            }
        }
    }

    fun importLocalGguf(context: Context, uri: Uri, displayName: String, onDone: (Boolean, String) -> Unit) {
        Thread({
            try {
                val safeName = displayName.replace(Regex("[^a-zA-Z0-9._-]"), "_").ifBlank { "custom-qwen.gguf" }
                val finalName = if (safeName.endsWith(".gguf", ignoreCase = true)) safeName else "$safeName.gguf"
                val tmp = File(modelsDir(context), ".import-$finalName.part")
                val target = File(modelsDir(context), finalName)
                context.contentResolver.openInputStream(uri)?.use { input ->
                    FileOutputStream(tmp).use { out ->
                        input.copyTo(out, 256 * 1024)
                    }
                } ?: throw IllegalStateException("Could not open selected file.")
                if (tmp.length() < 10_000_000L) {
                    tmp.delete()
                    throw IllegalArgumentException("Selected file is too small to be a valid GGUF model.")
                }
                if (target.exists()) target.delete()
                tmp.renameTo(target)
                context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putString(KEY_MODE, "local")
                    .putString(KEY_MODEL_FILE, target.absolutePath)
                    .apply()
                stopLocalServer()
                startLocalServerIfReady(context)
                onDone(true, "Imported ${target.name} and started on-device Qwen AI.")
            } catch (t: Throwable) {
                onDone(false, "Import failed: ${t.message}")
            }
        }, "eg-gguf-import").start()
    }

    fun downloadPreset(
        context: Context,
        preset: ModelPreset,
        onProgress: (downloadedBytes: Long, totalBytes: Long, status: String) -> Unit,
        onDone: (Boolean, String) -> Unit
    ) {
        if (!downloading.compareAndSet(false, true)) {
            onDone(false, "A model download is already in progress.")
            return
        }
        cancelDownload.set(false)
        Thread({
            val tmp = File(modelsDir(context), ".${preset.filename}.part")
            val target = File(modelsDir(context), preset.filename)
            try {
                val existingBytes = if (tmp.isFile) tmp.length() else 0L
                var conn = openFollowingRedirects(preset.url, existingBytes)
                var resumeOffset = existingBytes
                if (conn.responseCode == 416) {
                    tmp.delete()
                    resumeOffset = 0L
                    conn.disconnect()
                    conn = openFollowingRedirects(preset.url, 0L)
                }
                val code = conn.responseCode
                if (code !in 200..299) {
                    throw IllegalStateException("Download server returned HTTP $code")
                }
                val append = (code == 206 && resumeOffset > 0L)
                val contentLen = conn.contentLengthLong
                val totalBytes = if (contentLen > 0) (if (append) resumeOffset + contentLen else contentLen) else -1L
                var downloaded = if (append) resumeOffset else 0L
                var lastEmit = 0L
                onProgress(downloaded, totalBytes, "Downloading ${preset.filename}...")

                conn.inputStream.use { input ->
                    FileOutputStream(tmp, append).use { out ->
                        val buf = ByteArray(128 * 1024)
                        while (true) {
                            if (cancelDownload.get()) {
                                throw InterruptedException("Download paused by user (partial file kept for resume).")
                            }
                            val n = input.read(buf)
                            if (n < 0) break
                            out.write(buf, 0, n)
                            downloaded += n
                            val now = System.currentTimeMillis()
                            if (now - lastEmit >= 350L) {
                                lastEmit = now
                                onProgress(downloaded, totalBytes, "Downloading ${preset.filename}...")
                            }
                        }
                    }
                }
                conn.disconnect()

                if (target.exists()) target.delete()
                if (!tmp.renameTo(target)) {
                    throw IllegalStateException("Could not finalize downloaded model file.")
                }
                context.getSharedPreferences(PREFS, Context.MODE_PRIVATE).edit()
                    .putString(KEY_MODE, "local")
                    .putString(KEY_MODEL_FILE, target.absolutePath)
                    .apply()
                stopLocalServer()
                val started = startLocalServerIfReady(context)
                onProgress(downloaded, downloaded, "Ready: ${target.name}")
                onDone(
                    true,
                    if (started) "Downloaded ${target.name} and started on-device Qwen AI! Works 100% offline now."
                    else "Downloaded ${target.name} to phone storage."
                )
            } catch (t: Throwable) {
                onDone(false, t.message ?: "Model download failed.")
            } finally {
                downloading.set(false)
            }
        }, "eg-model-dl").start()
    }

    private fun openFollowingRedirects(startUrl: String, rangeStart: Long): HttpURLConnection {
        var current = startUrl
        repeat(8) {
            val conn = (URL(current).openConnection() as HttpURLConnection).apply {
                instanceFollowRedirects = false
                connectTimeout = 20_000
                readTimeout = 60_000
                setRequestProperty("User-Agent", "ElGrandeAndroid/0.18.28")
                if (rangeStart > 0L) {
                    setRequestProperty("Range", "bytes=$rangeStart-")
                }
            }
            val code = conn.responseCode
            if (code in 301..308) {
                val loc = conn.getHeaderField("Location") ?: return conn
                conn.disconnect()
                current = URL(URL(current), loc).toString()
            } else {
                return conn
            }
        }
        throw IllegalStateException("Too many redirects while downloading model.")
    }
}
