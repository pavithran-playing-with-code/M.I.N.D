package ai.mind.app

import android.Manifest
import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.view.Gravity
import android.view.ViewGroup
import android.webkit.JavascriptInterface
import android.webkit.PermissionRequest
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceRequest
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.LinearLayout
import android.widget.TextView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AppCompatActivity
import androidx.biometric.BiometricManager
import androidx.biometric.BiometricPrompt
import androidx.core.content.ContextCompat
import com.journeyapps.barcodescanner.ScanContract
import com.journeyapps.barcodescanner.ScanOptions

/**
 * The shell. It shows the very same page your laptop serves, so every M.I.N.D update
 * still reaches the app by itself - only this shell needs a new install, and rarely.
 */
class MainActivity : AppCompatActivity() {

    private lateinit var web: WebView
    private var picking: ValueCallback<Array<Uri>>? = null

    private val pickFile = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { got ->
        val back = if (got.resultCode == RESULT_OK) got.data?.data else null
        picking?.onReceiveValue(if (back != null) arrayOf(back) else null)
        picking = null
    }

    private val askNotify = registerForActivityResult(ActivityResultContracts.RequestPermission()) { }

    private val scanCode = registerForActivityResult(ScanContract()) { got ->
        val read = got.contents
        if (read == null) askForAddress()      // they backed out of the camera
        else if (!useTheCode(read)) {
            Toast.makeText(this, "That isn't a M.I.N.D code", Toast.LENGTH_LONG).show()
            askForAddress()
        }
    }

    override fun onCreate(saved: Bundle?) {
        super.onCreate(saved)
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED
        ) {
            askNotify.launch(Manifest.permission.POST_NOTIFICATIONS)
        }
        // The page on your phone can hand this app the laptop's address: mind://setup?a=https://...
        // Only the address travels that way, never your pairing key: any app can claim a link like this.
        val handed = intent?.data?.takeIf { it.scheme == "mind" }?.getQueryParameter("a").orEmpty()
        val address = if (looksLikeMind(handed)) handed.trimEnd('/') else Vault.get(this, "address")
        if (address.isEmpty()) askForAddress() else {
            Vault.put(this, "address", address)
            openMind(address)
        }
    }

    // the app is singleTask, so a second tap on that link comes in here, not through onCreate
    override fun onNewIntent(fresh: Intent) {
        super.onNewIntent(fresh)
        val handed = fresh.data?.takeIf { it.scheme == "mind" }?.getQueryParameter("a").orEmpty()
        if (looksLikeMind(handed) && Vault.get(this, "address").isEmpty()) {
            Vault.put(this, "address", handed.trimEnd('/'))
            openMind(handed.trimEnd('/'))
        }
    }

    private fun looksLikeMind(said: String) = said.startsWith("https://") && said.length >= 12

    /** The QR code on the laptop is the address with the pairing secret after a # */
    private fun useTheCode(read: String): Boolean {
        val parts = read.trim().split("#", limit = 2)
        val address = parts[0].removeSuffix("/phone").trimEnd('/')
        if (!looksLikeMind(address)) return false
        Vault.put(this, "address", address)
        openMind(address, if (parts.size > 1) "#" + parts[1] else "")
        return true
    }

    // ---------- first run: where is your laptop ----------

    private fun askForAddress() {
        val box = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(60, 160, 60, 60)
            setBackgroundColor(Color.parseColor("#060a0f"))
        }
        box.addView(TextView(this).apply {
            text = "M.I.N.D"
            setTextColor(Color.parseColor("#3ee0ff"))
            textSize = 34f
            gravity = Gravity.CENTER
        })
        box.addView(TextView(this).apply {
            text = "\nOn your laptop say \"Mind, set up my phone\".\nThen point this at the square code it shows.\n"
            setTextColor(Color.parseColor("#9fb4c4"))
            textSize = 15f
            gravity = Gravity.CENTER
        })
        box.addView(Button(this).apply {
            text = "Scan the code"
            setOnClickListener {
                scanCode.launch(ScanOptions()
                    .setDesiredBarcodeFormats(ScanOptions.QR_CODE)
                    .setPrompt("Point at the code on your laptop")
                    .setBeepEnabled(false)
                    .setOrientationLocked(false))
            }
        })
        box.addView(TextView(this).apply {
            // so you can always see which app you are looking at
            text = "\n\nM.I.N.D app " + try {
                packageManager.getPackageInfo(packageName, 0).versionName
            } catch (e: Exception) { "?" }
            setTextColor(Color.parseColor("#3a5160"))
            textSize = 12f
            gravity = Gravity.CENTER
        })
        setContentView(box, ViewGroup.LayoutParams(-1, -1))
    }

    // ---------- the app itself ----------

    private fun openMind(address: String, pairing: String = "") {
        web = WebView(this)
        web.setBackgroundColor(Color.parseColor("#060a0f"))
        with(web.settings) {
            javaScriptEnabled = true
            domStorageEnabled = true
            mediaPlaybackRequiresUserGesture = false   // Mind's voice answers play by themselves
            databaseEnabled = true
            allowFileAccess = false
            allowContentAccess = false
        }
        web.addJavascriptInterface(Bridge(), "MindApp")

        web.webViewClient = object : WebViewClient() {
            // Only ever your own laptop. Anything else opens in a normal browser, never in here.
            override fun shouldOverrideUrlLoading(view: WebView, ask: WebResourceRequest): Boolean {
                val going = ask.url.toString()
                if (going.startsWith(address)) return false
                startActivity(Intent(Intent.ACTION_VIEW, ask.url))
                return true
            }
        }
        web.webChromeClient = object : WebChromeClient() {
            override fun onPermissionRequest(ask: PermissionRequest) {
                if (ask.origin.toString().trimEnd('/').startsWith(address)) ask.grant(ask.resources)
                else ask.deny()
            }
            override fun onShowFileChooser(
                view: WebView, back: ValueCallback<Array<Uri>>, params: FileChooserParams
            ): Boolean {
                picking?.onReceiveValue(null)
                picking = back
                return try { pickFile.launch(params.createIntent()); true } catch (e: Exception) { picking = null; false }
            }
        }
        web.setDownloadListener { url, _, _, kind, _ ->
            val job = DownloadManager.Request(Uri.parse(url))
            job.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
            job.setMimeType(kind)
            getSystemService(DownloadManager::class.java).enqueue(job)
        }
        web.loadUrl("$address/phone$pairing")
        setContentView(web, ViewGroup.LayoutParams(-1, -1))
        lookForANewerApp()
    }

    /** Is a newer app waiting on the laptop? (The page itself updates on its own.) */
    private fun lookForANewerApp() {
        val mine = try {
            packageManager.getPackageInfo(packageName, 0).longVersionCode.toInt()
        } catch (e: Exception) { 0 }
        Upgrade.lookForOne(this, mine) { there, name ->
            runOnUiThread {
                androidx.appcompat.app.AlertDialog.Builder(this)
                    .setTitle("New M.I.N.D app")
                    .setMessage("Version " + name + " is ready on your laptop. Install it?")
                    .setPositiveButton("Install") { _, _ -> Upgrade.offer(this, there) }
                    .setNegativeButton("Later", null)
                    .show()
            }
        }
    }

    override fun onBackPressed() {
        if (this::web.isInitialized && web.canGoBack()) web.goBack() else super.onBackPressed()
    }

    /**
     * Android's own fingerprint box. A WebView cannot do web passkeys, so the page asks for this
     * instead and then swaps its key for a 12-hour pass.
     */
    private fun askForFinger() {
        val can = BiometricManager.from(this).canAuthenticate(
            BiometricManager.Authenticators.BIOMETRIC_STRONG or BiometricManager.Authenticators.DEVICE_CREDENTIAL)
        if (can != BiometricManager.BIOMETRIC_SUCCESS) {
            // no fingerprint and no PIN on this phone: nothing to check against
            answerFinger(can == BiometricManager.BIOMETRIC_ERROR_NO_HARDWARE ||
                         can == BiometricManager.BIOMETRIC_ERROR_NONE_ENROLLED)
            return
        }
        val box = BiometricPrompt(this, ContextCompat.getMainExecutor(this),
            object : BiometricPrompt.AuthenticationCallback() {
                override fun onAuthenticationSucceeded(got: BiometricPrompt.AuthenticationResult) = answerFinger(true)
                override fun onAuthenticationError(code: Int, said: CharSequence) = answerFinger(false)
            })
        box.authenticate(BiometricPrompt.PromptInfo.Builder()
            .setTitle("M.I.N.D")
            .setSubtitle("Your fingerprint opens your laptop")
            .setAllowedAuthenticators(BiometricManager.Authenticators.BIOMETRIC_STRONG or
                                      BiometricManager.Authenticators.DEVICE_CREDENTIAL)
            .build())
    }

    private fun answerFinger(ok: Boolean) {
        runOnUiThread { web.evaluateJavascript("window.mindFinger && window.mindFinger($ok)", null) }
    }

    /** The page hands the shell its pairing key, so the alert line can open by itself. */
    inner class Bridge {
        @JavascriptInterface
        fun fingerprint() {
            runOnUiThread { askForFinger() }
        }

        @JavascriptInterface
        fun paired(key: String) {
            if (key.length < 8) return
            Vault.put(this@MainActivity, "key", key)
            Heartbeat.schedule(this@MainActivity)   // opening the app also re-arms the wake-up
            MindService.start(this@MainActivity)
        }

        @JavascriptInterface
        fun forgotten() {
            Vault.forget(this@MainActivity)
            MindService.stop(this@MainActivity)
        }

        @JavascriptInterface
        fun isApp(): Boolean = true

        /** Which app this is, so its own Controls can say "up to date" or offer the newer one. */
        @JavascriptInterface
        fun version(): String = try {
            val got = packageManager.getPackageInfo(packageName, 0)
            got.longVersionCode.toString() + "|" + (got.versionName ?: "")
        } catch (e: Exception) { "0|" }

        /** The Update button in Controls: fetch the newer app from the laptop and hand it to Android. */
        @JavascriptInterface
        fun update() {
            val mine = try {
                packageManager.getPackageInfo(packageName, 0).longVersionCode.toInt()
            } catch (e: Exception) { 0 }
            runOnUiThread { Upgrade.offerLatest(this@MainActivity, mine) }
        }
    }
}
