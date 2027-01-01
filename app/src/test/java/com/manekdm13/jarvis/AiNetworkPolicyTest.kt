package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AiNetworkPolicyTest {
    @Test fun offlineOnlyBlocksAllGatewayAiTraffic() {
        assertFalse(AiNetworkPolicy.isOnlineAiAllowed("OFFLINE_ONLY"))
        val error = runCatching { AiNetworkPolicy.requireOnlineAiEnabled("OFFLINE_ONLY") }.exceptionOrNull()
        assertTrue(error is IllegalStateException)
    }

    @Test fun onlineOnlyDisablesLocalInferenceButAutoAndOfflineOnlyAllowIt() {
        assertFalse(AiNetworkPolicy.isLocalAiAllowed("ONLINE_ONLY"))
        assertTrue(AiNetworkPolicy.isLocalAiAllowed("AUTO"))
        assertTrue(AiNetworkPolicy.isLocalAiAllowed("OFFLINE_ONLY"))
        assertTrue(AiNetworkPolicy.isLocalAiAllowed(null))
        assertFalse(AiNetworkPolicy.isLocalAiAllowed("UNKNOWN"))
        assertFalse(AiNetworkPolicy.isLocalAiAllowed(""))
        val invalidModeError = runCatching {
            AiNetworkPolicy.requireLocalAiEnabled("UNKNOWN")
        }.exceptionOrNull()
        assertTrue(invalidModeError is IllegalStateException)
        val error = runCatching { AiNetworkPolicy.requireLocalAiEnabled("ONLINE_ONLY") }.exceptionOrNull()
        assertTrue(error is IllegalStateException)
    }

    @Test fun automaticAndOnlineOnlyAllowGatewayTraffic() {
        assertTrue(AiNetworkPolicy.isOnlineAiAllowed("AUTO"))
        assertTrue(AiNetworkPolicy.isOnlineAiAllowed("ONLINE_ONLY"))
        assertTrue(AiNetworkPolicy.isOnlineAiAllowed(null))
        assertFalse(AiNetworkPolicy.isOnlineAiAllowed("UNKNOWN"))
    }
}
