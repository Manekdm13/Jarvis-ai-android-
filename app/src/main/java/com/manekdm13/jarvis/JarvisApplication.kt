package com.manekdm13.jarvis

import android.app.Application

/**
 * Reconciles the encrypted task ledger as soon as the app process starts,
 * rather than waiting for the user to open the Agent screen.
 *
 * WorkManager persists scheduled work across process death and reboot;
 * startup reconciliation repairs the ledger/queue handoff gap.
 */
class JarvisApplication : Application() {
    override fun onCreate() {
        super.onCreate()
        val engine = JarvisTaskEngine(this)
        engine.load()
            .filter { it.status == JarvisTaskStatus.IN_PROGRESS }
            .forEach { task -> JarvisTaskScheduler.enqueue(this, task.id) }
    }
}
