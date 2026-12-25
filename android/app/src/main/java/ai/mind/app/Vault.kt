package ai.mind.app

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Where the laptop's address and the pairing key are kept.
 * The key is locked with Android's own keystore, so it is never written in plain text and
 * no other app on the phone can read it - not even with the file.
 */
object Vault {
    private const val BOX = "mind"
    private const val LOCK = "mind-secret"

    private fun prefs(c: Context) = c.getSharedPreferences(BOX, Context.MODE_PRIVATE)

    private fun lock(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getEntry(LOCK, null) as? KeyStore.SecretKeyEntry)?.let { return it.secretKey }
        val maker = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
        maker.init(
            KeyGenParameterSpec.Builder(
                LOCK, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            ).setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .build()
        )
        return maker.generateKey()
    }

    fun put(c: Context, name: String, value: String) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, lock())
        val sealed = cipher.iv + cipher.doFinal(value.toByteArray())
        prefs(c).edit().putString(name, Base64.encodeToString(sealed, Base64.NO_WRAP)).apply()
    }

    fun get(c: Context, name: String): String {
        val saved = prefs(c).getString(name, null) ?: return ""
        return try {
            val all = Base64.decode(saved, Base64.NO_WRAP)
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, lock(), GCMParameterSpec(128, all, 0, 12))
            String(cipher.doFinal(all, 12, all.size - 12))
        } catch (e: Exception) {
            ""   // (the keystore was cleared, or the phone was reset: pair again)
        }
    }

    fun seen(c: Context): Double = prefs(c).getString("seen", "0")?.toDoubleOrNull() ?: 0.0
    fun sawUpTo(c: Context, at: Double) = prefs(c).edit().putString("seen", at.toString()).apply()
    fun forget(c: Context) = prefs(c).edit().clear().apply()
}
