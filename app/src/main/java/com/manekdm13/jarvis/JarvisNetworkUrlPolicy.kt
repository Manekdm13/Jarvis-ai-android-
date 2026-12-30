package com.manekdm13.jarvis

import java.net.Inet6Address
import java.net.InetAddress
import java.net.URI
import java.util.Locale

/**
 * Strict parsing for user-configured gateway origins and browser target URLs.
 *
 * The gateway must be an HTTPS origin: callers append only fixed API paths.
 * Browser targets may use HTTP or HTTPS, but may not contain credentials,
 * invalid ports, control characters, or fragments. Server-side browser workers
 * must still enforce DNS/IP egress policy to prevent rebinding and SSRF.
 */
internal object JarvisNetworkUrlPolicy {
    fun requireHttpsBaseUrl(value: String): String {
        val raw = value.trim()
        require(raw.isNotEmpty() && hasNoUnsafeCharacters(raw)) {
            "Enter a valid HTTPS gateway origin."
        }
        val uri = parse(raw)
        val validScheme = uri.scheme.equals("https", ignoreCase = true)
        require(
            validScheme &&
                !uri.isOpaque &&
                !uri.host.isNullOrBlank() &&
                uri.rawUserInfo == null &&
                (uri.port == -1 || uri.port == 443) &&
                uri.rawQuery == null &&
                uri.rawFragment == null &&
                (uri.rawPath.isNullOrEmpty() || uri.rawPath == "/")
        ) {
            "The AI gateway must be an HTTPS origin without credentials, query, fragment, custom port, or path."
        }
        // Rebuild from parsed components to normalize casing and remove an explicit
        // default port; never concatenate a caller-controlled authority into a URL.
        return URI("https", null, uri.host.lowercase(Locale.ROOT), -1, null, null, null).toASCIIString()
    }

    fun requireHttpTargetUrl(value: String): String {
        val raw = value.trim()
        require(raw.isNotEmpty() && hasNoUnsafeCharacters(raw)) {
            "Enter a valid website address."
        }
        val uri = parse(raw)
        val scheme = uri.scheme?.lowercase(Locale.ROOT)
        val expectedPort = when (scheme) {
            "http" -> 80
            "https" -> 443
            else -> -2
        }
        require(
            !uri.isOpaque &&
                (scheme == "http" || scheme == "https") &&
                !uri.host.isNullOrBlank() &&
                uri.rawUserInfo == null &&
                (uri.port == -1 || uri.port == expectedPort)
        ) {
            "Website links must use HTTP or HTTPS, a valid host and the default port, without embedded credentials."
        }
        require(isNotLocalTargetHost(uri.host)) {
            "JARVIS browser research cannot target localhost or a private/link-local IP address."
        }
        // Fragments are client-side only; omit them so they are never forwarded
        // as part of a server-side fetch request.
        return uri.normalize().toASCIIString().substringBefore('#')
    }

    private fun parse(raw: String): URI = try {
        URI(raw)
    } catch (error: Exception) {
        throw IllegalArgumentException("The supplied URL is malformed.", error)
    }

    private fun hasNoUnsafeCharacters(value: String): Boolean =
        value.none { it.isWhitespace() || it.code < 0x20 || it == '\\' }

    private fun isNotLocalTargetHost(hostValue: String): Boolean {
        val host = hostValue.trimEnd('.').lowercase(Locale.ROOT)
        if (host == "localhost" || host.endsWith(".localhost") ||
            host.endsWith(".local") || host.endsWith(".internal")
        ) return false

        // URI.host returns DNS names or IP literals. Avoid DNS lookups here:
        // destination-address filtering must also be enforced by the remote worker.
        if (host.matches(Regex("(?i)0x[0-9a-f]+")) || host.matches(Regex("[0-9]+"))) return false
        val looksLikeIpv4 = host.matches(Regex("[0-9.]+"))
        if (looksLikeIpv4) {
            val octets = host.split('.').mapNotNull { it.toIntOrNull() }
            if (octets.size != 4 || host.split('.').size != 4 || octets.any { it !in 0..255 }) return false
            val (a, b) = octets
            return !(
                a == 0 || a == 10 || a == 127 ||
                    (a == 100 && b in 64..127) ||
                    (a == 169 && b == 254) ||
                    (a == 172 && b in 16..31) ||
                    (a == 192 && (b == 0 || b == 168 || (b == 88 && octets[2] == 99))) ||
                    (a == 198 && (b == 18 || b == 19 || b == 51)) ||
                    (a == 203 && b == 0) ||
                    a >= 224
                )
        }
        if (host.contains(':')) {
            val address = runCatching { InetAddress.getByName(host) }.getOrNull() ?: return false
            if (address !is Inet6Address) return false
            return !(
                address.isAnyLocalAddress ||
                    address.isLoopbackAddress ||
                    address.isLinkLocalAddress ||
                    address.isSiteLocalAddress ||
                    address.isMulticastAddress ||
                    (address.address.first().toInt() and 0xfe) == 0xfc
                )
        }
        return true
    }
}
