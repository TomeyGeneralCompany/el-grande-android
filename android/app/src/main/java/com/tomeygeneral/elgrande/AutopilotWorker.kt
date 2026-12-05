package com.tomeygeneral.elgrande

import android.content.Context
import android.util.Log
import androidx.work.Worker
import androidx.work.WorkerParameters
import com.chaquo.python.Python

class AutopilotWorker(
    appContext: Context,
    params: WorkerParameters
) : Worker(appContext, params) {

    override fun doWork(): Result {
        return try {
            ElGrandeApp.ensurePythonStarted(applicationContext)
            LocalAiManager.startLocalServerIfReady(applicationContext)
            val backendUrl = LocalAiManager.getConfiguredBackendUrl(applicationContext)
            val py = Python.getInstance()
            val mod = py.getModule("android_runtime")
            mod.callAttr("start_all", applicationContext.filesDir.absolutePath, backendUrl)
            val out = mod.callAttr("run_autopilot_tick").toString()
            Log.i("ElGrandeAutopilot", "WorkManager tick finished: $out")
            Result.success()
        } catch (t: Throwable) {
            Log.e("ElGrandeAutopilot", "WorkManager tick failed", t)
            Result.retry()
        }
    }
}
