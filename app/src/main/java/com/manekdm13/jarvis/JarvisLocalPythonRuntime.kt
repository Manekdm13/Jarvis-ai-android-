package com.manekdm13.jarvis

import android.content.Context
import android.os.Looper
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONObject
import java.nio.charset.StandardCharsets
import java.util.UUID

/**
 * In-process bridge to trusted, APK-bundled Python code.
 *
 * This is an interface boundary, not a sandbox: Chaquopy executes in the app
 * process with the app UID, and Python can interoperate with Java. The current
 * first-party module exposes only bounded health/calculation operations and
 * does not receive Android Context or owner-approval objects. Never pass
 * user-supplied/generated Python code or load modules from writable storage.
 * Python must not be treated as an isolation boundary for privileged work.
 *
 * Callers must use a background thread. Kotlin owns the supported phone-action
 * and approval flows, but this convention does not sandbox malicious Python.
 */
internal class JarvisLocalPythonRuntime(context: Context) {
    private val appContext = context.applicationContext

    fun healthCheck(): JSONObject = invoke("health", JSONObject())

    fun calculate(expression: String): JSONObject =
        invoke("calculate", JSONObject().put("expression", expression))

    private fun invoke(operation: String, arguments: JSONObject): JSONObject {
        check(Looper.myLooper() != Looper.getMainLooper()) {
            "Embedded Python must never run on Android's main thread."
        }
        require(operation in ALLOWED_OPERATIONS) { "Local Python operation is not allowlisted." }
        val requestId = UUID.randomUUID().toString()
        val request = JSONObject()
            .put("schema_version", SCHEMA_VERSION)
            .put("request_id", requestId)
            .put("operation", operation)
            .put("arguments", arguments)
            .toString()
        require(request.toByteArray(StandardCharsets.UTF_8).size <= MAX_REQUEST_BYTES) {
            "Local Python request exceeds the size limit."
        }

        return synchronized(RUNTIME_LOCK) {
            if (!Python.isStarted()) {
                Python.start(AndroidPlatform(appContext))
            }
            val raw = Python.getInstance()
                .getModule(MODULE_NAME)
                .callAttr("handle_json", request)
                ?.toString()
                ?: throw IllegalStateException("Embedded Python returned no response.")
            require(raw.toByteArray(StandardCharsets.UTF_8).size <= MAX_RESPONSE_BYTES) {
                "Local Python response exceeds the size limit."
            }
            val response = JSONObject(raw)
            require(response.optInt("schema_version", -1) == SCHEMA_VERSION) {
                "Embedded Python returned an unsupported response schema."
            }
            require(response.optString("request_id") == requestId) {
                "Embedded Python response did not match the request ID."
            }
            if (!response.optBoolean("ok", false)) {
                throw IllegalArgumentException(
                    response.optString("error").ifBlank { "Local Python rejected the request." }
                )
            }
            require(response.optJSONObject("result") != null) {
                "Embedded Python returned an invalid result object."
            }
            response.getJSONObject("result")
        }
    }

    companion object {
        private const val MODULE_NAME = "jarvis_local_runtime"
        private const val SCHEMA_VERSION = 1
        private const val MAX_REQUEST_BYTES = 16_384
        private const val MAX_RESPONSE_BYTES = 16_384
        private val ALLOWED_OPERATIONS = setOf("health", "calculate")
        private val RUNTIME_LOCK = Any()
    }
}
