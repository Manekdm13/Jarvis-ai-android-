package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.fail
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.security.MessageDigest

class AppUpdaterDownloadCleanupTest {
    @Test
    fun apkCopyProducesAnExactDigestAndByteCount() {
        val bytes = "verified JARVIS update payload".toByteArray()
        val output = ByteArrayOutputStream()

        val result = AppUpdater.copyAndDigestApk(
            source = ByteArrayInputStream(bytes),
            destination = output,
            expectedBytes = bytes.size.toLong(),
            operationJob = Job()
        )
        val expectedDigest = MessageDigest.getInstance("SHA-256")
            .digest(bytes)
            .joinToString("") { "%02x".format(it) }

        assertEquals(bytes.size.toLong(), result.byteCount)
        assertEquals(expectedDigest, result.sha256)
        assertArrayEquals(bytes, output.toByteArray())
    }

    @Test
    fun apkCopyStopsBeforeTheNextReadWhenOwnerCancelsVerification() {
        val operationJob = Job()
        val output = ByteArrayOutputStream()
        var reads = 0
        val source = object : InputStream() {
            override fun read(): Int = -1

            override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                reads++
                if (reads == 1) {
                    buffer[offset] = 0x2a
                    operationJob.cancel(CancellationException("Owner cancelled update verification."))
                    return 1
                }
                fail("APK verification attempted another input read after cancellation.")
                return -1
            }
        }

        val error = runCatching {
            AppUpdater.copyAndDigestApk(
                source = source,
                destination = output,
                expectedBytes = 1024L,
                operationJob = operationJob
            )
        }.exceptionOrNull()

        assertTrue("Cancellation must abort APK verification.", error is CancellationException)
        assertEquals("Only the first chunk may be read.", 1, reads)
        assertArrayEquals(byteArrayOf(0x2a), output.toByteArray())
    }

    @Test
    fun successfulRemovalDoesNotNeedAStatusQuery() {
        var queried = false

        val removed = AppUpdater.removeDownloadAndConfirmGone(
            remove = { 1 },
            queryStatus = {
                queried = true
                8
            }
        )

        assertTrue(removed)
        assertFalse(queried)
    }

    @Test
    fun zeroRemovalCountRequiresProviderConfirmationThatRowIsGone() {
        assertTrue(
            AppUpdater.removeDownloadAndConfirmGone(
                remove = { 0 },
                queryStatus = { null }
            )
        )
    }

    @Test
    fun existingCompletedRowKeepsItsRecoveryHandleWhenRemovalFails() {
        assertFalse(
            AppUpdater.removeDownloadAndConfirmGone(
                remove = { 0 },
                queryStatus = { 8 }
            )
        )
    }

    @Test
    fun providerQueryFailureDoesNotPretendThatTheRowWasRemoved() {
        assertFalse(
            AppUpdater.removeDownloadAndConfirmGone(
                remove = { 0 },
                queryStatus = { throw IllegalStateException("Download provider unavailable") }
            )
        )
    }

    @Test
    fun removalExceptionStillAllowsAConfirmingFollowUpQuery() {
        assertTrue(
            AppUpdater.removeDownloadAndConfirmGone(
                remove = { throw IllegalStateException("Transient provider failure") },
                queryStatus = { null }
            )
        )
    }
}
