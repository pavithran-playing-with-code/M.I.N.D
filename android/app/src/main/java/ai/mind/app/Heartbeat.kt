package ai.mind.app

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.PowerManager

/**
 * Brings the line back after the phone kills it.
 *
 * Why this exists: measured from M.I.N.D's own log on 2026-12-28, the alert line was DEAD for up to
 * 31 minutes at a time and came back 26 times in one day. The service's own retry (2-90 s) is fine;
 * the problem is that OriginOS kills the whole PROCESS, so nothing was left running to retry at all,
 * and every alert piled up until he next opened the app ("all the Claude replies at once").
 *
 * An alarm is held by Android, not by us, so it still fires after our process is gone: it wakes the
 * app up, starts the service again, and sets the next one. Android only lets a background app start
 * a foreground service from an EXACT alarm, which is why we ask for one (and fall back to an
 * inexact alarm, better than nothing, if the phone refuses).
 */
object Heartbeat {
    private const val EVERY = 5 * 60 * 1000L   // 5 minutes: a dead line is never dead for longer
    const val WAKE_UP = "ai.mind.app.WAKE_UP"

    private fun pending(c: Context): PendingIntent {
        val go = Intent(c, HeartbeatReceiver::class.java).setAction(WAKE_UP)
        return PendingIntent.getBroadcast(c, 7, go, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
    }

    /** Set the next wake-up. Safe to call as often as you like: it replaces the old one. */
    fun schedule(c: Context) {
        val boss = c.getSystemService(AlarmManager::class.java) ?: return
        val at = System.currentTimeMillis() + EVERY
        try {
            val exact = Build.VERSION.SDK_INT < 31 || boss.canScheduleExactAlarms()
            if (exact) boss.setExactAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(c))
            else boss.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(c))
        } catch (e: Exception) {
            try { boss.setAndAllowWhileIdle(AlarmManager.RTC_WAKEUP, at, pending(c)) } catch (e2: Exception) {}
        }
    }
}

class HeartbeatReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        Heartbeat.schedule(context)              // always set the next one FIRST, whatever happens below
        if (Vault.get(context, "key").isEmpty()) return
        // Hold the phone awake for half a minute, or it can doze off again before the line is open.
        // It lets go by itself at the end of that (acquire with a timeout), so it can never get stuck on
        // and eat the battery - nothing here holds the phone awake the rest of the time.
        try {
            context.getSystemService(PowerManager::class.java)
                ?.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "mind:reconnect")?.acquire(30_000)
        } catch (e: Exception) {}
        try { MindService.start(context) } catch (e: Exception) {}
    }
}
