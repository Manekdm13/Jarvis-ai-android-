package com.manekdm13.jarvis

import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.os.Build
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import android.util.AtomicFile
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** Short in-memory notification digest. Notification text is not persisted by this service. */
class JarvisNotificationListener : NotificationListenerService() {
    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        val item = sbn ?: return
        synchronized(lock) {
            // Check consent before reading notification text, and keep extraction +
            // insertion serialized with withdrawal so no content crosses the gate.
            if (!hasDisclosureConsentLocked(this) || !isNotificationAccessEnabled(this)) {
                recent.clear()
                return@synchronized
            }
            val extras = item.notification.extras
            val title = extras.getCharSequence("android.title")?.toString()?.trim().orEmpty().take(256)
            val text = (
                extras.getCharSequence("android.bigText")?.toString()?.trim()
                    ?.takeIf { it.isNotBlank() }
                    ?: extras.getCharSequence("android.text")?.toString()?.trim().orEmpty()
                ).take(2_000)
            if (title.isBlank() && text.isBlank()) return@synchronized
            recent.removeAll { it.key == item.key }
            recent.add(0, Notice(item.key, item.packageName, title, text, item.postTime))
            while (recent.size > 30) recent.removeAt(recent.lastIndex)
        }
    }
    override fun onListenerDisconnected() {
        synchronized(lock) { recent.clear() }
        super.onListenerDisconnected()
    }

    override fun onDestroy() {
        synchronized(lock) { recent.clear() }
        super.onDestroy()
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        sbn ?: return
        synchronized(lock) { recent.removeAll { it.key == sbn.key } }
    }
    companion object {
        private data class Notice(val key: String, val packageName: String, val title: String, val text: String, val time: Long)
        private val lock = Any()
        private val recent = mutableListOf<Notice>()
        // A failed withdrawal must still close the collector for this process lifetime.
        // A later successful explicit consent decision is the only operation that resets it.
        private var processConsentDenied = false
        internal const val WITHDRAWAL_MARKER_FILE = "jarvis_notification_consent_withdrawn_v1"
        private const val WITHDRAWAL_MARKER_CONTENT = "notification-consent-withdrawn-v1"
        internal const val CONSENT_PREFERENCE_KEY = "notification_access_disclosure_v1_accepted"

        /**
         * Read the system-owned listener grant independently from the app's disclosure consent.
         * Android exposes the supported query from API 27; API 26 falls back to the secure
         * enabled-listener component list because the app still supports API 26.
         */
        /** Effective owner consent, including a fail-closed in-process withdrawal override. */
        fun hasDisclosureConsent(context: Context): Boolean = synchronized(lock) {
            hasDisclosureConsentLocked(context)
        }

        fun isNotificationAccessEnabled(context: Context): Boolean = runCatching {
            val component = ComponentName(context, JarvisNotificationListener::class.java)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
                context.getSystemService(NotificationManager::class.java)
                    ?.isNotificationListenerAccessGranted(component) == true
            } else {
                isListenerComponentEnabled(
                    Settings.Secure.getString(context.contentResolver, "enabled_notification_listeners"),
                    component
                )
            }
        }.getOrDefault(false)

        internal fun isListenerComponentEnabled(enabledListeners: String?, component: ComponentName): Boolean =
            enabledListeners.orEmpty().split(':').any { entry ->
                ComponentName.unflattenFromString(entry.trim()) == component
            }

        fun setDisclosureConsent(context: Context, accepted: Boolean): Boolean = synchronized(lock) {
            recent.clear()
            if (!accepted) {
                // Close the in-process gate before touching storage. Persist a separate,
                // app-private withdrawal tombstone first so a failed SharedPreferences
                // commit cannot resurrect stale consent after process death.
                processConsentDenied = true
                val markerSaved = writeWithdrawalMarker(context)
                val preferenceSaved = runCatching {
                    context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                        .edit()
                        .putBoolean(CONSENT_PREFERENCE_KEY, false)
                        .commit()
                }.getOrDefault(false)
                val durableDenial = markerSaved || preferenceSaved
                processConsentDenied = !durableDenial
                return@synchronized durableDenial
            }

            // Re-consent is effective only after the accepted preference is committed
            // and the withdrawal tombstone has been removed. A crash before both steps
            // complete remains fail-closed.
            val preferenceSaved = runCatching {
                context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                    .edit()
                    .putBoolean(CONSENT_PREFERENCE_KEY, true)
                    .commit()
            }.getOrDefault(false)
            if (!preferenceSaved) {
                processConsentDenied = true
                return@synchronized false
            }
            val markerCleared = clearWithdrawalMarker(context)
            processConsentDenied = !markerCleared
            markerCleared
        }

        private fun withdrawalMarker(context: Context): File =
            File(context.noBackupFilesDir, WITHDRAWAL_MARKER_FILE)

        private fun writeWithdrawalMarker(context: Context): Boolean = runCatching {
            val marker = AtomicFile(withdrawalMarker(context))
            var output: FileOutputStream? = null
            try {
                val stream = marker.startWrite()
                output = stream
                stream.write(WITHDRAWAL_MARKER_CONTENT.toByteArray(Charsets.UTF_8))
                marker.finishWrite(stream)
                output = null
                hasWithdrawalMarker(context)
            } catch (error: Exception) {
                output?.let(marker::failWrite)
                false
            }
        }.getOrDefault(false)

        private fun clearWithdrawalMarker(context: Context): Boolean = runCatching {
            val markerFile = withdrawalMarker(context)
            AtomicFile(markerFile).delete()
            !hasWithdrawalMarker(context)
        }.getOrDefault(false)

        private fun hasWithdrawalMarker(context: Context): Boolean = runCatching {
            val marker = withdrawalMarker(context)
            // Treat AtomicFile's base, legacy backup, and in-progress new file as
            // evidence of withdrawal. A crash during the atomic rename must not
            // turn an incomplete marker into permission to read notifications.
            marker.exists() ||
                File(marker.path + ".bak").exists() ||
                File(marker.path + ".new").exists()
        }.getOrDefault(true)

        private fun hasDisclosureConsentLocked(context: Context): Boolean {
            if (processConsentDenied || hasWithdrawalMarker(context)) return false
            return runCatching {
                context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                    .getBoolean(CONSENT_PREFERENCE_KEY, false)
            }.getOrDefault(false)
        }

        /** Test-only lifecycle hook to model a fresh process reading persisted consent state. */
        internal fun resetInMemoryWithdrawalForTests() = synchronized(lock) {
            processConsentDenied = false
            recent.clear()
        }

        fun digest(context: Context): String = synchronized(lock) {
            if (!hasDisclosureConsentLocked(context)) {
                recent.clear()
                return@synchronized "Review and accept the notification-access disclosure before reading notifications."
            }
            if (!isNotificationAccessEnabled(context)) {
                recent.clear()
                return@synchronized "Enable JARVIS notification access in Android Settings before reading notifications."
            }
            if (recent.isEmpty()) return@synchronized "No notifications observed since notification access was enabled."
            val clock = SimpleDateFormat("HH:mm", Locale.getDefault())
            recent.take(20).joinToString("\n\n") {
                val app = it.packageName.substringAfterLast('.')
                val heading = it.title.ifBlank { app }
                "[$app • ${clock.format(Date(it.time))}] $heading\n${it.text}".take(900)
            }
        }
    }
}
