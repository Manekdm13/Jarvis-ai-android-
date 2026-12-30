package com.manekdm13.jarvis

import java.net.URI
import java.util.Locale

/**
 * Strict parsing for user-configured gateway origins and browser target URLs.
 *
 * The gateway must be an HTTPS origin: callers append only fixed API paths.
 * Browser targets must use HTTPS and may not contain credentials,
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

    fun requireHttpsTargetUrl(value: String): String {
        val raw = value.trim()
        require(raw.isNotEmpty() && hasNoUnsafeCharacters(raw)) {
            "Enter a valid website address."
        }
        val uri = parse(raw)
        val scheme = uri.scheme?.lowercase(Locale.ROOT)
        require(
            !uri.isOpaque &&
                scheme == "https" &&
                !uri.host.isNullOrBlank() &&
                uri.rawUserInfo == null &&
                (uri.port == -1 || uri.port == 443)
        ) {
            "Browser research links must use HTTPS, a valid host and the default port, without embedded credentials."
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

    private fun isPotentialIpv4Number(value: String): Boolean {
        val label = value.lowercase(Locale.ROOT)
        // WHATWG URL parsers accept decimal, octal, and hexadecimal IPv4
        // components, including mixed forms such as 0x7f.0.0.1. A numeric
        // final label can make an otherwise hostname-looking value an IPv4 host.
        return label.all { it in '0'..'9' } ||
            (label.startsWith("0x") && label.drop(2).all {
                it in '0'..'9' || it in 'a'..'f'
            })
    }

    private fun hasNoUnsafeCharacters(value: String): Boolean =
        value.none { it.isWhitespace() || it.code < 0x20 || it == '\\' }

    private fun isNotLocalTargetHost(hostValue: String): Boolean {
        val host = hostValue.trimEnd('.').lowercase(Locale.ROOT)
        val blockedSuffixes = listOf(
            ".localhost", ".local", ".internal", ".test", ".invalid", ".example",
            ".onion", ".home.arpa", ".lan", ".corp", ".nip.io", ".sslip.io",
            ".xip.io", ".localtest.me", ".lvh.me", ".vcap.me", ".traefik.me"
        )
        if (!host.contains('.') || host.length > 253 ||
            host == "localhost" || host == "metadata" ||
            host == "metadata.google.internal" ||
            blockedSuffixes.any { suffix -> host == suffix.removePrefix(".") || host.endsWith(suffix) }
        ) return false

        // The gateway browser policy accepts only DNS hostnames, never IP literals
        // or alternate numeric encodings. DNS rebinding must additionally be blocked
        // by the Browser binding's platform-level public-egress isolation.
        if (host.contains(':') || host.matches(Regex("[0-9.]+")) ||
            host.matches(Regex("(?i)0x[0-9a-f]+")) ||
            isPotentialIpv4Number(host.substringAfterLast('.'))
        ) return false

        val labels = host.split('.')
        return labels.all { label ->
            label.isNotEmpty() && label.length <= 63 &&
                Regex("^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$", RegexOption.IGNORE_CASE).matches(label)
        }
    }
}
