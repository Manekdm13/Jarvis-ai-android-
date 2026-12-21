package com.manekdm13.jarvis

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.unit.dp

@Composable
internal fun OwnerActionApprovalReviewDialog(
    toolName: String,
    canonicalInput: String,
    isExecuting: Boolean,
    onConfirm: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("Review exact JARVIS action") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text("Tool: $toolName")
                Text("Exact input:")
                Text(canonicalInput)
                Text("End of exact input")
                Text("This signature expires in two minutes and authorizes this tool and input only. Android biometrics are required.")
            }
        },
        confirmButton = {
            Button(enabled = !isExecuting, onClick = onConfirm) {
                Text(if (isExecuting) "Authenticating…" else "Confirm & authenticate")
            }
        },
        dismissButton = {
            OutlinedButton(onClick = onDismiss) { Text("Deny") }
        },
    )
}
