package ai.mind.app

import android.content.Context
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.widget.Toast
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

/**
 * The app's own updates. The newer version lives on your laptop (built there by make_app.py),
 * so nothing is ever fetched from a shop or from the open internet.
 * The page inside the app updates itself, so this only runs when the shell itself changed.
 *
 * Why it fetches BEFORE you tap Install: the app is ~3.6 MB and comes the long way round
 * (Tailscale's entry is in Paris), so tapping Install used to mean several seconds of nothing
 * at all on screen before Android's installer appeared. Now the file is already on the phone
 * by the time the question is asked, and Install opens the installer straight away.
 */
object Upgrade {

    private val client = OkHttpClient.Builder()
        .callTimeout(5, TimeUnit.MINUTES).build()

    private val hand = Handler(Looper.getMainLooper())
    var waiting = 0                          // the newer version the laptop has, 0 = none known yet
        private set
    private var getting = 0                  // the version being fetched right now, 0 = none
    private var askedFor = 0                 // he tapped Install while it was still coming
    private val lock = Object()

    private fun fileFor(c: Context, version: Int) =
        File(c.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS), "mind-$version.apk")

    /**
     * Asks the laptop whether a newer app is waiting, and starts fetching it straight away.
     * Calls back on a worker thread once it knows, so the question can be asked while it downloads.
     */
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
                        waiting = there
                        fetch(c, there)                    // get it now, so Install is instant later
                        found(there, said.optString("name", there.toString()))
                    }
                }
            } catch (e: Exception) {
                // no laptop right now: ask again next time the app opens
            }
        }.start()
    }

    /** Fetches that version into the app's own folder, once. Installs after if he already asked. */
    private fun fetch(c: Context, version: Int) {
        val into = fileFor(c, version)
        synchronized(lock) {
            if (getting == version) return                  // already on its way
            if (into.exists() && into.length() > 100000) {   // already here from an earlier look
                if (askedFor == version) { askedFor = 0; hand.post { install(c, into) } }
                return
            }
            getting = version
        }
        Thread {
            val half = File(into.path + ".part")
            var ok = false
            try {
                val address = Vault.get(c, "address")
                val key = Vault.get(c, "key")
                // the key goes in the address too: a laptop on an older M.I.N.D only reads it there
                val ask = Request.Builder().url("$address/phone/app.apk?k=$key")
                    .header("X-Mind-Key", key).build()
                client.newCall(ask).execute().use { answer ->
                    if (answer.isSuccessful) {
                        half.outputStream().use { out -> answer.body?.byteStream()?.copyTo(out) }
                        // only becomes the real file once every byte is here, so a dropped
                        // connection can never leave a half app that Android refuses to install
                        if (half.length() > 100000) { half.renameTo(into); ok = true }
                    }
                }
            } catch (e: Exception) {
                // no signal: the next look tries again
            }
            if (!ok) half.delete()
            tidy(c, version)
            val wanted: Boolean
            synchronized(lock) {
                getting = 0
                wanted = askedFor == version
                if (wanted) askedFor = 0
            }
            if (wanted) hand.post {
                if (ok) install(c, into) else Toast.makeText(c, "Couldn't get the new app", Toast.LENGTH_LONG).show()
            }
        }.start()
    }

    /** The Install button: the file is usually already here, so Android's installer opens at once. */
    fun offer(c: Context, version: Int) {
        val into = fileFor(c, version)
        if (into.exists() && into.length() > 100000) return install(c, into)
        synchronized(lock) { askedFor = version }           // it is still coming: install the moment it lands
        Toast.makeText(c, "Getting it from your laptop...", Toast.LENGTH_SHORT).show()
        fetch(c, version)
    }

    /** The Update button, which doesn't know the version: use the one we were told about. */
    fun offerLatest(c: Context, mine: Int) {
        if (waiting > 0) return offer(c, waiting)
        lookForOne(c, mine) { there, _ -> hand.post { offer(c, there) } }
    }

    /** Old versions left behind take up room on the phone for nothing. */
    private fun tidy(c: Context, keep: Int) {
        try {
            val here = c.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS) ?: return
            for (f in here.listFiles() ?: return) {
                if (f.name.startsWith("mind") && f.name.endsWith(".apk") && f.name != "mind-$keep.apk") f.delete()
            }
        } catch (e: Exception) {}
    }

    private fun install(c: Context, file: File) = Installer.run(c, file)
}
