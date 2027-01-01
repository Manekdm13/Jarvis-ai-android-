package com.manekdm13.jarvis

/**
 * Pure validation for resumable model downloads. A partial file is never treated
 * as an installed model; it is only a byte prefix that must be rehashed and
 * completed before the existing atomic-promotion boundary.
 */
internal object LocalModelDownloadResumePolicy {
    fun resumeOffset(partialBytes: Long, expectedBytes: Long): Long =
        if (partialBytes in 1 until expectedBytes) partialBytes else 0L

    fun writeOffset(statusCode: Int, requestedOffset: Long, expectedBytes: Long): Long? {
        if (requestedOffset !in 0 until expectedBytes) return null
        return when {
            requestedOffset == 0L && statusCode == java.net.HttpURLConnection.HTTP_OK -> 0L
            requestedOffset > 0L && statusCode == java.net.HttpURLConnection.HTTP_PARTIAL -> requestedOffset
            requestedOffset > 0L && statusCode == java.net.HttpURLConnection.HTTP_OK -> 0L
            else -> null
        }
    }

    fun isExpectedContentRange(header: String?, offset: Long, expectedBytes: Long): Boolean {
        if (offset !in 1 until expectedBytes) return false
        val match = CONTENT_RANGE.matchEntire(header?.trim().orEmpty()) ?: return false
        val start = match.groupValues[1].toLongOrNull() ?: return false
        val end = match.groupValues[2].toLongOrNull() ?: return false
        val total = match.groupValues[3].toLongOrNull() ?: return false
        return start == offset && end == expectedBytes - 1 && total == expectedBytes
    }

    fun expectedResponseBytes(offset: Long, expectedBytes: Long): Long {
        require(offset in 0 until expectedBytes)
        return expectedBytes - offset
    }

    private val CONTENT_RANGE = Regex("^bytes ([0-9]+)-([0-9]+)/([0-9]+)$")
}
