package com.manekdm13.jarvis

import android.content.Context
import androidx.work.BackoffPolicy
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.Data
import androidx.work.ExistingWorkPolicy
import androidx.work.NetworkType
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.job
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/**
 * Resumable, network-constrained task worker.
 * WorkManager persists the request; only an opaque task ID is placed in WorkManager
 * input data. The task goal and result stay in the Keystore-encrypted task ledger.
 *
 * Executes safe registered Brain tools in the background and accepts completion only
 * when the requested tool work returns a verifiable success. Consequential external
 * actions remain blocked until a dedicated action adapter and exact approval exist.
 */
internal class JarvisTaskWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        // Bind each synchronous gateway socket to this exact WorkManager run.
        // Cancelling this Worker must interrupt its blocked network read.
        val workerJob = currentCoroutineContext().job

        // Load the durable ledger before the Offline-only fast path so a worker
        // starting without an Activity can pause stale work and revoke its approval.
        val taskId = inputData.getString(KEY_TASK_ID) ?: return@withContext Result.failure()
        val engine = JarvisTaskEngine(applicationContext)
        val tasks = engine.load()
        engine.loadError?.let { ledgerError ->
            android.util.Log.e("JarvisTaskWorker", "Refusing to execute task because ledger could not be read: $ledgerError")
            return@withContext Result.failure()
        }
        if (!JarvisAiModePreferences.allowsNetwork(applicationContext)) {
            return@withContext runCatching {
                engine.pauseInProgressForOffline()
                Result.success()
            }.getOrElse { error ->
                android.util.Log.e("JarvisTaskWorker", "Offline-only worker startup could not pause the durable task ledger.", error)
                Result.failure()
            }
        }
        AiGatewayClient.configure(applicationContext)
        val task = tasks.firstOrNull { it.id == taskId } ?: return@withContext Result.failure()

        if (task.status == JarvisTaskStatus.WAITING_FOR_APPROVAL ||
            task.status == JarvisTaskStatus.CANCELLED ||
            task.status == JarvisTaskStatus.COMPLETED
        ) return@withContext Result.success()

        // Claim with a unique fencing token so expired workers cannot mutate a newer run.
        val leaseToken = engine.claimExecutionLease(taskId, ownerId = id.toString())
        if (leaseToken == null) {
            val latestTasks = engine.load()
            engine.loadError?.let { ledgerError ->
                android.util.Log.e("JarvisTaskWorker", "Task claim was blocked because the ledger became unreadable: $ledgerError")
                return@withContext Result.failure()
            }
            val latest = latestTasks.firstOrNull { it.id == taskId }
            if (latest?.status == JarvisTaskStatus.WAITING_FOR_APPROVAL) {
                publishConversationEvent(taskId, latest.title, TaskConversationEventStore.Kind.WAITING_FOR_APPROVAL,
                    "This task needs your approval before I can continue. Please review the pending approval in JARVIS.")
            }
            return@withContext if (latest?.status == JarvisTaskStatus.IN_PROGRESS) Result.retry()
            else Result.success()
        }
        interruptionResult(engine, taskId, leaseToken)?.let { return@withContext it }
        val settings = applicationContext.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val gatewayUrl = settings.getString("ai_gateway_url", null).orEmpty()
        if (gatewayUrl.isBlank()) {
            interruptionResult(engine, taskId, leaseToken)?.let { return@withContext it }
            engine.finishIfInProgress(taskId, JarvisTaskStatus.FAILED, "Configure the AI gateway URL.", leaseToken)
            return@withContext Result.failure()
        }

        publishConversationEvent(taskId, task.title, TaskConversationEventStore.Kind.STARTED,
            "I’ve started working on this in the background.")
        setProgress(Data.Builder()
            .putString(KEY_TASK_ID, taskId)
            .putString(KEY_STATUS, "Working in the background")
            .build())

        val leaseHeartbeat = launch(Dispatchers.IO) {
            while (isActive) {
                delay(LEASE_HEARTBEAT_INTERVAL_MILLIS)
                if (!engine.renewExecutionLease(taskId, id.toString(), leaseToken)) {
                    this@withContext.cancel(CancellationException("JARVIS task execution lease was lost."))
                    return@launch
                }
            }
        }

        try {
            val prompt = buildString {
                append("You are JARVIS executing a user-approved background task.\n")
                append("Task: ").append(task.title).append("\n")
                if (task.notes.isNotBlank()) append("Context: ").append(task.notes).append("\n")
                append(
                    """
                    This is an execution request, not a request to merely explain how the user could do the work.
                    Use JARVIS Brain's registered tools to perform safe, available work such as public research,
                    scholarship discovery, deterministic evaluation, food-science calculations, and paid-work
                    discovery. For a job-search or earning objective, use freelance.discover with Pakistan as
                    the default worker country unless the user specifies another country. Search broadly across
                    Google-indexed public listings and permitted public sources; do not limit discovery to one
                    marketplace. For promising listings, use read-only research to inspect the original source,
                    then use freelance.evaluate against JARVIS's registered tools and capabilities.assess for
                    missing integrations. Verify or explicitly mark unknown the client/source, task scope, budget,
                    deadline, Pakistan eligibility, payout route, and whether AI/automation is expressly allowed.
                    Prefer work JARVIS can demonstrate with its current tools; a possible future capability is
                    not proof that JARVIS can do the job today. If it can do the work, prepare a private draft or
                    deliverable with available tools and check it against the listing requirements. Use the
                    smallest useful tool sequence and rely only on returned tool results. Do not invent tools,
                    access, evidence, client credentials, or completed actions. Never bypass login controls,
                    CAPTCHA, anti-bot protections, platform restrictions, or identity checks. This worker may
                    research, analyze, compare, calculate, and prepare private drafts, but must not contact
                    clients, submit proposals or forms, accept contracts, submit final deliverables, publish,
                    delete, purchase, pay, create external accounts, or change external data. Those actions
                    require a separate authorized integration and fresh owner approval. If the goal needs an
                    unsupported action or capability, use capabilities.assess when available and report the
                    exact missing capability as BLOCKED. Do not describe a plan as execution. Distinguish
                    tool-confirmed results from model-generated suggestions and assumptions.
                    """.trimIndent()
                )
            }
            // If the task includes a concrete public URL, use the authenticated
            // read-only browser research route instead of merely asking the LLM
            // to reason from a link it has not opened.
            val researchGoal = buildString {
                append(task.title)
                if (task.notes.isNotBlank()) append("\nContext: ").append(task.notes)
            }
            val targetUrl = extractResearchUrl(researchGoal)
            if (JarvisTaskExecutionPolicy.requiresConsequentialAction(researchGoal)) {
                throw IllegalStateException(
                    JarvisTaskExecutionPolicy.blockedReason(
                        goal = researchGoal,
                        strategy = null,
                        missionCompleted = null,
                        missionTools = emptyList(),
                        capabilityGaps = emptyList()
                    )
                )
            }
            val requestStage = if (targetUrl != null) {
                "I found a research link. I'm opening it and gathering the requested information now."
            } else {
                "The task is prepared. I'm sending it to the AI gateway for research and reasoning now."
            }
            publishConversationEvent(taskId, task.title, TaskConversationEventStore.Kind.PROGRESS, requestStage)
            setProgress(Data.Builder()
                .putString(KEY_TASK_ID, taskId)
                .putString(KEY_STATUS, "Researching and reasoning")
                .build())

            interruptionResult(engine, taskId, leaseToken)?.let { return@withContext it }
            val result = if (targetUrl != null) {
                // A successful read-only browser response is itself the execution receipt.
                JarvisAiModePreferences.requireNetworkAllowed(applicationContext, "Background browser research")
                AiGatewayClient.runWebAgent(
                    gatewayUrl,
                    targetUrl,
                    researchGoal,
                    cancellationJob = workerJob
                )
            } else {
                JarvisAiModePreferences.requireNetworkAllowed(applicationContext, "Background AI task")
                val response = AiGatewayClient.chat(
                    gatewayUrl,
                    prompt,
                    "",
                    cancellationJob = workerJob
                )
                if (!JarvisTaskExecutionPolicy.isVerifiedCompletion(
                        goal = researchGoal,
                        strategy = response.strategy,
                        missionCompleted = response.missionCompleted,
                        missionTools = response.missionTools
                    )
                ) {
                    val reason = JarvisTaskExecutionPolicy.blockedReason(
                        goal = researchGoal,
                        strategy = response.strategy,
                        missionCompleted = response.missionCompleted,
                        missionTools = response.missionTools,
                        capabilityGaps = response.capabilityGaps
                    )
                    throw IllegalStateException(reason)
                }
                response.reply
            }

            interruptionResult(engine, taskId, leaseToken)?.let { return@withContext it }
            publishConversationEvent(taskId, task.title, TaskConversationEventStore.Kind.PROGRESS,
                "The response has arrived. I'm saving the findings and checking that the task can be marked complete.")
            setProgress(Data.Builder()
                .putString(KEY_TASK_ID, taskId)
                .putString(KEY_STATUS, "Saving task results")
                .build())

            val completed = engine.finishIfInProgress(taskId, JarvisTaskStatus.COMPLETED, result.take(MAX_STORED_RESULT_CHARS), leaseToken)
            if (completed) publishConversationEvent(taskId, task.title, TaskConversationEventStore.Kind.COMPLETED,
                "The background task is complete. Here are the findings:\n\n" + result.take(MAX_STORED_RESULT_CHARS))
            Result.success()
        } catch (cancelled: CancellationException) {
            when (JarvisWorkerInterruptionPolicy.resolve(
                isStopped = isStopped,
                offlineOnly = !JarvisAiModePreferences.allowsNetwork(applicationContext)
            )) {
                JarvisWorkerInterruptionDisposition.PAUSE_FOR_OFFLINE ->
                    engine.pauseInProgressForOffline()
                JarvisWorkerInterruptionDisposition.RELEASE_LEASE ->
                    engine.releaseExecutionLease(taskId, leaseToken)
                JarvisWorkerInterruptionDisposition.ACTIVE ->
                    engine.releaseExecutionLease(taskId, leaseToken)
            }
            throw cancelled
        } catch (error: Exception) {
            // Stop/mode transitions take precedence over ordinary retry/failure handling.
            interruptionResult(engine, taskId, leaseToken)?.let { return@withContext it }
            if (!JarvisTaskFailurePolicy.isRetryable(error)) {
                val diagnostic = JarvisTaskFailurePolicy.diagnostic(error)
                val failed = engine.finishIfInProgress(
                    taskId,
                    JarvisTaskStatus.FAILED,
                    diagnostic,
                    leaseToken
                )
                if (failed) {
                    publishConversationEvent(
                        taskId,
                        task.title,
                        TaskConversationEventStore.Kind.FAILED,
                        "I couldn’t complete the background task: $diagnostic"
                    )
                }
                Result.failure()
            } else if (runAttemptCount < MAX_RETRIES) {
                engine.releaseExecutionLease(taskId, leaseToken)
                Result.retry()
            } else {
                val diagnostic = JarvisTaskFailurePolicy.diagnostic(error)
                val failed = engine.finishIfInProgress(
                    taskId,
                    JarvisTaskStatus.FAILED,
                    diagnostic,
                    leaseToken
                )
                if (failed) {
                    publishConversationEvent(
                        taskId,
                        task.title,
                        TaskConversationEventStore.Kind.FAILED,
                        "I couldn’t complete the background task after the retry limit: $diagnostic"
                    )
                }
                Result.failure()
            }
        } finally {
            // Do not let a final heartbeat race the result/lease transition.
            withContext(NonCancellable) { leaseHeartbeat.cancelAndJoin() }
        }
    }


    /**
     * Centralize interruption handling at every Worker checkpoint. Offline-only
     * pauses the ledger and revokes approval; an online scheduler stop releases
     * this lease and retries the durable WorkManager request.
     */
    private fun interruptionResult(
        engine: JarvisTaskEngine,
        taskId: String,
        leaseToken: String
    ): Result? = when (
        JarvisWorkerInterruptionPolicy.resolve(
            isStopped = isStopped,
            offlineOnly = !JarvisAiModePreferences.allowsNetwork(applicationContext)
        )
    ) {
        JarvisWorkerInterruptionDisposition.ACTIVE -> null
        JarvisWorkerInterruptionDisposition.RELEASE_LEASE -> {
            engine.releaseExecutionLease(taskId, leaseToken)
            Result.retry()
        }
        JarvisWorkerInterruptionDisposition.PAUSE_FOR_OFFLINE -> {
            engine.pauseInProgressForOffline()
            Result.success()
        }
    }

    private fun publishConversationEvent(
        taskId: String,
        taskTitle: String,
        kind: TaskConversationEventStore.Kind,
        message: String
    ) {
        runCatching {
            val event = TaskConversationEventStore(applicationContext).append(taskId, taskTitle, kind, message)
            applicationContext.sendBroadcast(
                android.content.Intent(ACTION_TASK_EVENT_AVAILABLE)
                    .setPackage(applicationContext.packageName)
                    .putExtra(EXTRA_TASK_EVENT_ID, event.id)
            )
        }.onFailure { error ->
            android.util.Log.e("JarvisTaskWorker", "Could not publish durable conversation event.", error)
        }
    }

    companion object {
        const val ACTION_TASK_EVENT_AVAILABLE = "com.manekdm13.jarvis.task.EVENT_AVAILABLE"
        const val EXTRA_TASK_EVENT_ID = "task_event_id"
        internal fun extractResearchUrl(text: String): String? {
            val candidate = Regex("""https?://[^\s<>"']+""", RegexOption.IGNORE_CASE)
                .find(text)?.value
                ?.trimEnd('.', ',', ';', ')', ']', '}')
                ?: return null
            // A supplied but unsafe URL must fail the task rather than silently
            // falling back to chat and implying the page was actually opened.
            return JarvisNetworkUrlPolicy.requireHttpsTargetUrl(candidate)
        }

        const val KEY_TASK_ID = "jarvis_task_id"
        const val KEY_STATUS = "jarvis_task_status"
        private const val MAX_RETRIES = 2
        private const val LEASE_HEARTBEAT_INTERVAL_MILLIS = 60_000L
        private const val MAX_STORED_RESULT_CHARS = 6000
    }
}

/** WorkManager unique work prevents duplicate runs and survives process death/reboot. */
internal object JarvisTaskScheduler {
    fun enqueue(context: Context, taskId: String) {
        require(taskId.isNotBlank()) { "Task ID cannot be blank." }
        JarvisAiModePreferences.requireNetworkAllowed(context, "Background AI tasks")
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()
        val request = OneTimeWorkRequestBuilder<JarvisTaskWorker>()
            .setInputData(Data.Builder().putString(JarvisTaskWorker.KEY_TASK_ID, taskId).build())
            .setConstraints(constraints)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .addTag(TAG)
            .build()
        enqueueWithNetworkAdmission(context) {
            enqueueUnique(WorkManager.getInstance(context.applicationContext), taskId, request)
        }
    }

    /**
     * Serialize WorkManager's short enqueue side effect with Offline-only preference
     * commits. A check performed before building the request is not sufficient:
     * the mode could change before WorkManager accepts it.
     */
    internal fun enqueueWithNetworkAdmission(context: Context, enqueue: () -> Unit) {
        JarvisAiModePreferences.withNetworkAllowed(context, "Background AI tasks", enqueue)
    }

    /** Shared enqueue policy so instrumentation can verify the real unique-work path. */
    internal fun enqueueUnique(workManager: WorkManager, taskId: String, request: androidx.work.OneTimeWorkRequest) {
        require(taskId.isNotBlank()) { "Task ID cannot be blank." }
        workManager.enqueueUniqueWork(uniqueWorkName(taskId), ExistingWorkPolicy.KEEP, request)
    }

    internal fun uniqueWorkName(taskId: String): String = "jarvis-task-$taskId"

    fun cancel(context: Context, taskId: String) {
        WorkManager.getInstance(context.applicationContext)
            .cancelUniqueWork(uniqueWorkName(taskId))
    }

    fun cancelAll(context: Context) {
        WorkManager.getInstance(context.applicationContext).cancelAllWorkByTag(TAG)
    }

    /**
     * Offline-only is a pause boundary, not a queued-resume mode. Cancel all
     * network workers and return in-progress entries to Planned, clearing their
     * one-time approval and execution lease. The user must review/start them again.
     */
    fun pauseAllForOffline(context: Context, engine: JarvisTaskEngine): List<String> {
        check(JarvisAiModePreferences.isOfflineOnly(context)) {
            "Background work may only be paused through this method in Offline-only mode."
        }
        cancelAll(context)
        return engine.pauseInProgressForOffline()
    }

    private const val TAG = "jarvis-background-task"
}

/** Re-enqueues persisted in-progress tasks after startup using WorkManager's durable unique-work queue. */
internal fun recoverInterruptedTasks(
    context: Context,
    engine: JarvisTaskEngine,
    enqueueTask: (String) -> Unit = { taskId -> JarvisTaskScheduler.enqueue(context, taskId) }
): List<String> {
    if (!JarvisAiModePreferences.allowsNetwork(context)) {
        // The single shared pause operation cancels WorkManager and clears the
        // approval/lease state atomically in the encrypted task ledger.
        return JarvisTaskScheduler.pauseAllForOffline(context, engine)
    }
    val tasks = engine.load()
    check(engine.loadError == null) {
        engine.loadError ?: "Task ledger is unavailable; refusing to schedule recovery from incomplete data."
    }
    val interrupted = tasks.filter { it.status == JarvisTaskStatus.IN_PROGRESS }
    interrupted.forEach { task -> enqueueTask(task.id) }
    return interrupted.map { it.id }
}


internal enum class JarvisWorkerInterruptionDisposition {
    ACTIVE,
    RELEASE_LEASE,
    PAUSE_FOR_OFFLINE
}

/** Separates WorkManager stop events from the owner's explicit Offline-only transition. */
internal object JarvisWorkerInterruptionPolicy {
    fun resolve(
        isStopped: Boolean,
        offlineOnly: Boolean
    ): JarvisWorkerInterruptionDisposition = when {
        offlineOnly -> JarvisWorkerInterruptionDisposition.PAUSE_FOR_OFFLINE
        isStopped -> JarvisWorkerInterruptionDisposition.RELEASE_LEASE
        else -> JarvisWorkerInterruptionDisposition.ACTIVE
    }
}
