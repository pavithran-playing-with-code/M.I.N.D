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
        const val LIVE = "mind_live"        // the quiet "connected" line that keeps us alive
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
    private val client = OkHttpClient.Builder()
        .pingInterval(25, TimeUnit.SECONDS)      // keeps the line alive through phone networks
        .readTimeout(0, TimeUnit.MILLISECONDS)   // (it is meant to stay silent for hours)
        .build()

    override fun onBind(p: Intent?): IBinder? = null

    override fun onCreate() {
        super.onCreate()
        makeChannels()
        startForeground(ME, livePost("Connecting to your laptop…"))
        connect()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        wanted = true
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
            tell("Not paired yet - open the app")
            return
        }
        val url = address.replace("https://", "wss://").replace("http://", "ws://")
            .trimEnd('/') + "/phone/api/alerts"
        val ask = Request.Builder().url(url).build()
        socket = client.newWebSocket(ask, object : WebSocketListener() {

            override fun onOpen(ws: WebSocket, response: Response) {
                tries = 0
                ws.send(JSONObject().put("key", key).put("since", Vault.seen(this@MindService)).toString())
                tell("Connected")
            }

            override fun onMessage(ws: WebSocket, text: String) {
                val said = try { JSONObject(text) } catch (e: Exception) { return }
                when {
                    said.has("error") -> tell("Pair again: " + said.optString("error"))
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
                tell("Reconnecting…")
                again()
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
        val quiet = NotificationChannel(LIVE, "Connected to your laptop", NotificationManager.IMPORTANCE_LOW)
        quiet.description = "The line that makes alerts instant. Keep it on."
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

    private fun livePost(words: String): Notification =
        NotificationCompat.Builder(this, LIVE)
            .setContentTitle("M.I.N.D")
            .setContentText(words)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setOngoing(true)
            .setContentIntent(openApp())
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build()

    private fun tell(words: String) {
        getSystemService(NotificationManager::class.java).notify(ME, livePost(words))
    }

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
