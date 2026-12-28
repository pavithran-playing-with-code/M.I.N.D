package ai.mind.app

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import androidx.core.app.NotificationCompat
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Holds one line open to the laptop, so an alert is on the screen in under a second.
 * Why this exists: a web notification goes through Google and then has to wake the browser up.
 * On this phone that took up to 27 minutes (measured from M.I.N.D's own log, 2026-12-25).
 */
class MindService : Service() {

    companion object {
        const val LIVE = "mind_live2"       // the quiet line that keeps us alive (v2: silent, fixed words)
        const val ALERTS = "mind_alerts"    // the ones you actually want to see
        private const val ME = 1

        fun start(c: Context) {
            val go = Intent(c, MindService::class.java)
            if (android.os.Build.VERSION.SDK_INT >= 26) c.startForegroundService(go) else c.startService(go)
        }
        fun stop(c: Context) = c.stopService(Intent(c, MindService::class.java))
    }

    private val hand = Handler(Looper.getMainLooper())
    private var socket: WebSocket? = null
    private var wanted = true
    private var tries = 0
    private var shownAlerts = 0
    private var toldUnpaired = false   // say "not paired" once, not once per retry
    private val client = OkHttpClient.Builder()
        .pingInterval(25, TimeUnit.SECONDS)      // keeps the line alive through phone networks
        .readTimeout(0, TimeUnit.MILLISECONDS)   // (it is meant to stay silent for hours)
        .build()

    override fun onBind(p: Intent?): IBinder? = null

    private fun myVersion(): String = try {
        packageManager.getPackageInfo(packageName, 0).versionName ?: "?"
    } catch (e: Exception) { "?" }

    override fun onCreate() {
        super.onCreate()
        makeChannels()
        Heartbeat.schedule(this)   // if this phone kills us, that wake-up is what brings us back
        startForeground(ME, livePost())
        // (livePost asks Android to defer it: a short-lived restart then shows nothing at all)
        connect()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        wanted = true
        Heartbeat.schedule(this)
        if (socket == null) connect()
        return START_STICKY   // Android brings it back if it ever has to stop us
    }

    override fun onDestroy() {
        wanted = false
        socket?.close(1000, "bye")
        socket = null
        super.onDestroy()
    }

    // ---------- the line ----------

    private fun connect() {
        val address = Vault.get(this, "address")
        val key = Vault.get(this, "key")
        if (address.isEmpty() || key.isEmpty()) {
            if (!toldUnpaired) { toldUnpaired = true; show("M.I.N.D", "Not paired yet - open the app", 0.0) }
            return
        }
        val url = address.replace("https://", "wss://").replace("http://", "ws://")
            .trimEnd('/') + "/phone/api/alerts"
        val ask = Request.Builder().url(url).build()
        socket = client.newWebSocket(ask, object : WebSocketListener() {

            override fun onOpen(ws: WebSocket, response: Response) {
                tries = 0
                // the version too: the laptop's log then SAYS which app is talking, instead of me guessing
                ws.send(JSONObject().put("key", key).put("since", Vault.seen(this@MindService))
                    .put("app", myVersion()).toString())
            }

            override fun onMessage(ws: WebSocket, text: String) {
                val said = try { JSONObject(text) } catch (e: Exception) { return }
                when {
                    said.has("error") -> if (!toldUnpaired) {
                        toldUnpaired = true
                        show("M.I.N.D", "Pair again: " + said.optString("error"), 0.0)
                    }
                    said.has("missed") -> {
                        // what happened while the phone had no signal
                        val missed = said.optJSONArray("missed") ?: return
                        for (i in 0 until missed.length()) {
                            val one = missed.optJSONObject(i) ?: continue
                            show(one.optString("title", "M.I.N.D"), one.optString("text", ""), one.optDouble("at", 0.0))
                        }
                    }
                    said.has("title") -> {
                        show(said.optString("title", "M.I.N.D"), said.optString("text", ""), said.optDouble("at", 0.0))
                        // tell the laptop it is really on the screen, so it doesn't send it the slow way too
                        ws.send(JSONObject().put("got", said.optString("id")).put("at", said.optDouble("at", 0.0)).toString())
                    }
                }
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                socket = null
                again()   // quietly: he does not want a notification per retry
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                socket = null
                if (wanted) again()
            }
        })
    }

    private fun again() {
        if (!wanted) return
        tries = minOf(tries + 1, 6)
        val wait = longArrayOf(2, 5, 10, 20, 40, 60, 90)[tries] * 1000L   // slow down, never give up
        hand.postDelayed({ if (wanted && socket == null) connect() }, wait)
    }

    // ---------- what you see ----------

    private fun makeChannels() {
        val boss = getSystemService(NotificationManager::class.java)
        try { boss.deleteNotificationChannel("mind_live") } catch (e: Exception) {}  // the old noisy one
        val quiet = NotificationChannel(LIVE, "Running in the background", NotificationManager.IMPORTANCE_MIN)
        quiet.description = "What keeps alerts instant. Android makes this one show. Keep it on."
        quiet.setShowBadge(false)
        val loud = NotificationChannel(ALERTS, "Alerts from M.I.N.D", NotificationManager.IMPORTANCE_HIGH)
        loud.description = "Claude is done, reminders, battery, notes."
        loud.enableVibration(true)
        boss.createNotificationChannel(quiet)
        boss.createNotificationChannel(loud)
    }

    private fun openApp(): PendingIntent {
        val go = Intent(this, MainActivity::class.java)
            .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
        return PendingIntent.getActivity(this, 0, go, PendingIntent.FLAG_IMMUTABLE)
    }

    // Android makes us keep ONE notification on screen while the service runs. Its words never change:
    // "Connected" / "Reconnecting..." used to be written into it on every retry, and this phone showed
    // each rewrite as a fresh notification (his words, 2026-12-25: "so many unwanted notifications").
    private fun livePost(): Notification =
        NotificationCompat.Builder(this, LIVE)
            .setContentTitle("M.I.N.D")
            .setContentText("Alerts are on")
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setOngoing(true)
            .setSilent(true)
            .setShowWhen(false)
            .setOnlyAlertOnce(true)
            .setContentIntent(openApp())
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setForegroundServiceBehavior(NotificationCompat.FOREGROUND_SERVICE_DEFERRED)
            .build()

    private fun show(title: String, text: String, at: Double) {
        shownAlerts += 1
        val post = NotificationCompat.Builder(this, ALERTS)
            .setContentTitle(title)
            .setContentText(text)
            .setStyle(NotificationCompat.BigTextStyle().bigText(text))
            .setSmallIcon(android.R.drawable.stat_notify_chat)
            .setAutoCancel(true)
            .setContentIntent(openApp())
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setDefaults(NotificationCompat.DEFAULT_ALL)
            .build()
        getSystemService(NotificationManager::class.java).notify(1000 + shownAlerts, post)
        if (at > 0) Vault.sawUpTo(this, at)
    }
}
