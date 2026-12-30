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
    fun browserTargetsAllowPublicHttpAndHttpsAndStripFragments() {
        assertEquals(
            "https://example.com/research?q=food%20science",
            JarvisNetworkUrlPolicy.requireHttpTargetUrl("https://example.com/research?q=food%20science#top")
        )
        assertEquals(
            "http://8.8.8.8/report",
            JarvisNetworkUrlPolicy.requireHttpTargetUrl("http://8.8.8.8/report")
        )
    }

    @Test
    fun browserTargetsRejectCredentialsMalformedSchemesAndPorts() {
        val invalid = listOf(
            "file:///etc/passwd",
            "javascript:alert(1)",
            "https://user@example.com/path",
            "https://example.com:8443/path",
            "https:///missing-host",
            "https://example.com\\\\evil"
        )
        invalid.forEach { value ->
            assertFalse("Unexpected browser target accepted: $value", runCatching {
                JarvisNetworkUrlPolicy.requireHttpTargetUrl(value)
            }.isSuccess)
        }
    }

    @Test
    fun browserTargetsRejectLocalPrivateSpecialAndAlternateNumericHosts() {
        val invalid = listOf(
            "http://localhost/",
            "http://service.local/",
            "http://127.0.0.1/",
            "http://10.1.2.3/",
            "http://172.20.0.2/",
            "http://192.168.1.5/",
            "http://169.254.10.20/",
            "http://100.64.0.1/",
            "http://2130706433/",
            "http://0x7f000001/",
            "http://[::1]/",
            "http://[fc00::1]/"
        )
        invalid.forEach { value ->
            assertFalse("Unexpected local browser target accepted: $value", runCatching {
                JarvisNetworkUrlPolicy.requireHttpTargetUrl(value)
            }.isSuccess)
        }
    }

    @Test
    fun browserTargetsPreservePathAndQueryWithoutForwardingFragment() {
        val value = JarvisNetworkUrlPolicy.requireHttpTargetUrl(
            "https://research.example.org/a/../b?key=value#private-fragment"
        )
        assertTrue(value.startsWith("https://research.example.org/b?key=value"))
        assertFalse(value.contains("private-fragment"))
    }
}
