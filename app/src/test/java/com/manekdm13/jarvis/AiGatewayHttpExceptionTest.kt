package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AiGatewayHttpExceptionTest {
    @Test fun clientErrorsAreNotRetried() {
        listOf(400, 401, 403, 404, 422).forEach { status ->
            assertFalse("HTTP $status must not be retried", AiGatewayHttpException(status, "failure").isRetryable)
        }
    }

    @Test fun transientHttpStatusesAreRetried() {
        listOf(408, 425, 429, 500, 502, 503, 504).forEach { status ->
            assertTrue("HTTP $status should be retried", AiGatewayHttpException(status, "failure").isRetryable)
        }
    }
}
