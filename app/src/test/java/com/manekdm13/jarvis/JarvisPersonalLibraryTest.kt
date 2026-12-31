package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.StringReader

class JarvisPersonalLibraryTest {
    @Test fun readsSmallTextCompletely() {
        assertEquals("hello", StringReader("hello").use { readBoundedText(it, 10) })
    }

    @Test fun stopsAtConfiguredLimitAndMarksTruncation() {
        assertEquals(
            "abcdef\n[Content truncated at 6 characters.]",
            StringReader("abcdefghijk").use { readBoundedText(it, 6) }
        )
    }

    @Test fun exactLimitDoesNotClaimTruncation() {
        assertEquals("abcdef", StringReader("abcdef").use { readBoundedText(it, 6) })
    }

    @Test fun rejectsNonPositiveLimits() {
        assertThrows(IllegalArgumentException::class.java) {
            StringReader("hello").use { readBoundedText(it, 0) }
        }
    }
}
