package com.manekdm13.jarvis

import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performScrollTo
import org.junit.Rule
import org.junit.Test

class OwnerActionApprovalReviewDialogTest {
    @get:Rule
    val composeRule = createComposeRule()

    @Test
    fun longOwnerApprovalCannotBeConfirmedUntilTheExactInputHasBeenReviewed() {
        val longInput = buildString {
            append("{\n")
            repeat(450) { append("\"field-$it\":\"review-value-$it\",\n") }
            append("\"final_marker\":\"END-OF-EXACT-INPUT\"\n}")
        }
        composeRule.setContent {
            OwnerActionApprovalReviewDialog(
                toolName = "marketplace.peopleperhour.proposals.submit",
                canonicalInput = longInput,
                isExecuting = false,
                onConfirm = {},
                onDismiss = {},
            )
        }
        composeRule.waitForIdle()

        composeRule.onNodeWithText("Confirm & authenticate").assertIsNotEnabled()
        composeRule.onNodeWithText("End of exact input").performScrollTo()
        composeRule.waitForIdle()
        composeRule.onNodeWithText("Confirm & authenticate").assertIsEnabled()
    }

    @Test
    fun shortOwnerApprovalCanBeConfirmedAfterTheDialogHasBeenMeasured() {
        composeRule.setContent {
            OwnerActionApprovalReviewDialog(
                toolName = "marketplace.peopleperhour.proposals.submit",
                canonicalInput = "{\"project_id\":123}",
                isExecuting = false,
                onConfirm = {},
                onDismiss = {},
            )
        }
        composeRule.waitForIdle()
        composeRule.onNodeWithText("Confirm & authenticate").assertIsEnabled()
    }
}
