package com.manekdm13.jarvis

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisOwnerApprovalCanonicalizerTest {
    @Test
    fun canonicalJsonSortsObjectKeysAndPreservesArrayOrder() {
        val value = JSONObject()
            .put("z", JSONArray().put(2).put(1))
            .put("a", JSONObject().put("y", true).put("x", "JARVIS"))
        assertEquals(
            """{"a":{"x":"JARVIS","y":true},"z":[2,1]}""",
            JarvisOwnerApprovalCanonicalizer.canonical(value)
        )
    }

    @Test
    fun approvalSignatureBytesExcludeOnlyTheDetachedSignature() {
        val approval = JSONObject()
            .put("mission_id", "mission-1")
            .put("signature", "not-part-of-signed-bytes")
            .put("task_id", "task-1")
        assertEquals(
            """{"mission_id":"mission-1","task_id":"task-1"}""",
            String(JarvisOwnerApprovalCanonicalizer.approvalBytes(approval), Charsets.UTF_8)
        )
    }

    @Test
    fun canonicalJsonUsesPythonCompatibleControlAndUnicodeEscaping() {
        val value = JSONObject().put("text", "café\nline\t1")
        assertEquals(
            """{"text":"café\nline\t1"}""",
            JarvisOwnerApprovalCanonicalizer.canonical(value)
        )
    }

    @Test
    fun canonicalJsonRejectsFractionalAndUnsafeNumbers() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalCanonicalizer.canonical(JSONObject().put("fraction", 1.5))
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalCanonicalizer.canonical(JSONObject().put("unsafe", 9_007_199_254_740_992L))
        }
    }
}
