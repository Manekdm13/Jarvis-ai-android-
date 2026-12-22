package com.manekdm13.jarvis

import java.util.Base64

/**
 * ES256 signatures emitted by Android's SHA256withECDSA provider are ASN.1 DER,
 * not the 64-byte IEEE-P1363 form used by WebCrypto. The host enrollment
 * contract pins DER, so dispatch validation must accept only canonical DER.
 */
internal object JarvisOwnerApprovalSignatureEncoding {
    private val encoder = Base64.getUrlEncoder().withoutPadding()
    private val decoder = Base64.getUrlDecoder()

    fun encodeDerEcdsa(signature: ByteArray): String {
        require(isCanonicalDerEcdsa(signature)) {
            "Android produced a malformed P-256 ECDSA signature."
        }
        return encoder.encodeToString(signature)
    }

    fun isCanonicalBase64UrlDerEcdsa(value: String): Boolean {
        if (value.isBlank() || !value.matches(Regex("[A-Za-z0-9_-]+"))) return false
        val decoded = try {
            decoder.decode(value)
        } catch (_: IllegalArgumentException) {
            return false
        }
        return encoder.encodeToString(decoded) == value && isCanonicalDerEcdsa(decoded)
    }

    private fun isCanonicalDerEcdsa(signature: ByteArray): Boolean {
        // A P-256 ECDSA signature is a short-form DER SEQUENCE of exactly two
        // positive INTEGERs. Each integer is at most 33 bytes including its
        // optional sign-protection zero byte; the full sequence is <= 72 bytes.
        if (signature.size !in 8..72 || signature[0] != 0x30.toByte()) return false
        if ((signature[1].toInt() and 0xff) != signature.size - 2) return false

        var offset = 2
        repeat(2) {
            if (offset + 2 > signature.size || signature[offset] != 0x02.toByte()) return false
            val length = signature[offset + 1].toInt() and 0xff
            offset += 2
            if (length !in 1..33 || offset + length > signature.size) return false

            val first = signature[offset].toInt() and 0xff
            if ((first and 0x80) != 0) return false // ASN.1 INTEGER must be positive.
            if (length > 1) {
                val second = signature[offset + 1].toInt() and 0xff
                if (first == 0 && (second and 0x80) == 0) return false // Unnecessary leading zero.
            }
            if (length == 33 && (first != 0 || (signature[offset + 1].toInt() and 0x80) == 0)) {
                return false
            }
            if ((0 until length).all { signature[offset + it] == 0.toByte() }) return false
            offset += length
        }
        return offset == signature.size
    }
}
