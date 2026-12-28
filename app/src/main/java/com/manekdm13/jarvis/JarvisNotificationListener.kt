package com.manekdm13.jarvis

import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import android.app.Notification
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * Notification access bridge.
 *
 * Posted/removed events are deliberately ignored. Notification contents are
 * read only from activeNotifications when the owner explicitly asks JARVIS
 * to inspect notifications; no rolling background cache is maintained.
 */
class JarvisNotificationListener : NotificationListenerService() {
    override fun onListenerConnected() {
        super.onListenerConnected()
        instance = this
    }

    override fun onListenerDisconnected() {
        if (instance === this) instance = null
        super.onListenerDisconnected()
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        // Do not inspect or cache notification content in the background.
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        // No notification cache exists to update.
    }

    private fun readActiveNotificationsOnRequest(): String {
        return try {
            val active = activeNotifications
                ?.sortedByDescending { it.postTime }
                ?.take(MAX_ITEMS)
                .orEmpty()
            if (active.isEmpty()) {
                return "There are no currently active notifications to inspect."
            }

            val clock = SimpleDateFormat("HH:mm", Locale.getDefault())
            active.mapNotNull { item ->
                val notification = item.notification ?: return@mapNotNull null
                // Android marks secret notifications as private. Do not expose them.
                if (notification.visibility == Notification.VISIBILITY_SECRET) return@mapNotNull null
                val extras = notification.extras ?: return@mapNotNull null
                val title = extras.getCharSequence("android.title")?.toString()?.trim().orEmpty()
                val text = extras.getCharSequence("android.bigText")?.toString()?.trim()
                    ?.takeIf { it.isNotBlank() }
                    ?: extras.getCharSequence("android.text")?.toString()?.trim().orEmpty()
                if (title.isBlank() && text.isBlank()) return@mapNotNull null
                val app = item.packageName.substringAfterLast('.')
                val heading = title.ifBlank { app }
                "[$app • ${clock.format(Date(item.postTime))}] $heading\n${text.take(MAX_TEXT_CHARS)}"
            }.take(MAX_ITEMS).joinToString("\n\n")
                .ifBlank { "No readable, non-private notification text is currently available." }
                .take(MAX_TOTAL_CHARS)
        } catch (_: SecurityException) {
            "Notification access is not currently available. Check the Android notification-access setting."
        } catch (error: Exception) {
            "I couldn't inspect the currently active notifications: ${error.message ?: "unknown error"}"
        }
    }

    companion object {
        private const val MAX_ITEMS = 20
        private const val MAX_TEXT_CHARS = 500
        private const val MAX_TOTAL_CHARS = 8_000

        @Volatile private var instance: JarvisNotificationListener? = null

        fun isConnected(): Boolean = instance != null

        /**
         * Called only by the explicit user command. Returns a one-time snapshot;
         * no content is saved in preferences, a database, or an in-memory cache.
         */
        fun digest(): String = instance?.readActiveNotificationsOnRequest()
            ?: "Notification access is not connected. Enable JARVIS in Android's Notification access settings, then ask again."
    }
}
