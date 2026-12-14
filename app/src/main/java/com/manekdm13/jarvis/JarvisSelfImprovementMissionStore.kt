package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keystore-encrypted durable mission ledger.
 *
 * A mission is runnable only when its explicit user approval is persisted and its
 * expiry is still in the future. Corrupt data is preserved and mutations fail closed.
 * A separate encrypted high-water mark rejects wall-clock rollback across app restarts.
 * This is rollback detection, not a trusted time source: a rooted device or deletion of
 * app data/keys remains outside this local control-plane guarantee.
 */
internal class JarvisSelfImprovementMissionStore(context: Context) {
    private val appContext = context.applicationContext
    private val preferences = appContext.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)
    private val observedClock = JarvisEncryptedPreferences(
        context = appContext,
        preferencesName = CLOCK_PREFERENCES_NAME,
        keyAlias = CLOCK_KEY_ALIAS
    )

    var loadError: String? = null
        private set

    fun loadAll(): List<JarvisSelfImprovementMission> = synchronized(LOCK) {
        loadError = null
        val encrypted = preferences.getString(KEY_CIPHERTEXT, null) ?: return@synchronized emptyList()
        try {
            decode(decrypt(encrypted))
        } catch (_: Exception) {
            loadError = "The encrypted self-improvement mission ledger could not be opened. Stored data was preserved."
            emptyList()
        }
    }

    fun findRunnable(nowMillis: Long): List<JarvisSelfImprovementMission> =
        loadAll().filter {
            it.approvedByUser && it.createdAtMillis <= nowMillis && it.expiresAtMillis > nowMillis
        }

    /**
     * Hold the mission-ledger lock while the caller commits its corresponding attempt
     * transition. The encrypted high-water mark prevents a backward wall-clock adjustment
     * from extending a persisted approval after the app has observed a later time.
         */
    fun <T> withRunnableMission(
        mission: JarvisSelfImprovementMission,
        nowMillis: Long,
        action: () -> T
    ): T = synchronized(LOCK) {
        require(nowMillis >= 0L) { "The local clock returned an invalid timestamp." }
        val lastObserved = observedClock.getString(KEY_LAST_OBSERVED_MILLIS, null)?.let {
            it.toLongOrNull() ?: throw IllegalStateException("The encrypted clock high-water mark is invalid.")
        }
        require(lastObserved == null || nowMillis >= lastObserved) {
            "The device clock moved backwards; refusing self-improvement authorization or progress."
        }
        require(mission.createdAtMillis <= nowMillis && mission.expiresAtMillis > nowMillis) {
            "The self-improvement mission is not currently valid."
        }
        val persisted = findRunnable(nowMillis).firstOrNull { it.id == mission.id }
        check(loadError == null) {
            loadError ?: "Mission ledger is unavailable; refusing sandbox progress."
        }
        require(persisted == mission) {
            "The requested mission is not the exact currently approved persisted mission."
        }
        check(observedClock.putStrings(mapOf(KEY_LAST_OBSERVED_MILLIS to nowMillis.toString()))) {
            "Could not persist the encrypted clock high-water mark; refusing sandbox progress."
        }
        action()
    }

    fun save(mission: JarvisSelfImprovementMission) = synchronized(LOCK) {
        val existing = loadForMutation()
        val updated = existing.filterNot { it.id == mission.id } + mission
        require(updated.size <= MAX_MISSIONS) { "The mission ledger is full; archive an old mission first." }
        write(updated)
    }

    /** Revocation is durable and does not erase the mission's audit record. */
    fun revoke(missionId: String): Boolean = synchronized(LOCK) {
        require(missionId.isNotBlank())
        val existing = loadForMutation()
        val target = existing.firstOrNull { it.id == missionId } ?: return@synchronized false
        if (!target.approvedByUser) return@synchronized false
        write(existing.map { if (it.id == missionId) it.copy(approvedByUser = false) else it })
        true
    }

    private fun loadForMutation(): List<JarvisSelfImprovementMission> {
        val missions = loadAll()
        check(loadError == null) {
            loadError ?: "Mission ledger is unavailable; refusing to overwrite stored data."
        }
        return missions
    }

    private fun decode(raw: String): List<JarvisSelfImprovementMission> {
        val array = JSONArray(raw)
        val missions = (0 until array.length()).map { index ->
            val item = requireNotNull(array.optJSONObject(index)) { "Mission entry $index is not an object." }
            val domains = item.getJSONArray("allowedDomains")
            val parsedDomains = (0 until domains.length()).map { domainIndex ->
                JarvisSelfImprovementDomain.valueOf(domains.getString(domainIndex))
            }.toSet()
            JarvisSelfImprovementMission(
                id = item.getString("id"),
                goal = item.getString("goal"),
                approvedByUser = item.getBoolean("approvedByUser"),
                createdAtMillis = item.getLong("createdAtMillis"),
                expiresAtMillis = item.getLong("expiresAtMillis"),
                maxChangedFiles = item.getInt("maxChangedFiles"),
                maxBuildMinutes = item.getInt("maxBuildMinutes"),
                maxNetworkMegabytes = item.getInt("maxNetworkMegabytes"),
                allowedDomains = parsedDomains,
                allowedPaths = item.optJSONArray("allowedPaths")?.let { paths ->
                    (0 until paths.length()).map { paths.getString(it) }.toSet()
                } ?: JarvisSelfImprovementMission.DEFAULT_ALLOWED_PATHS
            )
        }
        require(missions.map { it.id }.distinct().size == missions.size) { "Mission ledger contains duplicate IDs." }
        return missions
    }

    private fun write(missions: List<JarvisSelfImprovementMission>) {
        val array = JSONArray()
        missions.forEach { mission ->
            array.put(JSONObject().apply {
                put("id", mission.id)
                put("goal", mission.goal)
                put("approvedByUser", mission.approvedByUser)
                put("createdAtMillis", mission.createdAtMillis)
                put("expiresAtMillis", mission.expiresAtMillis)
                put("maxChangedFiles", mission.maxChangedFiles)
                put("maxBuildMinutes", mission.maxBuildMinutes)
                put("maxNetworkMegabytes", mission.maxNetworkMegabytes)
                put("allowedDomains", JSONArray().apply {
                    mission.allowedDomains.sortedBy { it.name }.forEach { put(it.name) }
                })
                put("allowedPaths", JSONArray().apply {
                    mission.allowedPaths.sorted().forEach { put(it) }
                })
            })
        }
        val encrypted = encrypt(array.toString())
        check(preferences.edit().putString(KEY_CIPHERTEXT, encrypted).commit()) {
            "Could not persist the encrypted self-improvement mission ledger."
        }
    }

    private fun encrypt(value: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = requireNotNull(cipher.iv)
        val ciphertext = cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
        return Base64.encodeToString(iv + ciphertext, Base64.NO_WRAP)
    }

    private fun decrypt(value: String): String {
        val packed = Base64.decode(value, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH) { "Mission ledger is incomplete." }
        val iv = packed.copyOfRange(0, IV_LENGTH)
        val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(TAG_LENGTH_BITS, iv))
        return String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build()
        )
        return generator.generateKey()
    }

    private companion object {
        val LOCK = Any()
        const val PREFERENCES_NAME = "jarvis_self_improvement_missions"
        const val KEY_CIPHERTEXT = "missions_ciphertext_v1"
        const val KEY_ALIAS = "jarvis_self_improvement_missions_v1"
        const val CLOCK_PREFERENCES_NAME = "jarvis_self_improvement_clock"
        const val CLOCK_KEY_ALIAS = "jarvis_self_improvement_clock_v1"
        const val KEY_LAST_OBSERVED_MILLIS = "last_observed_millis_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_MISSIONS = 25
    }
}
