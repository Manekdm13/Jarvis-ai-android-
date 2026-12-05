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
}
