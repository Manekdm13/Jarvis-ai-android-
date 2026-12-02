package com.manekdm13.jarvis

import java.io.IOException
import java.net.SocketTimeoutException
import javax.net.ssl.SSLHandshakeException
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisTaskFailurePolicyTest {
    @Test fun retriesTransientNetworkFailures() {
        assertTrue(JarvisTaskFailurePolicy.isRetryable(IOException("connection reset")))
        assertTrue(JarvisTaskFailurePolicy.isRetryable(SocketTimeoutException("read timed out")))
    }

    @Test fun doesNotRetryTlsTrustFailures() {
        assertFalse(JarvisTaskFailurePolicy.isRetryable(SSLHandshakeException("certificate rejected")))
    }

    @Test fun doesNotRetryProgrammingOrValidationFailures() {
        assertFalse(JarvisTaskFailurePolicy.isRetryable(IllegalArgumentException("invalid request")))
        assertFalse(JarvisTaskFailurePolicy.isRetryable(IllegalStateException("invalid state")))
    }

    @Test fun delegatesGatewayStatusToHttpPolicy() {
        assertTrue(JarvisTaskFailurePolicy.isRetryable(AiGatewayHttpException(503, "unavailable")))
        assertFalse(JarvisTaskFailurePolicy.isRetryable(AiGatewayHttpException(401, "unauthorized")))
    }

    @Test fun diagnosticsIncludeSpecificRecoveryGuidance() {
        val auth = JarvisTaskFailurePolicy.diagnostic(AiGatewayHttpException(401, "unauthorized"))
        assertTrue(auth.contains("Check gateway access"))
        val rateLimit = JarvisTaskFailurePolicy.diagnostic(AiGatewayHttpException(429, "rate limited"))
        assertTrue(rateLimit.contains("rate limit"))
        val tls = JarvisTaskFailurePolicy.diagnostic(SSLHandshakeException("certificate rejected"))
        assertTrue(tls.contains("TLS certificate"))
    }

    @Test fun diagnosticsAreBounded() {
        val diagnostic = JarvisTaskFailurePolicy.diagnostic(IOException("x".repeat(2000)))
        assertTrue(diagnostic.length <= 1000)
        assertTrue(diagnostic.startsWith("Network communication failed:"))
    }
}
