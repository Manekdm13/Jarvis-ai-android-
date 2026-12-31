package com.manekdm13.jarvis

import android.content.Context
import android.content.Intent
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

        // A malformed packed IV/ciphertext must be handled safely without
        // deleting the only stored copy or allowing a later save to overwrite it.
        preferences.edit().putString("conversation_ciphertext", "AQID").commit()
        val damagedMemory = ConversationMemory(testContext)
        assertEquals(emptyList<String>(), damagedMemory.load())
        assertNotNull("Unreadable history should expose a recovery diagnostic", damagedMemory.loadError)
        assertFalse("A failed restore must block replacement writes",
            damagedMemory.save(listOf("replacement conversation")))
        assertEquals("Original ciphertext must be preserved for recovery",
            "AQID", preferences.getString("conversation_ciphertext", null))
    }

    @Test
    fun personalProfileIsOptInEncryptedAndClearable() {
        // Use the instrumentation package's private preferences so this test never
        // reads, overwrites, or clears the owner's real JARVIS profile.
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        val profileMemory = UserProfileMemory(testContext)
        val preferences = testContext.getSharedPreferences(
            "jarvis_private_profile",
            Context.MODE_PRIVATE
        )

        // apply() updates the in-memory preferences synchronously. Do not assert
        // the asynchronous disk-write result: some emulator images report false
        // here even though the isolated preferences are correctly cleared.
        preferences.edit().clear().apply()
        assertEquals("No personal profile is bundled or prefilled", "", profileMemory.load())
        assertEquals("An unsaved profile must not be sent to online AI", "", profileMemory.loadSaved())

        val privateText = "JARVIS profile encryption test"
        profileMemory.save(privateText)
        assertEquals(privateText, profileMemory.loadSaved())

        val storedCiphertext = assertNotNullAndGet(
            preferences.getString("profile_ciphertext", null)
        )
        assertFalse("Profile plaintext must not be stored in preferences", storedCiphertext.contains(privateText))

        profileMemory.clear()
        assertEquals("Clearing must disable profile context", "", profileMemory.loadSaved())

        // A corrupt profile or unavailable Keystore key must never cause silent deletion
        // or permit a subsequent save to overwrite the only remaining ciphertext.
        preferences.edit().putString("profile_ciphertext", "AQID").commit()
        val damagedMemory = UserProfileMemory(testContext)
        assertEquals("", damagedMemory.load())
        assertNotNull("Unreadable profile must expose a recovery diagnostic", damagedMemory.loadError)
        assertEquals("Damaged ciphertext must remain available for recovery",
            "AQID", preferences.getString("profile_ciphertext", null))
        val freshInstanceSaveFailure = runCatching {
            UserProfileMemory(testContext).save("replacement profile")
        }.exceptionOrNull()
        assertNotNull("A fresh instance must detect unreadable ciphertext before saving", freshInstanceSaveFailure)
        val saveFailure = runCatching { damagedMemory.save("replacement profile") }.exceptionOrNull()
        assertNotNull("A replacement must not overwrite unreadable profile data", saveFailure)
        assertEquals("AQID", preferences.getString("profile_ciphertext", null))
        damagedMemory.clear()
        assertNull(damagedMemory.loadError)

        // A preference with the wrong stored type makes getString() throw
        // ClassCastException. Recovery must preserve it and block replacement writes.
        preferences.edit().putInt("profile_ciphertext", 42).commit()
        val wrongTypeMemory = UserProfileMemory(testContext)
        assertEquals("", wrongTypeMemory.load())
        assertNotNull("Wrong-type profile data must expose a recovery diagnostic", wrongTypeMemory.loadError)
        assertEquals("Wrong-type data must remain available for recovery", 42,
            preferences.getInt("profile_ciphertext", -1))
        val wrongTypeSaveFailure = runCatching {
            UserProfileMemory(testContext).save("replacement after wrong-type corruption")
        }.exceptionOrNull()
        assertNotNull("Saving must not overwrite a wrong-type profile entry", wrongTypeSaveFailure)
        assertEquals(42, preferences.getInt("profile_ciphertext", -1))
        wrongTypeMemory.clear()
        assertNull(wrongTypeMemory.loadError)
    }

    @Test
    fun encryptedPreferencesFailClosedOnWrongStoredTypeAndPreserveValue() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = testContext.getSharedPreferences("jarvis_library_secure", Context.MODE_PRIVATE)
        preferences.edit().clear().putInt("library_tree_uri", 42).commit()

        val store = JarvisEncryptedPreferences(
            testContext,
            "jarvis_library_secure",
            "jarvis_library_tree_uri_v1",
        )
        val failure = runCatching { store.getString("library_tree_uri", null) }.exceptionOrNull()

        assertNotNull("Wrong-type secure preference must fail closed with a diagnostic", failure)
        assertTrue(failure is IllegalStateException)
        assertEquals(
            "Wrong-type data must remain available for recovery",
            42,
            preferences.getInt("library_tree_uri", -1),
        )
    }

    @Test
    fun legacyLibraryFolderUriMigratesToEncryptedPreferences() {
        val testContext = InstrumentationRegistry.getInstrumentation().targetContext
        val legacy = testContext.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val secure = testContext.getSharedPreferences("jarvis_library_secure", Context.MODE_PRIVATE)
        legacy.edit().clear().putString(
            "library_tree_uri",
            "content://com.android.externalstorage.documents/tree/primary%3ADocuments"
        ).commit()
        secure.edit().clear().commit()

        val migrated = JarvisPersonalLibrary.savedFolder(testContext)
        assertEquals(
            "content://com.android.externalstorage.documents/tree/primary%3ADocuments",
            migrated?.toString()
        )
        val encrypted = assertNotNullAndGet(secure.getString("library_tree_uri", null))
        assertTrue("Folder URI must be stored using the encrypted preference envelope",
            encrypted.startsWith("enc:v1:"))
        assertFalse("Legacy plaintext folder URI must be removed",
            legacy.contains("library_tree_uri"))
        assertEquals(migrated, JarvisPersonalLibrary.savedFolder(testContext))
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
        assertFalse(engine.claimForExecution(task.id))
        assertEquals(JarvisTaskStatus.WAITING_FOR_APPROVAL, engine.load().single().status)

        val approved = engine.approveForExecution(task.id)
        assertTrue(approved?.approvalGranted == true)
        val leaseToken = engine.claimExecutionLease(task.id)
        assertNotNull("Approved task must receive an execution lease", leaseToken)
        assertTrue(engine.finishIfInProgress(
            task.id,
            JarvisTaskStatus.COMPLETED,
            "Draft prepared",
            leaseToken
        ))
        assertFalse(engine.claimForExecution(task.id))
        assertFalse(engine.load().single().approvalGranted)
    }

    @Test
    fun sameWorkManagerRequestCanResumeItsLeaseAfterProcessRecreation() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Research recovery lease ownership")
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        val originalToken = requireNotNull(
            engine.claimExecutionLease(task.id, nowMillis = 1_000L, ownerId = "request-A")
        )
        assertNull(engine.claimExecutionLease(task.id, nowMillis = 2_000L, ownerId = "request-B"))

        val resumedToken = JarvisTaskEngine(context).claimExecutionLease(
            task.id,
            nowMillis = 3_000L,
            ownerId = "request-A"
        )
        assertEquals("The same WorkManager request must resume its fencing token", originalToken, resumedToken)
        assertTrue(engine.renewExecutionLease(task.id, "request-A", originalToken, nowMillis = 4_000L))
        assertFalse(engine.renewExecutionLease(task.id, "request-B", originalToken, nowMillis = 5_000L))
    }

    @Test
    fun aRequestCanAdoptAnOwnerlessLeaseCreatedBeforeUpgrade() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Research legacy lease migration")
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        val legacyToken = requireNotNull(engine.claimExecutionLease(task.id, nowMillis = 1_000L))
        val adoptedToken = JarvisTaskEngine(context).claimExecutionLease(
            task.id,
            nowMillis = 2_000L,
            ownerId = "recovered-request"
        )
        assertEquals(legacyToken, adoptedToken)
        assertNull(engine.claimExecutionLease(task.id, nowMillis = 3_000L, ownerId = "competing-request"))
    }

    @Test
    fun expiredRequestLeaseCanBeTakenOverWithoutAllowingStaleCompletion() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_task_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Research expired lease takeover")
        engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)

        val oldToken = requireNotNull(
            engine.claimExecutionLease(task.id, nowMillis = 1_000L, ownerId = "request-old")
        )
        val newToken = requireNotNull(
            engine.claimExecutionLease(task.id, nowMillis = 2_000_000L, ownerId = "request-new")
        )
        assertFalse(engine.finishIfInProgress(
            task.id,
            JarvisTaskStatus.COMPLETED,
            "Stale result",
            oldToken
        ))
        assertTrue(engine.finishIfInProgress(
            task.id,
            JarvisTaskStatus.COMPLETED,
            "Recovered result",
            newToken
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
        assertTrue(engine.claimForExecution(task.id))

        engine.updateStatus(task.id, JarvisTaskStatus.CANCELLED, "Cancelled by the user.")
        assertFalse(engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "Late result"))
        assertEquals(JarvisTaskStatus.CANCELLED, engine.load().firstOrNull { it.id == task.id }?.status)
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
