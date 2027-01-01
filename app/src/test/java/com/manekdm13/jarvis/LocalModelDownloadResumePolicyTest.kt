package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LocalModelDownloadResumePolicyTest {
    private val total = 343_490_560L

    @Test fun resumesOnlyStrictlyIncompletePositivePrefixes() {
        assertEquals(0L, LocalModelDownloadResumePolicy.resumeOffset(-1L, total))
        assertEquals(0L, LocalModelDownloadResumePolicy.resumeOffset(0L, total))
        assertEquals(128L, LocalModelDownloadResumePolicy.resumeOffset(128L, total))
        assertEquals(0L, LocalModelDownloadResumePolicy.resumeOffset(total, total))
        assertEquals(0L, LocalModelDownloadResumePolicy.resumeOffset(total + 1L, total))
    }

    @Test fun acceptsOnlyExactRangeFromPartialOffsetThroughPinnedEnd() {
        assertTrue(
            LocalModelDownloadResumePolicy.isExpectedContentRange(
                "bytes 128-343490559/343490560", 128L, total
            )
        )
        assertFalse(
            LocalModelDownloadResumePolicy.isExpectedContentRange(
                "bytes 127-343490559/343490560", 128L, total
            )
        )
        assertFalse(
            LocalModelDownloadResumePolicy.isExpectedContentRange(
                "bytes 128-343490558/343490560", 128L, total
            )
        )
        assertFalse(
            LocalModelDownloadResumePolicy.isExpectedContentRange(
                "bytes 128-343490559/343490561", 128L, total
            )
        )
        assertFalse(LocalModelDownloadResumePolicy.isExpectedContentRange(null, 128L, total))
        assertFalse(
            LocalModelDownloadResumePolicy.isExpectedContentRange(
                "bytes 0-343490559/343490560", 0L, total
            )
        )
    }

    @Test fun expectedBodyLengthIsRemainingPinnedByteCount() {
        assertEquals(total, LocalModelDownloadResumePolicy.expectedResponseBytes(0L, total))
        assertEquals(total - 128L, LocalModelDownloadResumePolicy.expectedResponseBytes(128L, total))
    }
}
