package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdaterDownloadCleanupTest {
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
