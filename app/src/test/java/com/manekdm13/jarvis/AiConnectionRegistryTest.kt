package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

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

    @Test fun everyTrackedConnectionRejectsAutomaticRedirectsBeforeConfiguration() {
        val registry = AiConnectionRegistry()
        val connection = FakeConnection(URL("https://example.com"))
        registry.open(
            connectionFactory = { connection },
            ensureAllowed = {},
            configure = { it.instanceFollowRedirects = true }
        )
        assertFalse("Tracked requests must never follow redirects automatically.", connection.instanceFollowRedirects)
        registry.release(connection)
    }

    @Test fun switchingOfflineDisconnectsEveryInFlightGatewayConnection() {
        val registry = AiConnectionRegistry()
        val first = FakeConnection(URL("https://example.com/one"))
        val second = FakeConnection(URL("https://example.com/two"))
        registry.open(connectionFactory = { first }, ensureAllowed = {})
        registry.open(connectionFactory = { second }, ensureAllowed = {})

        registry.abortAll()

        assertTrue(first.disconnected)
        assertTrue(second.disconnected)
        assertTrue(registry.activeCount() == 0)
    }

    @Test fun completedConnectionsAreRemovedAndDisconnected() {
        val registry = AiConnectionRegistry()
        val connection = FakeConnection(URL("https://example.com"))
        registry.open(connectionFactory = { connection }, ensureAllowed = {})

        registry.release(connection)

        assertTrue(connection.disconnected)
        assertTrue(registry.activeCount() == 0)
    }

    @Test fun offlineAbortCannotMissAConnectionBeingConfiguredConcurrently() {
        val registry = AiConnectionRegistry()
        val connection = FakeConnection(URL("https://example.com/racing"))
        val configured = CountDownLatch(1)
        val allowRegistration = CountDownLatch(1)
        val executor = Executors.newFixedThreadPool(2)
        try {
            val opening = executor.submit<HttpURLConnection> {
                registry.open(
                    connectionFactory = { connection },
                    ensureAllowed = {},
                    configure = {
                        configured.countDown()
                        check(allowRegistration.await(5, TimeUnit.SECONDS))
                    }
                )
            }
            assertTrue("Connection configuration did not start", configured.await(5, TimeUnit.SECONDS))
            val aborting = executor.submit { registry.abortAll() }
            allowRegistration.countDown()

            assertTrue(opening.get(5, TimeUnit.SECONDS) === connection)
            aborting.get(5, TimeUnit.SECONDS)

            assertTrue("Offline transition must disconnect the concurrently opened connection", connection.disconnected)
            assertTrue("No active connection may remain after abort", registry.activeCount() == 0)
        } finally {
            allowRegistration.countDown()
            executor.shutdownNow()
        }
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
