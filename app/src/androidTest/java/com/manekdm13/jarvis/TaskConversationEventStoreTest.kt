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

}
