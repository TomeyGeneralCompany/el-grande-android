package com.tomeygeneral.elgrande

import android.app.Notification
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.chaquo.python.Python
import java.util.concurrent.Executors

class ElGrandeForegroundService : Service() {
    private val executor = Executors.newSingleThreadExecutor()

    override fun onCreate() {
        super.onCreate()
        startForegroundCompat()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        startForegroundCompat()
        executor.execute {
            try {
                ElGrandeApp.ensurePythonStarted(this)
                val backendUrl = LocalAiManager.getConfiguredBackendUrl(this)
                val py = Python.getInstance()
                val mod = py.getModule("android_runtime")
                val status = mod.callAttr("start_all", filesDir.absolutePath, backendUrl).toString()
                Log.i(TAG, "El Grande Android runtime ready: $status")
                // Start on-device Qwen engine lazily after Desk & Outreach are already serving
                Thread({
                    try {
                        Thread.sleep(3500L)
                        LocalAiManager.startLocalServerIfReady(applicationContext)
                    } catch (_: Throwable) {
                    }
                }, "eg-llama-boot").apply {
                    isDaemon = true
                    priority = Thread.MIN_PRIORITY
                    start()
                }
            } catch (t: Throwable) {
                Log.e(TAG, "Error starting El Grande runtime", t)
            }
        }
        return START_STICKY
    }

    private fun startForegroundCompat() {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_SINGLE_TOP or Intent.FLAG_ACTIVITY_CLEAR_TOP
        }
        val pi = PendingIntent.getActivity(
            this, 0, openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notification: Notification = NotificationCompat.Builder(this, ElGrandeApp.CHANNEL_ID)
            .setContentTitle("El Grande is running locally")
            .setContentText("Desk, Outreach Autopilot & Local Qwen active on this device")
            .setSmallIcon(R.mipmap.ic_launcher)
            .setOngoing(true)
            .setSilent(true)
            .setContentIntent(pi)
            .build()

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(NOTIF_ID, notification, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC)
        } else {
            startForeground(NOTIF_ID, notification)
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        executor.shutdownNow()
        super.onDestroy()
    }

    companion object {
        private const val TAG = "ElGrandeService"
        private const val NOTIF_ID = 1828

        fun start(context: Context) {
            val intent = Intent(context.applicationContext, ElGrandeForegroundService::class.java)
            ContextCompat.startForegroundService(context.applicationContext, intent)
        }
    }
}
