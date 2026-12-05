package com.tomeygeneral.elgrande

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.util.Log

class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        val action = intent.action ?: return
        if (action == Intent.ACTION_BOOT_COMPLETED || action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            Log.i("ElGrandeBoot", "Re-arming El Grande after $action")
            ElGrandeApp.scheduleAutopilotWorker(context)
            try {
                ElGrandeForegroundService.start(context)
            } catch (t: Throwable) {
                Log.w("ElGrandeBoot", "Deferred foreground start on boot: ${t.message}")
            }
        }
    }
}
