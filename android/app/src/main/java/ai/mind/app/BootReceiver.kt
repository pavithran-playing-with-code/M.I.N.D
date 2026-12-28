package ai.mind.app

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent

/** After the phone restarts, the line to the laptop opens again by itself. */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (Vault.get(context, "key").isNotEmpty()) {
            Heartbeat.schedule(context)
            MindService.start(context)
        }
    }
}
