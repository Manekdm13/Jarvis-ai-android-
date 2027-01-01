package com.manekdm13.jarvis

import android.content.Context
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
            if (!hasDisclosureConsentLocked(this)) {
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
        internal const val CONSENT_PREFERENCE_KEY = "notification_access_disclosure_v1_accepted"

        fun setDisclosureConsent(context: Context, accepted: Boolean): Boolean = synchronized(lock) {
            val saved = runCatching {
                context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                    .edit()
                    .putBoolean(CONSENT_PREFERENCE_KEY, accepted)
                    .commit()
            }.getOrDefault(false)
            // Consent changes invalidate every notification collected under the previous state.
            // Clear even when persistence fails so this process fails closed.
            recent.clear()
            saved
        }

        private fun hasDisclosureConsentLocked(context: Context): Boolean = runCatching {
            context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
                .getBoolean(CONSENT_PREFERENCE_KEY, false)
        }.getOrDefault(false)

        fun digest(context: Context): String = synchronized(lock) {
            if (!hasDisclosureConsentLocked(context)) {
                recent.clear()
                return@synchronized "Review and accept the notification-access disclosure before reading notifications."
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
