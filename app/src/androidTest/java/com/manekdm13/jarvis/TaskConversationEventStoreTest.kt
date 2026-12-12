package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskConversationEventStoreTest {
    private val context get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun eventSurvivesFreshStoreUntilAcknowledged() {
        val store = TaskConversationEventStore(context)
        val event = store.append("task-one", "Research scholarship options",
            TaskConversationEventStore.Kind.STARTED, "I have started researching this in the background.")
        val recovered = TaskConversationEventStore(context).pending().first { it.id == event.id }
        assertEquals(event.taskId, recovered.taskId)
        assertEquals(event.message, recovered.message)
        assertTrue(TaskConversationEventStore(context).acknowledge(event.id))
        assertFalse(TaskConversationEventStore(context).pending().any { it.id == event.id })
    }

    @Test
    fun multipleTaskEventsRemainOrdered() {
        val store = TaskConversationEventStore(context)
        val first = store.append("ordered-task", "Task", TaskConversationEventStore.Kind.STARTED, "Started.")
        val second = store.append("ordered-task", "Task", TaskConversationEventStore.Kind.PROGRESS, "Still working.")
        try {
            val events = TaskConversationEventStore(context).pending().filter { it.taskId == "ordered-task" }
            assertEquals(listOf(first.id, second.id), events.map { it.id })
        } finally {
            store.acknowledge(first.id)
            store.acknowledge(second.id)
        }
    }
    @Test
    fun lifecycleMilestonesRemainOrderedAcrossFreshStoreInstances() {
        val taskId = "lifecycle-${System.nanoTime()}"
        val store = TaskConversationEventStore(context)
        val kinds = listOf(
            TaskConversationEventStore.Kind.STARTED,
            TaskConversationEventStore.Kind.PROGRESS,
            TaskConversationEventStore.Kind.PROGRESS,
            TaskConversationEventStore.Kind.COMPLETED
        )
        val events = kinds.mapIndexed { index, kind ->
            store.append(taskId, "Background research", kind, "Milestone ${index + 1}")
        }
        try {
            val recovered = TaskConversationEventStore(context).pending()
                .filter { it.taskId == taskId }
            assertEquals(events.map { it.id }, recovered.map { it.id })
            assertEquals(kinds, recovered.map { it.kind })
            assertEquals(listOf("Milestone 1", "Milestone 2", "Milestone 3", "Milestone 4"),
                recovered.map { it.message })
        } finally {
            events.forEach { store.acknowledge(it.id) }
        }
    }


    @Test
    fun remoteEventIsDeduplicatedAcrossFreshStoresAndAfterAcknowledgement() {
        val taskId = "remote-dedupe-${System.nanoTime()}"
        val stableId = "${taskId}|task_finished|2026-12-09T18:00:00Z|result"
        val firstStore = TaskConversationEventStore(context)
        val first = firstStore.appendOnce(
            stableId, taskId, "Self-improvement mission",
            TaskConversationEventStore.Kind.COMPLETED, "Mission completed."
        )
        assertTrue("First remote event should be persisted", first != null)

        val afterRestart = TaskConversationEventStore(context)
        assertEquals("Repeated polling must not append a duplicate", null, afterRestart.appendOnce(
            stableId, taskId, "Self-improvement mission",
            TaskConversationEventStore.Kind.COMPLETED, "Mission completed."
        ))
        assertEquals(1, afterRestart.pending().count { it.taskId == taskId })

        assertTrue("The conversation may acknowledge the event", afterRestart.acknowledge(requireNotNull(first).id))
        val afterAcknowledgement = TaskConversationEventStore(context)
        assertEquals("Acknowledgement must not erase the deduplication record", null,
            afterAcknowledgement.appendOnce(
                stableId, taskId, "Self-improvement mission",
                TaskConversationEventStore.Kind.COMPLETED, "Mission completed."
            ))
        assertTrue(afterAcknowledgement.pending().none { it.taskId == taskId })
    }

    @Test
    fun distinctRemoteMilestonesArePersistedOnceInOrder() {
        val taskId = "remote-order-${System.nanoTime()}"
        val store = TaskConversationEventStore(context)
        val started = store.appendOnce(
            "${taskId}|task_started|1", taskId, "Self-improvement mission",
            TaskConversationEventStore.Kind.STARTED, "Mission started."
        )
        val completed = store.appendOnce(
            "${taskId}|task_finished|2", taskId, "Self-improvement mission",
            TaskConversationEventStore.Kind.COMPLETED, "Mission completed."
        )
        try {
            assertTrue(started != null)
            assertTrue(completed != null)
            val recovered = TaskConversationEventStore(context).pending().filter { it.taskId == taskId }
            assertEquals(listOf("Mission started.", "Mission completed."), recovered.map { it.message })
        } finally {
            listOfNotNull(started, completed).forEach { store.acknowledge(it.id) }
        }
    }

    @Test
    fun remoteCancellationMilestonePersistsAndDeduplicatesAfterRestart() {
        val taskId = "remote-cancel-${System.nanoTime()}"
        val stableId = "${taskId}|task_cancelled|2026-12-09T19:00:00Z|user-requested"
        val firstStore = TaskConversationEventStore(context)
        val first = firstStore.appendOnce(
            stableId, taskId, "Self-improvement mission",
            TaskConversationEventStore.Kind.CANCELLED, "Mission cancelled by the user."
        )
        assertTrue("Cancellation event should be durably persisted", first != null)

        val afterRestart = TaskConversationEventStore(context)
        val recovered = afterRestart.pending().single { it.taskId == taskId }
        assertEquals(TaskConversationEventStore.Kind.CANCELLED, recovered.kind)
        assertEquals("Mission cancelled by the user.", recovered.message)
        assertEquals(null, afterRestart.appendOnce(
            stableId, taskId, "Self-improvement mission",
            TaskConversationEventStore.Kind.CANCELLED, "Mission cancelled by the user."
        ))
        assertTrue(afterRestart.acknowledge(recovered.id))
    }

}
