package cfd.furai.authsample

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.AtomicFile
import java.io.File
import java.io.FileNotFoundException
import java.security.KeyStore
import java.security.MessageDigest
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import org.json.JSONObject

/** Keystore holds the AES key. Only authenticated ciphertext goes into noBackupFilesDir. */
class KeystoreCredentialStore(context: Context, origin: String) : CredentialStore {
    private val scope = MessageDigest.getInstance("SHA-256").digest(origin.toByteArray())
        .take(12).joinToString("") { "%02x".format(it) }
    private val directory = File(context.noBackupFilesDir, "furai-auth").also { check(it.mkdirs() || it.isDirectory) }
    private val credentialFile = AtomicFile(File(directory, "session-$scope.bin"))
    private val installationFile = AtomicFile(File(directory, "installation.txt"))
    private val alias = "cfd.furai.mobile.refresh.v1.$scope"
    private val aad = "${context.packageName}:$origin:mobile-refresh:v1".toByteArray(Charsets.UTF_8)

    // AtomicFile itself is not a lock. This object is also shared by one process-wide FuraiAuth.
    @Synchronized
    override fun installationId(): String {
        try {
            val existing = installationFile.readFully().toString(Charsets.US_ASCII)
            if (UUID.fromString(existing).toString() == existing) return existing
        } catch (_: Exception) {
            installationFile.delete()
        }
        return UUID.randomUUID().toString().also { writeAtomic(installationFile, it.toByteArray(Charsets.US_ASCII)) }
    }

    @Synchronized
    override fun read(): RefreshCredential? {
        val encrypted = try { credentialFile.readFully() } catch (_: FileNotFoundException) { return null }
        var plaintext: ByteArray? = null
        try {
            require(encrypted.size in 30..8192 && encrypted[0] == 1.toByte())
            val key = keyStore().getKey(alias, null) as? SecretKey ?: error("Key unavailable")
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.DECRYPT_MODE, key, GCMParameterSpec(128, encrypted.copyOfRange(1, 13)))
            cipher.updateAAD(aad)
            plaintext = cipher.doFinal(encrypted.copyOfRange(13, encrypted.size))
            val json = JSONObject(plaintext.toString(Charsets.UTF_8))
            val token = json.getString("refresh_token")
            val id = json.getString("session_id")
            val expiry = json.getLong("expires_at")
            require(Regex("fmr_[A-Za-z0-9_-]{43}").matches(token))
            require(Regex("[0-9a-f]{32}").matches(id) && expiry > 0)
            return RefreshCredential(token, id, expiry)
        } catch (_: Exception) {
            // Restored/tampered file or invalidated key: fail closed, never send unverified bytes.
            credentialFile.delete()
            keyStore().deleteEntry(alias)
            return null
        } finally {
            plaintext?.fill(0)
            encrypted.fill(0)
        }
    }

    @Synchronized
    override fun write(value: RefreshCredential) {
        val plaintext = JSONObject().put("refresh_token", value.token)
            .put("session_id", value.sessionId).put("expires_at", value.expiresAt)
            .toString().toByteArray(Charsets.UTF_8)
        try {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding")
            cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey()) // provider chooses a fresh random IV
            cipher.updateAAD(aad)
            require(cipher.iv.size == 12)
            val encrypted = byteArrayOf(1) + cipher.iv + cipher.doFinal(plaintext)
            writeAtomic(credentialFile, encrypted)
            encrypted.fill(0)
        } finally {
            plaintext.fill(0)
        }
    }

    @Synchronized
    override fun clear() {
        credentialFile.delete()
    }

    private fun keyStore() = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }

    private fun getOrCreateKey(): SecretKey {
        (keyStore().getKey(alias, null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build())
        }.generateKey()
    }

    private fun writeAtomic(file: AtomicFile, bytes: ByteArray) {
        val stream = file.startWrite()
        try {
            stream.write(bytes)
            file.finishWrite(stream)
        } catch (error: Exception) {
            file.failWrite(stream)
            throw error
        }
    }
}
