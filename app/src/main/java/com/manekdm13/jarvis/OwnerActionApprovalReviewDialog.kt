package com.manekdm13.jarvis

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.unit.dp

@Composable
internal fun OwnerActionApprovalReviewDialog(
    toolName: String,
    canonicalInput: String,
    isExecuting: Boolean,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    // A changed action starts a new review; prior scroll position cannot authorize it.
    key(toolName, canonicalInput) {
        val scrollState = rememberScrollState()
        var reviewLayoutMeasured by remember { mutableStateOf(false) }
        val inputFullyReviewed by remember(scrollState, reviewLayoutMeasured) {
            derivedStateOf {
                reviewLayoutMeasured &&
                    (scrollState.maxValue == 0 || scrollState.value >= scrollState.maxValue)
            }
        }

        AlertDialog(
            onDismissRequest = { if (!isExecuting) onDismiss() },
            title = { Text("Review exact JARVIS action") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(max = 320.dp)
                            .verticalScroll(scrollState)
                            .onGloballyPositioned { reviewLayoutMeasured = true },
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text("Tool: $toolName", style = MaterialTheme.typography.titleMedium)
                        Text("Exact input:", style = MaterialTheme.typography.labelLarge)
                        Text(canonicalInput, style = MaterialTheme.typography.bodySmall)
                        Text("End of exact input", style = MaterialTheme.typography.labelMedium)
                    }
                    if (!inputFullyReviewed) {
                        Text(
                            "Scroll to the end of the exact input to enable approval.",
                            style = MaterialTheme.typography.bodySmall,
                        )
                    } else {
                        Text(
                            "The complete exact input is visible for review.",
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                    Text(
                        "This signature expires in two minutes and authorizes this tool and input only. Android biometrics are required."
                    )
                    if (isExecuting) Text("Waiting for biometric confirmation or Worker verification…")
                }
            },
            confirmButton = {
                Button(
                    enabled = !isExecuting && inputFullyReviewed,
                    onClick = onConfirm,
                ) {
                    Text(if (isExecuting) "Authenticating…" else "Confirm & authenticate")
                }
            },
            dismissButton = {
                OutlinedButton(
                    enabled = !isExecuting,
                    onClick = onDismiss,
                ) { Text("Deny") }
            },
        )
    }
}
