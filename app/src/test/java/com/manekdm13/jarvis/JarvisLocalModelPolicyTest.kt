package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisLocalModelPolicyTest {
    private val supportedDeviceRam = 8L * 1024L * 1024L * 1024L

    @Test
    fun verifiedInstalledModelRemainsRetryableAfterARecoverableFailure() {
        assertEquals(
            LocalModelStatus.READY,
            JarvisLocalModelPolicy.effectiveStatus(
                LocalModelStatus.FAILED,
                modelInstalled = true,
                modelIntegrityVerified = true
            )
        )
    }


    @Test
    fun installedModelIsNotReadyUntilItsIntegrityHasBeenVerified() {
        assertEquals(
            LocalModelStatus.FAILED,
            JarvisLocalModelPolicy.effectiveStatus(
                LocalModelStatus.READY,
                modelInstalled = true,
                modelIntegrityVerified = false
            )
        )
    }

    @Test
    fun verifiedInstalledModelCanBeReportedReadyAfterProcessRecovery() {
        assertEquals(
            LocalModelStatus.READY,
            JarvisLocalModelPolicy.effectiveStatus(
                LocalModelStatus.READY,
                modelInstalled = true,
                modelIntegrityVerified = true
            )
        )
    }

    @Test
    fun sameSizedButUnverifiedOrCorruptModelRemainsFailed() {
        assertEquals(
            LocalModelStatus.FAILED,
            JarvisLocalModelPolicy.effectiveStatus(
                LocalModelStatus.FAILED,
                modelInstalled = true,
                modelIntegrityVerified = false
            )
        )
    }

    @Test
    fun failedStatusIsPreservedWhenNoModelIsInstalled() {
        assertEquals(
            LocalModelStatus.FAILED,
            JarvisLocalModelPolicy.effectiveStatus(LocalModelStatus.FAILED, modelInstalled = false)
        )
    }

    @Test
    fun activeModelTransitionsAreNeverReportedAsReady() {
        listOf(LocalModelStatus.DOWNLOADING, LocalModelStatus.LOADING, LocalModelStatus.BUSY).forEach { active ->
            assertEquals(active, JarvisLocalModelPolicy.effectiveStatus(active, modelInstalled = true))
        }
    }


    @Test
    fun contextWindowTruncationIsNotAcceptedAsACompleteAnswer() {
        val error = assertThrows(IllegalStateException::class.java) {
            JarvisLocalModelPolicy.requireCompleteTurn("max_tokens")
        }
        assertEquals(true, error.message.orEmpty().contains("context window"))
    }

    @Test
    fun missingTerminalFinishReasonFailsClosed() {
        val error = assertThrows(IllegalStateException::class.java) {
            JarvisLocalModelPolicy.requireCompleteTurn(null)
        }
        assertEquals(true, error.message.orEmpty().contains("completion marker"))
    }

    @Test
    fun normalAndFutureTerminalReasonsRemainAccepted() {
        JarvisLocalModelPolicy.requireCompleteTurn("stop")
        JarvisLocalModelPolicy.requireCompleteTurn("future_terminal_reason")
    }

    @Test
    fun prefersGpuWhenDeviceAndAvailableMemoryAreSufficient() {
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = supportedDeviceRam,
            availableRamBytes = 4L * 1024L * 1024L * 1024L,
            lowMemory = false
        )
        assertEquals(JarvisLocalModelPolicy.BackendChoice.GPU, choice)
    }

    @Test
    fun usesCpuFallbackWhenGpuIsUnavailableAndAvailableMemoryIsSufficient() {
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = supportedDeviceRam,
            availableRamBytes = JarvisLocalModelPolicy.CPU_MIN_AVAILABLE_RAM_BYTES,
            lowMemory = false,
            allowGpu = false
        )
        assertEquals(JarvisLocalModelPolicy.BackendChoice.CPU, choice)
    }

    @Test
    fun rejectsCpuFallbackBelowTheAvailableRamFloor() {
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = supportedDeviceRam,
            availableRamBytes = JarvisLocalModelPolicy.CPU_MIN_AVAILABLE_RAM_BYTES - 1,
            lowMemory = false,
            allowGpu = false
        )
        assertEquals(JarvisLocalModelPolicy.BackendChoice.REJECT, choice)
    }

    @Test
    fun rejectsADeviceBelowTheTotalRamFloorEvenWhenSwapCouldMakeItAppearLarger() {
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = JarvisLocalModelPolicy.MIN_DEVICE_TOTAL_RAM_BYTES - 1,
            availableRamBytes = 7L * 1024L * 1024L * 1024L,
            lowMemory = false
        )
        assertEquals(JarvisLocalModelPolicy.BackendChoice.REJECT, choice)
    }

    @Test
    fun rejectsWhenAndroidFlagsLowMemoryDespiteHighAvailableMemory() {
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = supportedDeviceRam,
            availableRamBytes = 7L * 1024L * 1024L * 1024L,
            lowMemory = true
        )
        assertEquals(JarvisLocalModelPolicy.BackendChoice.REJECT, choice)
    }

    @Test
    fun rejectsNegativeAvailableRam() {
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = supportedDeviceRam,
            availableRamBytes = -1,
            lowMemory = false
        )
        assertEquals(JarvisLocalModelPolicy.BackendChoice.REJECT, choice)
    }

    @Test
    fun qwenThinkingIsSeparatedFromFinalAnswerContent() {
        assertEquals("thought", JarvisLocalModelPolicy.QWEN3_THOUGHT_CHANNEL_NAME)
        assertEquals("<think>", JarvisLocalModelPolicy.QWEN3_THOUGHT_CHANNEL_START)
        assertEquals("</think>", JarvisLocalModelPolicy.QWEN3_THOUGHT_CHANNEL_END)
    }
}
