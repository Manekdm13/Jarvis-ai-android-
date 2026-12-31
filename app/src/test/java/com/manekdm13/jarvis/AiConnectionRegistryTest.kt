package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.HttpURLConnection
import java.net.URL

class AiConnectionRegistryTest {
    @Test fun offlinePolicyIsCheckedBeforeConnectionCreation() {
        val registry = AiConnectionRegistry()
        var opened = false
        val error = runCatching {
            registry.open(
                connectionFactory = {
                    opened = true
                    FakeConnection(URL("https://example.com"))
                },
                ensureAllowed = { error("Offline-only policy rejected the request.") }
            )
        }.exceptionOrNull()

        assertTrue(error is IllegalStateException)
        assertFalse(opened)
    }

    @Test fun switchingOfflineDisconnectsEveryInFlightGatewayConnection() {
        val registry = AiConnectionRegistry()
        val first = FakeConnection(URL("https://example.com/one"))
        val second = FakeConnection(URL("https://example.com/two"))
        registry.open({ first }) {}
        registry.open({ second }) {}

        registry.abortAll()

        assertTrue(first.disconnected)
        assertTrue(second.disconnected)
        assertTrue(registry.activeCount() == 0)
    }

    @Test fun completedConnectionsAreRemovedAndDisconnected() {
        val registry = AiConnectionRegistry()
        val connection = FakeConnection(URL("https://example.com"))
        registry.open({ connection }) {}

        registry.release(connection)

        assertTrue(connection.disconnected)
        assertTrue(registry.activeCount() == 0)
    }

    @Test fun connectionIsNotRegisteredWhenConfigurationFails() {
        val registry = AiConnectionRegistry()
        val connection = FakeConnection(URL("https://example.com"))
        val error = runCatching {
            registry.open(
                connectionFactory = { connection },
                ensureAllowed = {},
                configure = { throw IllegalStateException("configuration failed") }
            )
        }.exceptionOrNull()

        assertTrue(error is IllegalStateException)
        assertTrue(connection.disconnected)
        assertTrue(registry.activeCount() == 0)
    }

    @Test fun policyIsRecheckedAfterConfigurationBeforeRegistration() {
        val registry = AiConnectionRegistry()
        val connection = FakeConnection(URL("https://example.com"))
        var checks = 0
        val error = runCatching {
            registry.open(
                connectionFactory = { connection },
                ensureAllowed = {
                    checks += 1
                    if (checks == 2) error("Offline-only mode activated.")
                },
                configure = { it.connectTimeout = 1_000 }
            )
        }.exceptionOrNull()

        assertTrue(error is IllegalStateException)
        assertTrue(connection.disconnected)
        assertTrue(registry.activeCount() == 0)
    }

    private class FakeConnection(url: URL) : HttpURLConnection(url) {
        var disconnected = false
        override fun connect() = Unit
        override fun disconnect() { disconnected = true }
        override fun usingProxy(): Boolean = false
    }
}
