package ai.mind.app

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.widget.Toast
import java.io.File

/**
 * Puts the new app on the phone through Android's own installer.
 *
 * Why not the old "open the .apk file" way: when it went wrong it said nothing useful - he got a
 * bare "package manager" error and there was no way to tell a half-downloaded file from the phone
 * blocking the install. This way Android hands back the REAL reason, which is shown on screen.
 *
 * Android still asks him to confirm, and always will: only an app from a shop (or a work-managed
 * phone) may replace itself with no question. There is no setting and no trick around that one.
 */
object Installer {
    const val DONE = "ai.mind.app.INSTALL_DONE"

    fun run(c: Context, file: File) {
        try {
            val boss = c.packageManager.packageInstaller
            val how = PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL)
            val id = boss.createSession(how)
            boss.openSession(id).use { session ->
                session.openWrite("app", 0, file.length()).use { out ->
                    file.inputStream().use { it.copyTo(out) }
                    session.fsync(out)
                }
                val tell = PendingIntent.getBroadcast(
                    c, id, Intent(DONE).setPackage(c.packageName),
                    PendingIntent.FLAG_MUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
                session.commit(tell.intentSender)
            }
        } catch (e: Exception) {
            Toast.makeText(c, "Couldn't start the install: " + e.message, Toast.LENGTH_LONG).show()
        }
    }
}

class InstallResult : BroadcastReceiver() {
    override fun onReceive(c: Context, got: Intent) {
        when (got.getIntExtra(PackageInstaller.EXTRA_STATUS, -1)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION -> {
                // Android's own "Update M.I.N.D?" question
                val ask = got.getParcelableExtra<Intent>(Intent.EXTRA_INTENT) ?: return
                ask.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                try { c.startActivity(ask) } catch (e: Exception) {}
            }
            PackageInstaller.STATUS_SUCCESS -> {}
            else -> {
                val why = got.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "it was refused"
                Toast.makeText(c, "The new app didn't install: $why", Toast.LENGTH_LONG).show()
            }
        }
    }
}
