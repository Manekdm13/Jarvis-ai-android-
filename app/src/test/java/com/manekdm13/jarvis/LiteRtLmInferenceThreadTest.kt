package com.manekdm13.jarvis

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import org.junit.Assert.assertEquals
import org.junit.Test
import java.util.Collections
import java.util.concurrent.atomic.AtomicInteger

class LiteRtLmInferenceThreadTest {
    @Test
    fun nativeOperationsStayOnOneThreadAndNeverOverlap() = runBlocking {
        val active = AtomicInteger(0)
        val maximumActive = AtomicInteger(0)
        val threadIds = Collections.synchronizedSet(mutableSetOf<Long>())

        val operations = (0 until 12).map {
            async(Dispatchers.Default) {
                withContext(LiteRtLmInferenceThread.dispatcher) {
                    val threadBefore = Thread.currentThread().id
                    threadIds += threadBefore
                    val nowActive = active.incrementAndGet()
                    maximumActive.updateAndGet { previous -> maxOf(previous, nowActive) }
                    try {
                        delay(5)
                        assertEquals(threadBefore, Thread.currentThread().id)
                    } finally {
                        active.decrementAndGet()
                    }
                }
            }
        }
        operations.awaitAll()

        assertEquals("Native calls must be confined to one OS thread.", 1, threadIds.size)
        assertEquals("Native calls must never overlap.", 1, maximumActive.get())
    }
}
