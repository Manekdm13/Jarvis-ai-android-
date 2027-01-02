package com.manekdm13.jarvis

import android.app.NotificationManager
import android.content.ComponentName
import android.content.Context
import android.os.Build
import android.provider.Settings
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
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
            val saved = runCatching {
                context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                    .edit()
                    .putBoolean(CONSENT_PREFERENCE_KEY, accepted)
                    .commit()
            }.getOrDefault(false)
            if (saved) {
                processConsentDenied = !accepted
            } else if (!accepted) {
                // Preferences may still say "accepted"; never trust that stale value after
                // an unsuccessful withdrawal during this process lifetime.
                processConsentDenied = true
            }
            recent.clear()
            saved
        }

        private fun hasDisclosureConsentLocked(context: Context): Boolean {
            if (processConsentDenied) return false
            return runCatching {
                context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                    .getBoolean(CONSENT_PREFERENCE_KEY, false)
            }.getOrDefault(false)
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
