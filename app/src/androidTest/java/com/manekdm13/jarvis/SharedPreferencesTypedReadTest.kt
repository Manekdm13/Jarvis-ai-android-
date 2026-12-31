package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.UUID

class SharedPreferencesTypedReadTest {
    @Test
    fun typedReadersRejectUnexpectedPreferenceTypesWithoutMutatingOriginalValues() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_typed_preferences_test_" + UUID.randomUUID()
        val preferences = context.getSharedPreferences(name, 0)
        try {
            assertTrue(preferences.edit()
                .putInt("string_value", 7)
                .putString("valid_string", "preserved")
                .putInt("string_set_value", 9)
                .commit())

            assertThrows(IllegalStateException::class.java) {
                preferences.readStringOrThrow("string_value")
            }
            assertThrows(IllegalStateException::class.java) {
                preferences.readStringSetOrThrow("string_set_value")
            }
            assertEquals("preserved", preferences.readStringOrThrow("valid_string"))
            assertEquals(7, preferences.all["string_value"])
            assertEquals(9, preferences.all["string_set_value"])
        } finally {
            preferences.edit().clear().commit()
        }
    }
}
