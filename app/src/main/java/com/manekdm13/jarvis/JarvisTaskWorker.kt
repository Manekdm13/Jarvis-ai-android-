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
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.util.concurrent.Executors
import kotlinx.coroutines.withContext

/**
 * Resumable, network-constrained task worker.
 * WorkManager persists the request; only an opaque task ID is placed in WorkManager
 * input data. The task goal and result stay in the Keystore-encrypted task ledger.
 *
 * This worker performs research synthesis, planning and drafting only. It does not
 * send messages, publish, delete, purchase, call, or control other apps.
 */
internal class JarvisTaskWorker(
    appContext: Context,
    params: WorkerParameters
) : CoroutineWorker(appContext, params) {

    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val taskId = inputData.getString(KEY_TASK_ID) ?: return@withContext Result.failure()
        val engine = JarvisTaskEngine(applicationContext)
        val tasks = engine.load()
        engine.loadError?.let { ledgerError ->
            android.util.Log.e("JarvisTaskWorker", "Refusing to execute task because ledger could not be read: $ledgerError")
            return@withContext Result.failure()
        }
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
        if (isStopped) {
            engine.releaseExecutionLease(taskId, leaseToken)
            return@withContext Result.retry()
        }
        val settings = applicationContext.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val gatewayUrl = settings.getString("ai_gateway_url", null).orEmpty()
        if (gatewayUrl.isBlank()) {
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
                    Produce a useful, evidence-aware result for this task. This execution scope is
                    limited to research synthesis, reasoning, planning and drafting. Do not send
                    messages, submit forms, publish posts, delete data, purchase items, place calls,
                    change settings, or claim to have changed any external system. If the goal
                    requests one of those actions, prepare a draft/checklist and clearly state that
                    the actual action requires a separate connected tool and fresh approval.
                    Distinguish verified facts from assumptions and report missing access honestly.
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

            val result = if (targetUrl != null) {
                runRegisteredBrowserResearch(gatewayUrl, targetUrl, researchGoal, taskId)
            } else {
                AiGatewayClient.reply(gatewayUrl, prompt, "")
            }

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
            engine.releaseExecutionLease(taskId, leaseToken)
            throw cancelled
        } catch (error: Exception) {
            if (!JarvisTaskFailurePolicy.isRetryable(error)) {
                val failed = engine.finishIfInProgress(
                    taskId,
                    JarvisTaskStatus.FAILED,
                    JarvisTaskFailurePolicy.diagnostic(error),
                    leaseToken
                )
                if (failed) publishConversationEvent(taskId, task.title, TaskConversationEventStore.Kind.FAILED,
                    "I couldn’t complete the background task: " + JarvisTaskFailurePolicy.diagnostic(error))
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
                if (failed) publishConversationEvent(taskId, task.title, TaskConversationEventStore.Kind.FAILED,
                    "I couldn’t complete the background task after the retry limit: $diagnostic")
                Result.failure()
            }
        } finally {
            leaseHeartbeat.cancel()
        }
    }


    /**
     * Execute browser research through the shared typed registry instead of calling
     * the provider directly. The worker reaches this path only after the durable task
     * ledger has allowed execution; public read-only research needs no consequential
     * action approval, while the registry still enforces mission/tool scope and limits.
     */
    private fun runRegisteredBrowserResearch(
        gatewayUrl: String,
        targetUrl: String,
        goal: String,
        taskId: String
    ): String {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(
                approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
                executor = executor
            )
            registry.register(
                JarvisToolDefinition(
                    id = "browser.open",
                    description = "Open a public web page and extract relevant information.",
                    actionKind = JarvisAgentActionKind.PUBLIC_RESEARCH,
                    inputSchema = mapOf(
                        "url" to JarvisToolValueType.STRING,
                        "goal" to JarvisToolValueType.STRING
                    ),
                    requiredFields = setOf("url", "goal"),
                    timeoutMillis = 120_000,
                    maxCallsPerWindow = 8,
                    rateLimitWindowMillis = 60_000
                ) { input ->
                    val url = input.getString("url")
                    val requestedGoal = input.getString("goal")
                    val answer = AiGatewayClient.runWebAgent(gatewayUrl, url, requestedGoal)
                    JarvisToolExecution(
                        output = JSONObject().put("answer", answer),
                        source = url
                    )
                }
            )

            val now = System.currentTimeMillis()
            val invocation = JarvisToolInvocation(
                mission = JarvisAgentMissionScope(
                    missionId = "background-task-$taskId",
                    approved = true,
                    allowedToolIds = setOf("browser.open"),
                    expiresAtMillis = now + 180_000L
                ),
                taskId = taskId,
                idempotencyKey = "browser-open-$taskId",
                actionFingerprint = "",
                nowMillis = now
            )
            val result = registry.invoke(
                toolId = "browser.open",
                input = JSONObject().put("url", targetUrl).put("goal", goal),
                invocation = invocation
            )
            if (!result.ok) {
                throw IllegalStateException(result.error ?: "Registered browser research failed.")
            }
            return result.output?.optString("answer")?.takeIf { it.isNotBlank() }
                ?: throw IllegalStateException("Registered browser research returned no answer.")
        } finally {
            executor.shutdownNow()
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
            return runCatching { java.net.URI(candidate) }.getOrNull()
                ?.takeIf {
                    (it.scheme.equals("https", true) || it.scheme.equals("http", true)) &&
                        !it.host.isNullOrBlank() && it.userInfo == null
                }?.toASCIIString()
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
        val constraints = Constraints.Builder()
            .setRequiredNetworkType(NetworkType.CONNECTED)
            .build()
        val request = OneTimeWorkRequestBuilder<JarvisTaskWorker>()
            .setInputData(Data.Builder().putString(JarvisTaskWorker.KEY_TASK_ID, taskId).build())
            .setConstraints(constraints)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 30, TimeUnit.SECONDS)
            .addTag(TAG)
            .build()
        enqueueUnique(WorkManager.getInstance(context.applicationContext), taskId, request)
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

    private const val TAG = "jarvis-background-task"
}

/** Re-enqueues persisted in-progress tasks after startup using WorkManager's durable unique-work queue. */
internal fun recoverInterruptedTasks(
    context: Context,
    engine: JarvisTaskEngine,
    enqueueTask: (String) -> Unit = { taskId -> JarvisTaskScheduler.enqueue(context, taskId) }
): List<String> {
    val tasks = engine.load()
    check(engine.loadError == null) {
        engine.loadError ?: "Task ledger is unavailable; refusing to schedule recovery from incomplete data."
    }
    val interrupted = tasks.filter { it.status == JarvisTaskStatus.IN_PROGRESS }
    interrupted.forEach { task -> enqueueTask(task.id) }
    return interrupted.map { it.id }
}
