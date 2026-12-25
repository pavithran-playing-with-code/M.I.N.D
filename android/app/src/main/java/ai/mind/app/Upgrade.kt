package ai.mind.app

import android.app.DownloadManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Environment
import android.widget.Toast
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * The app's own updates. The newer version lives on your laptop (built there by make_app.py),
 * so nothing is ever fetched from a shop or from the open internet.
 * The page inside the app updates itself, so this only runs when the shell itself changed.
 */
object Upgrade {

    private val client = OkHttpClient.Builder()
        .callTimeout(20, TimeUnit.SECONDS).build()

    /** Asks the laptop whether a newer app is waiting. Calls back on a worker thread. */
    fun lookForOne(c: Context, mine: Int, found: (Int, String) -> Unit) {
        val address = Vault.get(c, "address")
        val key = Vault.get(c, "key")
        if (address.isEmpty() || key.isEmpty()) return
        Thread {
            try {
                val ask = Request.Builder()
                    .url("$address/phone/api/app_version")
                    .header("X-Mind-Key", key)
                    .build()
                client.newCall(ask).execute().use { answer ->
                    val said = JSONObject(answer.body?.string() ?: "{}")
                    val there = said.optInt("version", 0)
                    if (said.optBoolean("ready") && there > mine) {
                        found(there, said.optString("name", there.toString()))
                    }
                }
            } catch (e: Exception) {
                // no laptop right now: ask again next time the app opens
            }
        }.start()
    }

    /** Downloads it from the laptop and hands it to Android's installer. */
    fun fetchAndOffer(c: Context) {
        val address = Vault.get(c, "address")
        val key = Vault.get(c, "key")
        if (address.isEmpty() || key.isEmpty()) return
        val into = File(c.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "mind.apk")
        if (into.exists()) into.delete()
        // the key goes in the address because Android's downloader cannot send headers
        val job = DownloadManager.Request(Uri.parse("$address/phone/app.apk?k=$key"))
            .setTitle("M.I.N.D")
            .setDescription("Getting the new app from your laptop")
            .setDestinationUri(Uri.fromFile(into))
            .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE)
        val boss = c.getSystemService(DownloadManager::class.java)
        val id = boss.enqueue(job)
        ContextCompat.registerReceiver(c, object : BroadcastReceiver() {
            override fun onReceive(ctx: Context, got: Intent) {
                if (got.getLongExtra(DownloadManager.EXTRA_DOWNLOAD_ID, -1) != id) return
                try { ctx.unregisterReceiver(this) } catch (e: Exception) {}
                if (!into.exists() || into.length() < 100000) {
                    Toast.makeText(ctx, "Couldn't get the new app", Toast.LENGTH_LONG).show()
                    return
                }
                install(ctx, into)
            }
        }, IntentFilter(DownloadManager.ACTION_DOWNLOAD_COMPLETE), ContextCompat.RECEIVER_EXPORTED)
    }

    private fun install(c: Context, file: File) {
        val where = FileProvider.getUriForFile(c, "ai.mind.app.files", file)
        val go = Intent(Intent.ACTION_VIEW)
            .setDataAndType(where, "application/vnd.android.package-archive")
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
        c.startActivity(go)
    }
}
