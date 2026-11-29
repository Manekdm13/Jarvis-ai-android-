package com.manekdm13.jarvis

import android.content.Context
import android.content.Intent
import androidx.work.WorkInfo
import androidx.work.WorkManager
import androidx.work.testing.WorkManagerTestInitHelper
import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.performScrollTo
import androidx.compose.ui.test.performClick
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import java.util.concurrent.TimeUnit
import java.util.concurrent.CountDownLatch
import java.util.concurrent.Executors

class JarvisLaunchTest {
    @get:Rule
    val composeRule = createAndroidComposeRule<MainActivity>()

    @Test
    fun launchShowsAssistantAndApprovalPolicy() {
        composeRule.onNodeWithText("J.A.R.V.I.S").assertIsDisplayed()
        // Chat is now the landing screen; the old dashboard tagline is intentionally removed.
        composeRule.onNodeWithText("Message your assistant…").assertIsDisplayed()
        composeRule.onNodeWithText("Chat").performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithText("Message your assistant…").assertIsDisplayed()
        composeRule.onNodeWithText("Send  ➤").assertIsDisplayed()
        composeRule.onNodeWithText("Voice chat", substring = true).assertIsDisplayed()
    }


    @Test
    fun gatewayStatusDoesNotClaimOnlineBeforeAHealthCheck() {
        composeRule.onNodeWithText("NOT VERIFIED", substring = true).assertIsDisplayed()
    }

    @Test
    fun settingsIsReachableFromHeaderOnNarrowScreens() {
        composeRule.onNodeWithText("⚙ Settings").assertIsDisplayed().performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithText("AI gateway URL").assertIsDisplayed()
        composeRule.onNodeWithText("Private gateway token").assertDoesNotExist()
        composeRule.onNodeWithText("Test gateway connection").assertIsDisplayed()
    }

    @Test
    fun sectionHubOpensARealSpecialistWorkspace() {
        composeRule.onNodeWithText("21 Sections").performScrollTo().performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithText("JARVIS 3.0 • 21 SYSTEM SECTIONS").performScrollTo().assertIsDisplayed()
        composeRule.onAllNodesWithText("Open")[0].performClick()
        composeRule.onNodeWithText("Command Centre").assertIsDisplayed()
        composeRule.onNodeWithText("QUICK ACTIONS").assertIsDisplayed()
        composeRule.onNodeWithText("Show my system status").assertIsDisplayed()
        composeRule.onNodeWithText("← All 21 sections").performClick()
        composeRule.waitForIdle()
        composeRule.onNodeWithText("JARVIS 3.0 • 21 SYSTEM SECTIONS").assertIsDisplayed()
    }

    @Test
    fun gatewayClientExposesTokenlessEntryPoints() {
        val methods = AiGatewayClient::class.java.declaredMethods
        assertTrue(methods.any {
            it.name == "checkHealth" && it.parameterTypes.contentEquals(arrayOf(String::class.java))
        })
        assertTrue(methods.any {
            it.name == "reply" && it.parameterTypes.contentEquals(
                arrayOf(String::class.java, String::class.java, String::class.java, String::class.java)
            )
        })
        assertTrue(methods.any {
            it.name == "runWebAgent" && it.parameterTypes.contentEquals(
                arrayOf(String::class.java, String::class.java, String::class.java)
            )
        })
    }

    @Test
    fun conversationMemoryPersistsEncryptedMessagesAndRejectsCorruptData() {
        // Use instrumentation-private preferences; never touch the installed app's
        // actual conversation history.
        val testContext = InstrumentationRegistry.getInstrumentation().context
        val preferences = testContext.getSharedPreferences(
            "jarvis_private_memory",
            Context.MODE_PRIVATE
        )
        preferences.edit().clear().apply()

        val privateMessage = "JARVIS conversation encryption regression test"
        ConversationMemory(testContext).save(listOf(privateMessage))

        val storedCiphertext = assertNotNullAndGet(
            preferences.getString("conversation_ciphertext", null)
        )
        assertFalse(
            "Conversation plaintext must not be stored in preferences",
            storedCiphertext.contains(privateMessage)
        )
        assertEquals(
            "A fresh memory instance should restore the saved conversation",
            listOf(privateMessage),
            ConversationMemory(testContext).load()
        )

        // A malformed packed IV/ciphertext must be discarded safely, not crash
        // startup or return corrupted conversation text.
        preferences.edit().putString("conversation_ciphertext", "AQID").apply()
        assertEquals(emptyList<String>(), ConversationMemory(testContext).load())
        assertFalse(
            "Corrupt ciphertext should be removed after the failed decrypt",
            preferences.contains("conversation_ciphertext")
        )
    }

    @Test
    fun personalProfileIsOptInEncryptedAndClearable() {
        // Use the instrumentation package's private preferences so this test never
        // reads, overwrites, or clears the owner's real JARVIS profile.
        val testContext = InstrumentationRegistry.getInstrumentation().context
        val profileMemory = UserProfileMemory(testContext)
        val preferences = testContext.getSharedPreferences(
            "jarvis_private_profile",
            Context.MODE_PRIVATE
        )

        // apply() updates the in-memory preferences synchronously. Do not assert
        // the asynchronous disk-write result: some emulator images report false
        // here even though the isolated preferences are correctly cleared.
        preferences.edit().clear().apply()
        val suggestedProfile = profileMemory.load()
        assertTrue("The editable suggestion should be available", suggestedProfile.isNotBlank())
        assertEquals("An unsaved suggestion must not be sent to online AI", "", profileMemory.loadSaved())

        val privateText = "JARVIS profile encryption test"
        profileMemory.save(privateText)
        assertEquals(privateText, profileMemory.loadSaved())

        val storedCiphertext = assertNotNullAndGet(
            preferences.getString("profile_ciphertext", null)
        )
        assertFalse("Profile plaintext must not be stored in preferences", storedCiphertext.contains(privateText))

        profileMemory.clear()
        assertEquals("Clearing must disable profile context", "", profileMemory.loadSaved())
    }

    @Test
    fun autonomousTaskLedgerPersistsStateAcrossEngineInstances() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()

        val firstEngine = JarvisTaskEngine(testContext)
        val created = firstEngine.create("Regression: plan a research task", "Persist this note")
        assertEquals(JarvisTaskStatus.PLANNED, created.status)
        val encryptedLedger = assertNotNullAndGet(
            testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
                .getString("tasks_ciphertext_v2", null)
        )
        assertFalse("Task titles must not be stored as plaintext", encryptedLedger.contains("Regression: plan a research task"))
        assertFalse("Legacy plaintext ledger key must be removed after save",
            testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE).contains("tasks_v1"))

        val restoredEngine = JarvisTaskEngine(testContext)
        val restored = restoredEngine.load().single()
        assertEquals(created.id, restored.id)
        assertEquals("Persist this note", restored.notes)

        val waiting = restoredEngine.updateStatus(
            created.id,
            JarvisTaskStatus.WAITING_FOR_APPROVAL,
            "A consequential step needs explicit review"
        )
        assertEquals(JarvisTaskStatus.WAITING_FOR_APPROVAL, waiting?.status)
        assertEquals(
            JarvisTaskStatus.WAITING_FOR_APPROVAL,
            JarvisTaskEngine(testContext).load().single().status
        )

        restoredEngine.delete(created.id)
        assertTrue(JarvisTaskEngine(testContext).load().isEmpty())
    }

    @Test
    fun legacyPlaintextTaskLedgerMigratesToKeystoreCiphertext() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
        preferences.edit().clear().putString(
            "tasks_v1",
            """[{"id":"legacy-task","title":"Private legacy task","status":"PLANNED","createdAt":1,"updatedAt":1,"notes":"legacy note","planId":""}]"""
        ).commit()

        val migrated = JarvisTaskEngine(testContext).load().single()
        assertEquals("legacy-task", migrated.id)
        assertEquals("Private legacy task", migrated.title)
        val ciphertext = assertNotNullAndGet(preferences.getString("tasks_ciphertext_v2", null))
        assertFalse(ciphertext.contains("Private legacy task"))
        assertFalse(preferences.contains("tasks_v1"))
        assertEquals("Private legacy task", JarvisTaskEngine(testContext).load().single().title)
    }

    @Test
    fun consequentialBackgroundTasksRequireAnApprovalCheckpoint() {
        assertTrue(JarvisTaskApprovalPolicy.requiresApproval("Send an email to the scholarship office"))
        assertTrue(JarvisTaskApprovalPolicy.requiresApproval("Delete duplicate files"))
        assertTrue(JarvisTaskApprovalPolicy.requiresApproval("Publish this social post"))
        assertFalse(JarvisTaskApprovalPolicy.requiresApproval("Research food safety regulations"))
        assertFalse(JarvisTaskApprovalPolicy.requiresApproval("Prepare a study plan"))
    }

    @Test
    fun backgroundWorkerCannotBypassApprovalAndApprovalIsOneTime() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        val engine = JarvisTaskEngine(testContext)
        val task = engine.create("Send an email to the office")

        // Even if a worker is directly enqueued after the UI state is set,
        // the engine requires a persisted approval checkpoint.
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
        assertFalse(engine.claimForExecution(task.id, "worker-a"))
        assertEquals(JarvisTaskStatus.WAITING_FOR_APPROVAL, engine.load().single().status)

        val approved = engine.approveForExecution(task.id)
        assertTrue(approved?.approvalGranted == true)
        assertTrue(engine.claimForExecution(task.id, "worker-a"))
        assertTrue(engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "Draft prepared"))
        assertFalse(engine.claimForExecution(task.id, "worker-a"))
        assertFalse(engine.load().single().approvalGranted)
    }

    @Test
    fun concurrentEngineInstancesCannotClaimOneTaskTwice() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        val task = JarvisTaskEngine(context).create("Concurrent lease race test")
        JarvisTaskEngine(context).updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        val ready = CountDownLatch(2)
        val start = CountDownLatch(1)
        val pool = Executors.newFixedThreadPool(2)
        try {
            val first = pool.submit<Boolean> {
                ready.countDown()
                start.await()
                JarvisTaskEngine(context).claimForExecution(task.id, "parallel-worker-A")
            }
            val second = pool.submit<Boolean> {
                ready.countDown()
                start.await()
                JarvisTaskEngine(context).claimForExecution(task.id, "parallel-worker-B")
            }
            assertTrue("Both worker threads should be ready", ready.await(5, TimeUnit.SECONDS))
            start.countDown()
            val wins = listOf(first.get(5, TimeUnit.SECONDS), second.get(5, TimeUnit.SECONDS)).count { it }
            assertEquals("Exactly one distinct WorkManager request may own a task", 1, wins)
        } finally {
            pool.shutdownNow()
        }
    }

    @Test
    fun workManagerRunsTheProductionTaskWorkerAndPersistsItsOutcome() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        // WorkManager's test implementation still exercises its real enqueue,
        // constraints, unique-work database, scheduler, and Worker invocation.
        WorkManagerTestInitHelper.initializeTestWorkManager(context)
        val workManager = WorkManager.getInstance(context)
        val testDriver = assertNotNullAndGet(WorkManagerTestInitHelper.getTestDriver(context))

        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
            .edit().remove("ai_gateway_url").commit()

        val engine = JarvisTaskEngine(context)
        val task = engine.create("WorkManager integration test task")
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        JarvisTaskScheduler.enqueue(context, task.id)
        val uniqueName = "jarvis-task-${task.id}"
        var infos = workManager.getWorkInfosForUniqueWork(uniqueName).get(10, TimeUnit.SECONDS)
        assertEquals("One unique WorkManager request should be persisted", 1, infos.size)
        testDriver.setAllConstraintsMet(infos.single().id)

        val deadline = android.os.SystemClock.elapsedRealtime() + 20_000L
        do {
            infos = workManager.getWorkInfosForUniqueWork(uniqueName).get(5, TimeUnit.SECONDS)
            if (infos.single().state.isFinished) break
            Thread.sleep(100)
        } while (android.os.SystemClock.elapsedRealtime() < deadline)

        assertEquals("The real worker should finish when the missing gateway is detected",
            WorkInfo.State.FAILED, infos.single().state)
        assertEquals("The worker must persist its failure in the encrypted task ledger",
            JarvisTaskStatus.FAILED, JarvisTaskEngine(context).load().single().status)
    }

    @Test
    fun taskExecutionLeaseRejectsDifferentWorkersAndResumesSameRequestAfterProcessRecreation() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE).edit().clear().commit()
        val task = JarvisTaskEngine(context).create("Research food safety regulations")
        val firstEngine = JarvisTaskEngine(context)
        firstEngine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        assertTrue(firstEngine.claimForExecution(task.id, "work-request-A", now = 1_000L))
        // A distinct WorkManager request cannot execute while A owns the durable lease.
        assertFalse(JarvisTaskEngine(context).claimForExecution(task.id, "work-request-B", now = 2_000L))
        // WorkManager retry of the same request can resume after process recreation.
        assertTrue(JarvisTaskEngine(context).claimForExecution(task.id, "work-request-A", now = 3_000L))
        assertEquals("work-request-A", JarvisTaskEngine(context).load().single().executionOwnerId)
    }

    @Test
    fun expiredExecutionLeaseCanBeReclaimedAfterAbandonedWorker() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE).edit().clear().commit()
        val task = JarvisTaskEngine(context).create("Research food safety regulations")
        val engine = JarvisTaskEngine(context)
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        assertTrue(engine.claimForExecution(task.id, "abandoned-request", now = 10_000L))
        assertFalse(engine.claimForExecution(task.id, "recovery-request", now = 20_000L))
        assertTrue(engine.claimForExecution(
            task.id,
            "recovery-request",
            now = 10_000L + JarvisTaskEngine.EXECUTION_LEASE_MILLIS + 1L
        ))
        assertEquals("recovery-request", engine.load().single().executionOwnerId)
    }

    @Test
    fun activeWorkerCanRenewLeaseButOtherWorkersCannot() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE).edit().clear().commit()
        val task = JarvisTaskEngine(context).create("Research food safety regulations")
        val engine = JarvisTaskEngine(context)
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
        assertTrue(engine.claimForExecution(task.id, "owner-A", now = 1_000L))

        assertFalse(engine.renewExecutionLease(task.id, "owner-B", now = 2_000L))
        assertTrue(engine.renewExecutionLease(task.id, "owner-A", now = 2_000L))
        assertFalse(engine.claimForExecution(
            task.id, "owner-B",
            now = 1_000L + JarvisTaskEngine.EXECUTION_LEASE_MILLIS + 1L
        ))
        assertEquals("owner-A", engine.load().single().executionOwnerId)
    }

    @Test
    fun expiredWorkerCannotCommitAfterAnotherRequestReclaimsLease() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE).edit().clear().commit()
        val task = JarvisTaskEngine(context).create("Research food safety regulations")
        val engine = JarvisTaskEngine(context)
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
        assertTrue(engine.claimForExecution(task.id, "old-request", now = 1_000L))
        assertTrue(engine.claimForExecution(
            task.id,
            "recovery-request",
            now = 1_000L + JarvisTaskEngine.EXECUTION_LEASE_MILLIS + 1L
        ))

        assertFalse(engine.finishIfInProgress(
            task.id, JarvisTaskStatus.COMPLETED, "Stale result", "old-request"
        ))
        assertEquals(JarvisTaskStatus.IN_PROGRESS, engine.load().single().status)
        assertEquals("recovery-request", engine.load().single().executionOwnerId)
        assertTrue(engine.finishIfInProgress(
            task.id, JarvisTaskStatus.COMPLETED, "Recovered result", "recovery-request"
        ))
    }

    @Test
    fun cancellationClearsLeaseAndCannotBeOverwrittenByWorker() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE).edit().clear().commit()
        val task = JarvisTaskEngine(context).create("Research food safety regulations")
        val engine = JarvisTaskEngine(context)
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
        assertTrue(engine.claimForExecution(task.id, "active-worker"))
        assertTrue(engine.cancelIfActive(task.id))
        val cancelled = engine.load().single()
        assertEquals(JarvisTaskStatus.CANCELLED, cancelled.status)
        assertNull(cancelled.executionOwnerId)
        assertEquals(0L, cancelled.executionLeaseUntil)
        assertFalse(engine.finishIfInProgress(
            task.id, JarvisTaskStatus.COMPLETED, "late output", "active-worker"
        ))
    }

    @Test
    fun lateWorkerCannotOverwriteCancellation() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        val engine = JarvisTaskEngine(testContext)
        val task = engine.create("Research food safety regulations")
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
        assertTrue(engine.claimForExecution(task.id, "worker-a"))

        engine.updateStatus(task.id, JarvisTaskStatus.CANCELLED, "Cancelled by the user.")
        assertFalse(engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "Late result"))
        assertEquals(JarvisTaskStatus.CANCELLED, engine.load().single().status)
    }

    @Test
    fun autonomousAgentCreatesGroupedMultiStepPlans() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        testContext.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()

        val engine = JarvisTaskEngine(testContext)
        val steps = engine.createPlan(
            "Prepare a research report",
            listOf("1. Define the research question", "2. Find primary sources", "- Compare evidence", "3. Draft findings")
        )

        assertEquals(4, steps.size)
        assertEquals(1, steps.mapNotNull { it.planId }.distinct().size)
        assertTrue(steps.all { it.status == JarvisTaskStatus.PLANNED })
        assertTrue(steps.all { it.notes.contains("Prepare a research report") })
        assertEquals(steps.map { it.id }.toSet(), engine.load().map { it.id }.toSet())

        val started = engine.updateStatus(steps.first().id, JarvisTaskStatus.IN_PROGRESS)
        assertEquals(JarvisTaskStatus.IN_PROGRESS, started?.status)
        assertEquals(JarvisTaskStatus.PLANNED, engine.load().last().status)
    }

    @Test
    fun communicationDraftsAndCallsRequireActionSpecificApproval() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext

        val email = requireNotNull(resolvePhoneAction(context, "compose email")?.first)
        assertEquals(Intent.ACTION_SENDTO, email.intent.action)
        assertEquals("mailto", email.intent.data?.scheme)

        val dial = requireNotNull(resolvePhoneAction(context, "call +1 555 010 1234")?.first)
        assertEquals(Intent.ACTION_DIAL, dial.intent.action)
        assertEquals("tel", dial.intent.data?.scheme)

        val whatsapp = resolvePhoneAction(context, "draft whatsapp Please review my application.")
        if (context.packageManager.getLaunchIntentForPackage("com.whatsapp") != null) {
            val draft = requireNotNull(whatsapp?.first)
            assertEquals(Intent.ACTION_SEND, draft.intent.action)
            assertEquals("com.whatsapp", draft.intent.getPackage())
            assertEquals("Please review my application.", draft.intent.getStringExtra(Intent.EXTRA_TEXT))
        } else {
            assertEquals("WhatsApp is not available on this device.", whatsapp?.second)
        }
    }

    @Test
    fun allTwentyOneSpecialistsHaveUniqueIdsActionsAndOperatingRules() {
        val sections = JarvisSections.all
        assertEquals("JARVIS must expose exactly 21 specialist sections", 21, sections.size)
        assertEquals("Every section ID must be unique", sections.size, sections.map { it.id }.toSet().size)
        assertEquals("All 14 non-foundation areas must be active AI specialist workspaces", 14, sections.count { it.status == SectionStatus.AI_WORKSPACE })

        sections.forEach { section ->
            assertTrue("Missing actions for ${section.id}", JarvisSections.actions(section.id).size >= 3)
            assertTrue(
                "Missing specialist operating rules for ${section.id}",
                JarvisSections.systemInstruction(section.id).isNotBlank()
            )
            assertEquals(section, JarvisSections.find(section.id))
        }
    }

    @Test
    fun backgroundTasksDetectConcreteResearchUrlsSafely() {
        assertEquals(
            "https://example.com/reports/food-safety?q=2026",
            JarvisTaskWorker.extractResearchUrl(
                "Research this source: https://example.com/reports/food-safety?q=2026, then summarize it."
            )
        )
        assertEquals(
            "http://example.org/page",
            JarvisTaskWorker.extractResearchUrl("Open http://example.org/page.")
        )
        assertNull(JarvisTaskWorker.extractResearchUrl("Research food safety regulations without a link."))
        assertNull(JarvisTaskWorker.extractResearchUrl("Read ftp://example.com/private.txt"))
        assertNull(JarvisTaskWorker.extractResearchUrl("Open https://user:password@example.com/private"))
    }

    private fun assertNotNullAndGet(value: String?): String {
        assertNotNull("Encrypted ciphertext should exist after save", value)
        return requireNotNull(value)
    }
}
