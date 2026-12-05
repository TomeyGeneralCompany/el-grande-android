package com.tomeygeneral.elgrande

import android.app.Application
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.os.Build
import androidx.work.Constraints
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import java.util.concurrent.TimeUnit

class ElGrandeApp : Application() {
    override fun onCreate() {
        super.onCreate()
        AndroidWebViewScraper.init(this)
        ensurePythonStarted(this)
        createNotificationChannel()
        scheduleAutopilotWorker(this)
    }

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                "El Grande Local Workspace",
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Keeps El Grande Desk, Outreach Autopilot, and Local Qwen AI running locally on this phone."
                setShowBadge(false)
            }
            val nm = getSystemService(NotificationManager::class.java)
            nm?.createNotificationChannel(channel)
        }
    }

    companion object {
        const val CHANNEL_ID = "el_grande_service_channel"
        private const val WORK_NAME = "el_grande_autopilot_periodic"

        @Synchronized
        fun ensurePythonStarted(context: Context) {
            if (!Python.isStarted()) {
                Python.start(AndroidPlatform(context.applicationContext))
            }
        }

        fun scheduleAutopilotWorker(context: Context) {
            val constraints = Constraints.Builder()
                .setRequiredNetworkType(NetworkType.CONNECTED)
                .build()
            val req = PeriodicWorkRequestBuilder<AutopilotWorker>(15, TimeUnit.MINUTES)
                .setConstraints(constraints)
                .build()
            WorkManager.getInstance(context.applicationContext).enqueueUniquePeriodicWork(
                WORK_NAME,
                ExistingPeriodicWorkPolicy.KEEP,
                req
            )
        }
    }
}
