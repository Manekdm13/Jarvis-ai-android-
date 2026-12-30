package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisNetworkUrlPolicyTest {
    @Test
    fun gatewayRequiresAnHttpsOriginAndNormalizesDefaultPortAndHostCase() {
        assertEquals(
            "https://gateway.example.com",
            JarvisNetworkUrlPolicy.requireHttpsBaseUrl(" HTTPS://Gateway.Example.COM:443/ ")
        )
    }

    @Test
    fun gatewayRejectsCredentialsPathsQueriesFragmentsAndNonDefaultPorts() {
        val invalid = listOf(
            "http://gateway.example.com",
            "https://user:password@gateway.example.com",
            "https://gateway.example.com/custom/path",
            "https://gateway.example.com?token=secret",
            "https://gateway.example.com/#fragment",
            "https://gateway.example.com:8443",
            "//gateway.example.com",
            "https://gateway.example.com\\\\evil"
        )
        invalid.forEach { value ->
            assertFalse("Unexpected gateway URL accepted: $value", runCatching {
                JarvisNetworkUrlPolicy.requireHttpsBaseUrl(value)
            }.isSuccess)
        }
    }

    @Test
    fun browserTargetsAcceptPublicHttpsAndStripFragments() {
        assertEquals(
            "https://example.com/research?q=food%20science",
            JarvisNetworkUrlPolicy.requireHttpsTargetUrl("https://example.com/research?q=food%20science#top")
        )
    }

    @Test
    fun browserTargetsRejectCredentialsMalformedSchemesAndPorts() {
        val invalid = listOf(
            "file:///etc/passwd",
            "javascript:alert(1)",
            "http://example.com/path",
            "https://user@example.com/path",
            "https://example.com:8443/path",
            "https:///missing-host",
            "https://example.com\\\\evil"
        )
        invalid.forEach { value ->
            assertFalse("Unexpected browser target accepted: $value", runCatching {
                JarvisNetworkUrlPolicy.requireHttpsTargetUrl(value)
            }.isSuccess)
        }
    }

    @Test
    fun browserTargetsRejectLocalPrivateSpecialAndAlternateNumericHosts() {
        val invalid = listOf(
            "https://localhost/",
            "https://service.local/",
            "https://127.0.0.1/",
            "https://10.1.2.3/",
            "https://172.20.0.2/",
            "https://192.168.1.5/",
            "https://169.254.10.20/",
            "https://100.64.0.1/",
            "https://2130706433/",
            "https://0x7f000001/",
            "https://0x7f.0.0.1/",
            "https://0x7f.0x0.0x0.1/",
            "https://127.0x0.0.1/",
            "https://service.0x7f/",
            "https://[::1]/",
            "https://[fc00::1]/"
        )
        invalid.forEach { value ->
            assertFalse("Unexpected local browser target accepted: $value", runCatching {
                JarvisNetworkUrlPolicy.requireHttpsTargetUrl(value)
            }.isSuccess)
        }
    }

    @Test
    fun browserTargetsPreserveNormalizedPathAndQueryWithoutForwardingFragment() {
        val value = JarvisNetworkUrlPolicy.requireHttpsTargetUrl(
            "https://research.example.org/a/../b?key=value#private-fragment"
        )
        assertTrue(value.startsWith("https://research.example.org/b?key=value"))
        assertFalse(value.contains("private-fragment"))
    }
}
