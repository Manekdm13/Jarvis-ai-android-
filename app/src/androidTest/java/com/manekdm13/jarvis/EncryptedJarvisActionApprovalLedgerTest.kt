package com.manekdm13.jarvis

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class EncryptedJarvisActionApprovalLedgerTest {
    private val context: Context = ApplicationProvider.getApplicationContext()

    @Before
    fun clearLedger() {
        context.getSharedPreferences("jarvis_action_approvals", Context.MODE_PRIVATE)
            .edit().clear().commit()
    }

    @After
    fun cleanLedger() {
        context.getSharedPreferences("jarvis_action_approvals", Context.MODE_PRIVATE)
            .edit().clear().commit()
    }

    @Test
    fun approvalSurvivesFreshLedgerInstanceAndCanOnlyBeConsumedOnce() {
        EncryptedJarvisActionApprovalLedger(context).grantAfterExplicitConfirmation(
            missionId = "mission-1",
            taskId = "task-1",
            actionFingerprint = "sha256:send-this-exact-message",
            nowMillis = 1_000L
        )

        val recovered = EncryptedJarvisActionApprovalLedger(context)
        assertTrue(recovered.consumeIfValid("mission-1", "task-1", "sha256:send-this-exact-message", 1_001L))
        assertFalse(recovered.consumeIfValid("mission-1", "task-1", "sha256:send-this-exact-message", 1_002L))
    }

    @Test
    fun approvalCannotBeUsedForAnotherActionOrAfterExpiry() {
        val ledger = EncryptedJarvisActionApprovalLedger(context)
        ledger.grantAfterExplicitConfirmation(
            missionId = "mission-1",
            taskId = "task-1",
            actionFingerprint = "sha256:approved-payload",
            nowMillis = 1_000L,
            ttlMillis = 500L
        )

        assertFalse(ledger.consumeIfValid("mission-1", "task-1", "sha256:changed-payload", 1_100L))
        assertTrue(ledger.consumeIfValid("mission-1", "task-1", "sha256:approved-payload", 1_499L))

        ledger.grantAfterExplicitConfirmation(
            missionId = "mission-1",
            taskId = "task-1",
            actionFingerprint = "sha256:expires-now",
            nowMillis = 2_000L,
            ttlMillis = 500L
        )
        assertFalse(ledger.consumeIfValid("mission-1", "task-1", "sha256:expires-now", 2_500L))
    }

    @Test(expected = IllegalArgumentException::class)
    fun approvalLifetimeCannotBeExtendedBeyondTwoMinutes() {
        EncryptedJarvisActionApprovalLedger(context).grantAfterExplicitConfirmation(
            missionId = "mission-1",
            taskId = "task-1",
            actionFingerprint = "sha256:payload",
            nowMillis = 1_000L,
            ttlMillis = 120_001L
        )
    }
}
