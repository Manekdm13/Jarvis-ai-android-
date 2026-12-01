package com.manekdm13.jarvis

import android.content.Context

/**
 * Reconciles the encrypted task ledger with WorkManager when the app process starts.
 *
 * WorkManager normally restores its own persisted work after process death/reboot. This
 * reconciliation covers the gap where a task was durably marked IN_PROGRESS but its work
 * request is no longer present (for example, after a worker was interrupted and cancelled).
 * Unique-work KEEP makes repeated startup reconciliation idempotent.
 */
internal object JarvisTaskRecovery {
    internal fun pendingTaskIds(tasks: List<JarvisTask>): List<String> =
        tasks.asSequence()
            .filter { it.status == JarvisTaskStatus.IN_PROGRESS }
            .map { it.id }
            .filter { it.isNotBlank() }
            .distinct()
            .toList()

    fun recoverPending(context: Context): Int {
        val engine = JarvisTaskEngine(context.applicationContext)
        val taskIds = pendingTaskIds(engine.load())
        taskIds.forEach { taskId -> JarvisTaskScheduler.enqueue(context, taskId) }
        return taskIds.size
    }
}
