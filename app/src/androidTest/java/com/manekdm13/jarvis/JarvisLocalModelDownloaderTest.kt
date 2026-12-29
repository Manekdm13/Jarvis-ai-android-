package com.manekdm13.jarvis

import android.content.Context
import android.content.ContextWrapper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.supervisorScope
import java.io.ByteArrayInputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.InetAddress
import java.net.ServerSocket
import java.net.URL
import java.net.Socket
import java.security.MessageDigest
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisLocalModelDownloaderTest {
    private class IsolatedContext(base: Context, private val root: File) : ContextWrapper(base) {
        override fun getApplicationContext(): Context = this
        override fun getFilesDir(): File = root
    }

    private class FakeConnection(
        url: URL,
        private val status: Int,
        private val body: ByteArray,
        private val declaredLength: Long = body.size.toLong(),
        private val headers: Map<String, String> = emptyMap()
    ) : HttpURLConnection(url) {
        var wasConnected = false
            private set
        var wasDisconnected = false
            private set

        override fun connect() {
            wasConnected = true
            connected = true
        }

        override fun disconnect() {
            wasDisconnected = true
            connected = false
        }

        override fun usingProxy(): Boolean = false

        override fun getResponseCode(): Int {
            check(wasConnected)
            return status
        }

        override fun getContentLengthLong(): Long = declaredLength

        override fun getHeaderField(name: String): String? =
            headers.entries.firstOrNull { it.key.equals(name, ignoreCase = true) }?.value

        override fun getInputStream(): InputStream {
            check(wasConnected)
            return ByteArrayInputStream(body)
        }
    }

    private class BlockingConnectConnection(url: URL) : HttpURLConnection(url) {
        val connectStarted = CountDownLatch(1)
        private val disconnected = CountDownLatch(1)
        @Volatile var wasDisconnected = false
            private set
        @Volatile var connectWaitTimedOut = false
            private set

        override fun connect() {
            connected = true
            connectStarted.countDown()
            connectWaitTimedOut = !disconnected.await(3, TimeUnit.SECONDS)
            check(!connectWaitTimedOut) { "Disconnect did not promptly unblock connect()." }
        }

        override fun disconnect() {
            wasDisconnected = true
            connected = false
            disconnected.countDown()
        }

        override fun usingProxy(): Boolean = false
        override fun getResponseCode(): Int = HttpURLConnection.HTTP_OK
        override fun getContentLengthLong(): Long = -1L
        override fun getInputStream(): InputStream = ByteArrayInputStream(byteArrayOf())
    }

    private class BlockingReadConnection(url: URL) : HttpURLConnection(url) {
        val readStarted = CountDownLatch(1)
        private val disconnected = CountDownLatch(1)
        @Volatile var wasDisconnected = false
            private set
        @Volatile var readWaitTimedOut = false
            private set

        override fun connect() { connected = true }
        override fun disconnect() {
            wasDisconnected = true
            connected = false
            disconnected.countDown()
        }
        override fun usingProxy(): Boolean = false
        override fun getResponseCode(): Int = HttpURLConnection.HTTP_OK
        override fun getContentLengthLong(): Long = -1L
        override fun getInputStream(): InputStream = object : InputStream() {
            override fun read(): Int {
                readStarted.countDown()
                readWaitTimedOut = !disconnected.await(3, TimeUnit.SECONDS)
                if (readWaitTimedOut) {
                    throw IOException("Disconnect did not promptly unblock the response read.")
                }
                throw IOException("Response stream disconnected.")
            }

            override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                readStarted.countDown()
                readWaitTimedOut = !disconnected.await(3, TimeUnit.SECONDS)
                if (readWaitTimedOut) {
                    throw IOException("Disconnect did not promptly unblock the response read.")
                }
                throw IOException("Response stream disconnected.")
            }
        }
    }

    private class LoopbackBodyServer(
        private val body: ByteArray,
        private val waitForClientClose: Boolean
    ) : AutoCloseable {
        private val server = ServerSocket(0, 1, InetAddress.getByName("127.0.0.1"))
        val port: Int = server.localPort
        val accepted = CountDownLatch(1)
        private val worker = Thread({
            try {
                server.accept().use { client ->
                    client.getOutputStream().apply { write(body); flush() }
                    accepted.countDown()
                    if (waitForClientClose) client.getInputStream().read() else client.shutdownOutput()
                }
            } catch (_: IOException) {
                // Expected when the downloader disconnects a blocked read.
            }
        }, "jarvis-loopback-model-server").apply { isDaemon = true; start() }

        override fun close() {
            runCatching { server.close() }
            worker.join(2_000)
        }
    }

    private class LoopbackSocketConnection(
        url: URL,
        private val port: Int,
        private val status: Int,
        private val declaredLength: Long,
        private val headers: Map<String, String> = emptyMap(),
        private val secondReadStarted: CountDownLatch? = null
    ) : HttpURLConnection(url) {
        @Volatile var wasDisconnected = false
            private set
        private var socket: Socket? = null
        private var readCount = 0

        override fun connect() {
            socket = Socket(InetAddress.getByName("127.0.0.1"), port)
            connected = true
        }

        override fun disconnect() {
            wasDisconnected = true
            connected = false
            runCatching { socket?.close() }
        }

        override fun usingProxy(): Boolean = false
        override fun getResponseCode(): Int = status
        override fun getContentLengthLong(): Long = declaredLength
        override fun getHeaderField(name: String): String? =
            headers.entries.firstOrNull { it.key.equals(name, ignoreCase = true) }?.value

        override fun getInputStream(): InputStream {
            val source = checkNotNull(socket).getInputStream()
            return object : InputStream() {
                private fun beforeRead() {
                    val count = synchronized(this@LoopbackSocketConnection) {
                        readCount += 1
                        readCount
                    }
                    if (count == 2) secondReadStarted?.countDown()
                }
                override fun read(): Int { beforeRead(); return source.read() }
                override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                    beforeRead()
                    return source.read(buffer, offset, length)
                }
            }
        }
    }

    @Test
    fun cancellingRealSocketReadPreservesPartialAndResumeCompletesTheArtifact() = runBlocking {
        withFixture { context ->
            val bytes = "loopback-real-socket-resume-payload".toByteArray()
            val prefixLength = 7
            val blockedRead = CountDownLatch(1)
            val firstServer = LoopbackBodyServer(bytes.copyOfRange(0, prefixLength), waitForClientClose = true)
            val firstConnection = LoopbackSocketConnection(
                URL(TEST_URL), firstServer.port, HttpURLConnection.HTTP_OK, bytes.size.toLong(),
                secondReadStarted = blockedRead
            )
            try {
                supervisorScope {
                    val attempt = async(Dispatchers.IO) {
                        JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { firstConnection })
                    }
                    assertTrue("Loopback server did not accept the model socket.", firstServer.accepted.await(5, TimeUnit.SECONDS))
                    assertTrue("Downloader never blocked on its second real socket read.", blockedRead.await(5, TimeUnit.SECONDS))
                    attempt.cancel()
                    attempt.join()
                    assertTrue("The cancelled download job did not stop.", attempt.isCancelled)
                }
            } finally {
                firstServer.close()
            }

            assertTrue("Cancellation did not close the underlying TCP socket.", firstConnection.wasDisconnected)
            assertEquals("The received prefix must remain available for safe resume.", prefixLength.toLong(), partialFile(context).length())

            val suffix = bytes.copyOfRange(prefixLength, bytes.size)
            val resumeServer = LoopbackBodyServer(suffix, waitForClientClose = false)
            val resumeConnection = LoopbackSocketConnection(
                URL(TEST_URL), resumeServer.port, HttpURLConnection.HTTP_PARTIAL, suffix.size.toLong(),
                headers = mapOf("Content-Range" to "bytes $prefixLength-${bytes.size - 1}/${bytes.size}")
            )
            try {
                val installed = JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { resumeConnection })
                assertEquals("bytes=$prefixLength-", resumeConnection.getRequestProperty("Range"))
                assertArrayEquals(bytes, installed.readBytes())
                assertFalse(partialFile(context).exists())
            } finally {
                resumeServer.close()
            }
        }
    }

    @Test
    fun cancellationDisconnectsSocketWhileConnectIsBlocked() = runBlocking {
        withFixture { context ->
            supervisorScope {
                val connection = BlockingConnectConnection(URL(TEST_URL))
                val attempt = async(Dispatchers.IO) {
                    JarvisLocalModelManager.downloadArtifact(context, spec("pending".toByteArray()), { connection })
                }
                assertTrue("Download never entered connect().", connection.connectStarted.await(5, TimeUnit.SECONDS))
                attempt.cancel()
                attempt.join()
                assertTrue("Cancellation did not disconnect the in-flight socket.", connection.wasDisconnected)
                assertFalse("The socket only disconnected after its timeout.", connection.connectWaitTimedOut)
                assertFalse(JarvisLocalModelManager.modelFile(context).exists())
            }
        }
    }

    @Test
    fun cancellationDisconnectsSocketWhileResponseReadIsBlocked() = runBlocking {
        withFixture { context ->
            supervisorScope {
                val bytes = "pending-response-body".toByteArray()
                val connection = BlockingReadConnection(URL(TEST_URL))
                val attempt = async(Dispatchers.IO) {
                    JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { connection })
                }
                assertTrue("Download never entered the response read.", connection.readStarted.await(5, TimeUnit.SECONDS))
                attempt.cancel()
                attempt.join()
                assertTrue("Cancellation did not disconnect the response stream.", connection.wasDisconnected)
                assertFalse("The response only disconnected after its timeout.", connection.readWaitTimedOut)
                assertFalse(JarvisLocalModelManager.modelFile(context).exists())
                assertTrue("An unverified partial should remain resumable.", partialFile(context).exists())
            }
        }
    }

    @Test
    fun installedModelHashReadFailureIsRecoverableButCancellationIsPropagated() = runBlocking {
        withFixture { context ->
            val file = File(context.filesDir, "unreadable-installed-model")
            file.writeBytes("placeholder".toByteArray())

            val unreadableMatches = JarvisLocalModelManager.sha256Matches(
                file,
                "0".repeat(64)
            ) {
                throw IOException("simulated storage read failure")
            }
            assertFalse(
                "A storage read failure must make an installed artifact unverified, not abort repair.",
                unreadableMatches
            )

            val cancellation = CancellationException("verification cancelled")
            var propagated = false
            try {
                JarvisLocalModelManager.sha256Matches(file, "0".repeat(64)) {
                    throw cancellation
                }
            } catch (actual: CancellationException) {
                propagated = actual === cancellation
            }
            assertTrue(
                "Coroutine cancellation must not be converted into a recoverable hash mismatch.",
                propagated
            )
        }
    }

    @Test
    fun cancellingInstalledArtifactHashWhileReadingPropagatesAfterTheBlockedReadReturns() = runBlocking {
        withFixture { context ->
            val file = File(context.filesDir, "hash-cancellation-fixture")
            file.writeBytes(ByteArray(128 * 1024))
            val readStarted = CountDownLatch(1)
            val allowReadToReturn = CountDownLatch(1)
            val blockingInput = object : InputStream() {
                override fun read(): Int {
                    readStarted.countDown()
                    allowReadToReturn.await(5, TimeUnit.SECONDS)
                    return -1
                }

                override fun read(buffer: ByteArray, offset: Int, length: Int): Int {
                    readStarted.countDown()
                    allowReadToReturn.await(5, TimeUnit.SECONDS)
                    return -1
                }
            }

            val verification = async(Dispatchers.IO) {
                JarvisLocalModelManager.sha256Matches(file, "0".repeat(64)) { blockingInput }
            }
            assertTrue("Hash verification did not enter the blocking read.", readStarted.await(5, TimeUnit.SECONDS))
            verification.cancel()
            allowReadToReturn.countDown()

            var cancellationPropagated = false
            try {
                verification.await()
            } catch (_: CancellationException) {
                cancellationPropagated = true
            }
            assertTrue(
                "Cancelling a large installed-model hash must stop before verification can report a normal mismatch.",
                cancellationPropagated
            )
        }
    }

    @Test
    fun freshDownloadVerifiesAndInstallsTheExactArtifact() = runBlocking {
        withFixture { context ->
            val bytes = "jarvis-small-test-artifact".toByteArray()
            val connection = FakeConnection(URL(TEST_URL), HttpURLConnection.HTTP_OK, bytes)
            val installed = JarvisLocalModelManager.downloadArtifact(
                context, spec(bytes), { connection }
            )
            assertTrue(connection.wasConnected)
            assertArrayEquals(bytes, installed.readBytes())
            assertFalse(File(installed.parentFile, installed.name + ".part").exists())
        }
    }

    @Test
    fun invalidInstalledArtifactIsRemovedBeforeReplacementDownloadToAvoidDoubleStorageRequirement() = runBlocking {
        withFixture { context ->
            val bytes = "replacement-model-artifact".toByteArray()
            val destination = JarvisLocalModelManager.modelFile(context)
            assertTrue(destination.parentFile!!.mkdirs() || destination.parentFile!!.isDirectory)
            // Same size as the expected artifact, but not its pinned content.
            destination.writeBytes(ByteArray(bytes.size) { 0x5a })
            val connection = FakeConnection(URL(TEST_URL), HttpURLConnection.HTTP_OK, bytes)
            var connectionFactoryCalled = false

            val installed = JarvisLocalModelManager.downloadArtifact(
                context,
                spec(bytes),
                {
                    connectionFactoryCalled = true
                    assertFalse(
                        "An unverified destination must be removed before the replacement transfer starts.",
                        destination.exists()
                    )
                    connection
                }
            )

            assertTrue(connectionFactoryCalled)
            assertTrue(connection.wasConnected)
            assertArrayEquals(bytes, installed.readBytes())
            assertFalse(File(installed.parentFile, installed.name + ".part").exists())
        }
    }

    @Test
    fun explicitOwnerStartedModelDownloadIsAllowedInOfflineOnlyWhileOrdinaryNetworkRemainsBlocked() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val ordinaryNetworkError = runCatching {
                JarvisAiModePreferences.requireNetworkAllowed(context, "Unapproved network request")
            }.exceptionOrNull()
            assertTrue(
                "An ordinary network request escaped Offline-only mode.",
                ordinaryNetworkError is IllegalStateException &&
                    ordinaryNetworkError.message.orEmpty().contains("Offline-only")
            )

            val bytes = "explicit-offline-model-download".toByteArray()
            val connection = FakeConnection(URL(TEST_URL), HttpURLConnection.HTTP_OK, bytes)
            val installed = JarvisLocalModelManager.downloadArtifact(
                context, spec(bytes), { connection }
            )
            assertTrue(connection.wasConnected)
            assertArrayEquals(bytes, installed.readBytes())
        }
    }

    @Test
    fun offlineModelDownloadExceptionRejectsAlternateHostsBeforeConnecting() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "unapproved-host-must-not-connect".toByteArray()
            val connection = FakeConnection(
                URL("https://example.invalid/test-model"),
                HttpURLConnection.HTTP_OK,
                bytes
            )
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(
                    context,
                    spec(bytes).copy(url = "https://example.invalid/test-model"),
                    { connection }
                )
            }.exceptionOrNull()
            assertTrue(
                "An alternate host used the Offline-only model-download exception.",
                error is IllegalArgumentException
            )
            assertFalse("An alternate host opened a connection.", connection.wasConnected)
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    @Test
    fun documentedHuggingFaceCdnRedirectIsValidatedAndArtifactIsVerified() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "redirected-model-payload".toByteArray()
            val cdnUrl = URL("https://cdn-lfs-us-1.hf.co/model/payload?signature=test")
            val redirect = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_MOVED_TEMP,
                byteArrayOf(),
                headers = mapOf("Location" to cdnUrl.toExternalForm())
            )
            val cdn = FakeConnection(cdnUrl, HttpURLConnection.HTTP_OK, bytes)
            val requestedUrls = mutableListOf<String>()
            val installed = JarvisLocalModelManager.downloadArtifact(
                context,
                spec(bytes),
                { url ->
                    requestedUrls += url.toExternalForm()
                    when (url.toExternalForm()) {
                        TEST_URL -> redirect
                        cdnUrl.toExternalForm() -> cdn
                        else -> error("Unexpected download URL: $url")
                    }
                }
            )

            assertEquals(listOf(TEST_URL, cdnUrl.toExternalForm()), requestedUrls)
            assertTrue(redirect.wasConnected)
            assertTrue(redirect.wasDisconnected)
            assertTrue(cdn.wasConnected)
            assertArrayEquals(bytes, installed.readBytes())
        }
    }

    @Test
    fun rangeHeaderIsPreservedAcrossAnApprovedCdnRedirect() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "resume-across-cdn-redirect".toByteArray()
            val prefixLength = 7
            partialFile(context).writeBytes(bytes.copyOfRange(0, prefixLength))
            val cdnUrl = URL("https://transfer.xethub.hf.co/storage/chunk?signature=test")
            val redirect = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_MOVED_TEMP,
                byteArrayOf(),
                headers = mapOf("Location" to cdnUrl.toExternalForm())
            )
            val cdn = FakeConnection(
                cdnUrl,
                HttpURLConnection.HTTP_PARTIAL,
                bytes.copyOfRange(prefixLength, bytes.size),
                headers = mapOf("Content-Range" to "bytes $prefixLength-${bytes.size - 1}/${bytes.size}")
            )
            val installed = JarvisLocalModelManager.downloadArtifact(
                context,
                spec(bytes),
                { url ->
                    when (url.toExternalForm()) {
                        TEST_URL -> redirect
                        cdnUrl.toExternalForm() -> cdn
                        else -> error("Unexpected download URL: $url")
                    }
                }
            )

            assertEquals("bytes=$prefixLength-", redirect.getRequestProperty("Range"))
            assertEquals("bytes=$prefixLength-", cdn.getRequestProperty("Range"))
            assertArrayEquals(bytes, installed.readBytes())
        }
    }

    @Test
    fun modelDownloadAllowlistUsesExactHttpsHostsAndRejectsCredentialsOrCustomPorts() {
        assertTrue(JarvisLocalModelManager.isAllowedModelDownloadUrl(URL(TEST_URL)))
        assertTrue(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("https://cas-server.xethub.hf.co/model/payload")
        ))
        assertFalse(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("https://huggingface.co.evil.com/litert-community/model/resolve/revision/file?download=true")
        ))
        assertFalse(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("https://cdn-lfs-us-1.hf.co.evil.com/model/payload")
        ))
        assertFalse(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("http://cdn-lfs-us-1.hf.co/model/payload")
        ))
        assertFalse(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("https://user@cdn-lfs-us-1.hf.co/model/payload")
        ))
        assertFalse(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("https://cdn-lfs-us-1.hf.co:444/model/payload")
        ))
        assertFalse(JarvisLocalModelManager.isAllowedModelDownloadUrl(
            URL("https://huggingface.co/other-repository/file?download=true")
        ))
    }

    @Test
    fun modelDownloadCannotStartDirectlyFromAnApprovedCdnHost() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "cdn-origin-must-not-download".toByteArray()
            var factoryCalls = 0
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(
                    context,
                    spec(bytes).copy(url = "https://cdn-lfs-us-1.hf.co/arbitrary/path"),
                    connectionFactory = { _ ->
                        factoryCalls++
                        error("An approved CDN host must only be reached through a checked redirect.")
                    }
                )
            }.exceptionOrNull()

            assertTrue(error is IllegalArgumentException)
            assertEquals(0, factoryCalls)
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    @Test
    fun redirectToUnapprovedHostIsRejectedBeforeOpeningSecondSocket() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "must-not-download".toByteArray()
            val redirect = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_MOVED_TEMP,
                byteArrayOf(),
                headers = mapOf("Location" to "https://example.invalid/model")
            )
            var factoryCalls = 0
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(
                    context,
                    spec(bytes),
                    connectionFactory = { url ->
                        factoryCalls++
                        redirect
                    }
                )
            }.exceptionOrNull()

            assertTrue(error is IllegalArgumentException)
            assertEquals("Only the initial trusted endpoint may be opened.", 1, factoryCalls)
            assertTrue(redirect.wasConnected)
            assertTrue(redirect.wasDisconnected)
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    @Test
    fun redirectDowngradeIsRejectedBeforeOpeningSecondSocket() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "must-not-download".toByteArray()
            val redirect = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_MOVED_TEMP,
                byteArrayOf(),
                headers = mapOf("Location" to "http://cdn-lfs-us-1.hf.co/model/payload")
            )
            var factoryCalls = 0
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(
                    context,
                    spec(bytes),
                    connectionFactory = { _ ->
                        factoryCalls++
                        redirect
                    }
                )
            }.exceptionOrNull()

            assertTrue(error is IllegalArgumentException)
            assertEquals(1, factoryCalls)
            assertTrue(redirect.wasDisconnected)
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    @Test
    fun redirectChainIsBoundedAndEveryHopIsDisconnected() = runBlocking {
        withFixture(AiMode.OFFLINE_ONLY) { context ->
            val bytes = "redirect-loop-must-fail".toByteArray()
            val redirects = (0..JarvisLocalModelManager.MAX_DOWNLOAD_REDIRECTS).map { index ->
                FakeConnection(
                    URL(TEST_URL),
                    HttpURLConnection.HTTP_MOVED_TEMP,
                    byteArrayOf(),
                    headers = mapOf(
                        "Location" to "https://cdn-lfs-us-1.hf.co/model/$index"
                    )
                )
            }
            var factoryCalls = 0
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(
                    context,
                    spec(bytes),
                    connectionFactory = { _ ->
                        redirects.getOrNull(factoryCalls++) ?: error("Unexpected redirect allocation.")
                    }
                )
            }.exceptionOrNull()

            assertTrue(error is IllegalStateException)
            assertEquals(JarvisLocalModelManager.MAX_DOWNLOAD_REDIRECTS + 1, factoryCalls)
            assertTrue(redirects.take(factoryCalls).all { it.wasDisconnected })
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    @Test
    fun validRangeResponseResumesTheExistingPrefix() = runBlocking {
        withFixture { context ->
            val bytes = "jarvis-resumable-test-payload".toByteArray()
            val prefixLength = 8
            val partial = partialFile(context)
            partial.writeBytes(bytes.copyOfRange(0, prefixLength))
            val suffix = bytes.copyOfRange(prefixLength, bytes.size)
            val connection = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_PARTIAL,
                suffix,
                headers = mapOf(
                    "Content-Range" to "bytes $prefixLength-${bytes.size - 1}/${bytes.size}"
                )
            )
            val installed = JarvisLocalModelManager.downloadArtifact(
                context, spec(bytes), { connection }
            )
            assertEquals("bytes=$prefixLength-", connection.getRequestProperty("Range"))
            assertArrayEquals(bytes, installed.readBytes())
            assertFalse(partial.exists())
        }
    }

    @Test
    fun ignoredRangeRestartsFromTheFullResponseInsteadOfAppending() = runBlocking {
        withFixture { context ->
            val bytes = "full-response-after-range-reset".toByteArray()
            val partial = partialFile(context).apply { writeBytes("stale-prefix".toByteArray()) }
            val connection = FakeConnection(URL(TEST_URL), HttpURLConnection.HTTP_OK, bytes)
            val installed = JarvisLocalModelManager.downloadArtifact(
                context, spec(bytes), { connection }
            )
            assertArrayEquals(bytes, installed.readBytes())
            assertFalse(partial.exists())
        }
    }

    @Test
    fun malformedContentRangeDiscardsTheUntrustedPartial() = runBlocking {
        withFixture { context ->
            val bytes = "range-check-payload".toByteArray()
            val partial = partialFile(context).apply { writeBytes(bytes.copyOfRange(0, 4)) }
            val connection = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_PARTIAL,
                bytes.copyOfRange(4, bytes.size),
                headers = mapOf("Content-Range" to "bytes 3-${bytes.size - 1}/${bytes.size}")
            )
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { connection })
            }.exceptionOrNull()
            assertNotNull(error)
            assertTrue(error?.message.orEmpty().contains("expected 'bytes 4-${bytes.size - 1}/${bytes.size}'"))
            assertTrue(error?.message.orEmpty().contains("received 'bytes 3-${bytes.size - 1}/${bytes.size}'"))
            assertFalse(partial.exists())
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    @Test
    fun mismatchedContentLengthDiscardsTheSavedPrefix() = runBlocking {
        withFixture { context ->
            val bytes = "content-length-validation".toByteArray()
            val prefixLength = 6
            val partial = partialFile(context).apply {
                writeBytes(bytes.copyOfRange(0, prefixLength))
            }
            val suffix = bytes.copyOfRange(prefixLength, bytes.size)
            val connection = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_PARTIAL,
                suffix,
                declaredLength = suffix.size.toLong() - 1L,
                headers = mapOf(
                    "Content-Range" to "bytes $prefixLength-${bytes.size - 1}/${bytes.size}"
                )
            )
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { connection })
            }.exceptionOrNull()
            assertNotNull(error)
            assertFalse(partial.exists())
        }
    }

    @Test
    fun rangeNotSatisfiableDiscardsThePartialAndFailsClosed() = runBlocking {
        withFixture { context ->
            val bytes = "range-not-satisfiable".toByteArray()
            val partial = partialFile(context).apply { writeBytes(bytes.copyOfRange(0, 5)) }
            val connection = FakeConnection(
                URL(TEST_URL),
                416,
                byteArrayOf()
            )
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { connection })
            }.exceptionOrNull()
            assertNotNull(error)
            assertFalse(partial.exists())
        }
    }

    @Test
    fun interruptedTransferCanResumeAfterTheProcessRestarts() = runBlocking {
        withFixture { context ->
            val bytes = "process-restart-resume-payload".toByteArray()
            val firstConnection = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_OK,
                bytes.copyOfRange(0, 9),
                declaredLength = bytes.size.toLong()
            )
            val firstError = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { firstConnection })
            }.exceptionOrNull()
            assertNotNull(firstError)
            val partial = partialFile(context)
            assertEquals(9L, partial.length())

            val suffix = bytes.copyOfRange(9, bytes.size)
            val resumed = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_PARTIAL,
                suffix,
                headers = mapOf("Content-Range" to "bytes 9-${bytes.size - 1}/${bytes.size}")
            )
            val installed = JarvisLocalModelManager.downloadArtifact(
                context, spec(bytes), { resumed }
            )
            assertArrayEquals(bytes, installed.readBytes())
        }
    }

    @Test
    fun cancellationPreservesOnlyTheUntrustedPartialForLaterResume() = runBlocking {
        withFixture { context ->
            val bytes = "cancel-then-resume-test-payload".toByteArray()
            val firstChunk = bytes.copyOfRange(0, 8)
            val first = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_OK,
                firstChunk,
                declaredLength = bytes.size.toLong()
            )
            val cancelled = supervisorScope {
                val attempt = async {
                    JarvisLocalModelManager.downloadArtifact(
                        context,
                        spec(bytes),
                        { first },
                        onProgress = { progress ->
                            if (progress.downloadedBytes > 0L) throw CancellationException("test cancellation")
                        }
                    )
                }
                runCatching { attempt.await() }.exceptionOrNull()
            }
            assertTrue(cancelled is CancellationException)
            assertEquals(firstChunk.size.toLong(), partialFile(context).length())
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())

            val suffix = bytes.copyOfRange(firstChunk.size, bytes.size)
            val resumed = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_PARTIAL,
                suffix,
                headers = mapOf(
                    "Content-Range" to "bytes ${firstChunk.size}-${bytes.size - 1}/${bytes.size}"
                )
            )
            val installed = JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { resumed })
            assertArrayEquals(bytes, installed.readBytes())
        }
    }

    @Test
    fun checksumMismatchRejectsTheArtifactAndRemovesThePartial() = runBlocking {
        withFixture { context ->
            val bytes = "tampered-test-artifact".toByteArray()
            val connection = FakeConnection(URL(TEST_URL), HttpURLConnection.HTTP_OK, bytes)
            val badSpec = spec(bytes).copy(expectedSha256 = "0".repeat(64))
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, badSpec, { connection })
            }.exceptionOrNull()
            assertNotNull(error)
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
            assertFalse(partialFile(context).exists())
        }
    }

    @Test
    fun oversizedStreamIsRejectedAndNeverInstalled() = runBlocking {
        withFixture { context ->
            val bytes = "expected-model".toByteArray()
            val oversized = bytes + byteArrayOf(0x7f)
            val connection = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_OK,
                oversized,
                declaredLength = -1L
            )
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { connection })
            }.exceptionOrNull()
            assertNotNull(error)
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
            assertFalse(partialFile(context).exists())
        }
    }

    @Test
    fun corruptedResumePrefixIsCaughtByTheFinalArtifactHash() = runBlocking {
        withFixture { context ->
            val bytes = "trusted-prefix-and-server-suffix".toByteArray()
            val prefixLength = 7
            val corruptPrefix = bytes.copyOfRange(0, prefixLength).also { it[0] = (it[0].toInt() xor 0x01).toByte() }
            val partial = partialFile(context).apply { writeBytes(corruptPrefix) }
            val connection = FakeConnection(
                URL(TEST_URL),
                HttpURLConnection.HTTP_PARTIAL,
                bytes.copyOfRange(prefixLength, bytes.size),
                headers = mapOf("Content-Range" to "bytes $prefixLength-${bytes.size - 1}/${bytes.size}")
            )
            val error = runCatching {
                JarvisLocalModelManager.downloadArtifact(context, spec(bytes), { connection })
            }.exceptionOrNull()
            assertNotNull(error)
            assertFalse(partial.exists())
            assertFalse(JarvisLocalModelManager.modelFile(context).exists())
        }
    }

    private suspend fun withFixture(
        mode: AiMode = AiMode.AUTO,
        block: suspend (Context) -> Unit
    ) {
        val base = InstrumentationRegistry.getInstrumentation().targetContext
        val root = File(base.cacheDir, "model-downloader-test-${System.nanoTime()}")
        assertTrue(root.mkdirs())
        val preferences = base.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val context = IsolatedContext(base, root)
        try {
            check(preferences.edit().putString(JarvisAiModePreferences.MODE_KEY, mode.name).commit())
            block(context)
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
            root.deleteRecursively()
        }
    }

    private fun spec(bytes: ByteArray) = JarvisLocalModelManager.DownloadSpec(
        url = TEST_URL,
        expectedBytes = bytes.size.toLong(),
        expectedSha256 = sha256(bytes),
        minimumFreeBytesAfterDownload = 0L,
        progressIntervalBytes = 1L
    )

    private fun partialFile(context: Context): File {
        val destination = JarvisLocalModelManager.modelFile(context)
        assertTrue(destination.parentFile!!.mkdirs() || destination.parentFile!!.isDirectory)
        return File(destination.parentFile, destination.name + ".part")
    }

    private fun sha256(bytes: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(bytes)
            .joinToString("") { "%02x".format(it.toInt() and 0xff) }

    private companion object {
        const val TEST_URL = "https://huggingface.co/litert-community/Qwen3-1.7B/resolve/ebb4eef4c07c0ecf019fa3cf7b501771d44ca21f/Qwen3_1.7B.litertlm?download=true"
    }
}
