package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class JarvisTaskRecoveryPolicyTest {
    @Test
    fun onlyInProgressTasksAreSelectedForStartupRecovery() {
        val tasks = listOf(
            task("running-a", JarvisTaskStatus.IN_PROGRESS),
            task("planned", JarvisTaskStatus.PLANNED),
            task("waiting-approval", JarvisTaskStatus.WAITING_FOR_APPROVAL),
            task("completed", JarvisTaskStatus.COMPLETED),
            task("cancelled", JarvisTaskStatus.CANCELLED),
            task("failed", JarvisTaskStatus.FAILED),
            task("running-b", JarvisTaskStatus.IN_PROGRESS)
        )

        assertEquals(
            listOf("running-a", "running-b"),
            JarvisTaskRecovery.pendingTaskIds(tasks)
        )
    }

    @Test
    fun recoverySelectionDropsBlankIdsAndDuplicates() {
        val tasks = listOf(
            task("same-id", JarvisTaskStatus.IN_PROGRESS),
            task("same-id", JarvisTaskStatus.IN_PROGRESS),
            task(" ", JarvisTaskStatus.IN_PROGRESS)
        )

        assertEquals(listOf("same-id"), JarvisTaskRecovery.pendingTaskIds(tasks))
    }

    private fun task(id: String, status: JarvisTaskStatus) = JarvisTask(
        id = id,
        title = "Recovery test",
        status = status,
        createdAt = 1L,
        updatedAt = 1L
    )
}
