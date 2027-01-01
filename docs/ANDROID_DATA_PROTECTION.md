# Android private-data protection

## Encrypted local records

JARVIS stores private conversation history, voice transcripts, task/event ledgers, action approvals, self-improvement mission/history records, and paired-device identifiers and dispatch records in app-private storage.

Sensitive records use AES-GCM with non-exportable Android Keystore keys. Decryption is deliberately separate from key creation:

- Encryption may create a key only when a new record is first written.
- Decryption must retrieve an existing key. It must never create a replacement key.
- If the key is missing, invalidated, or ciphertext authentication fails, the original ciphertext is preserved and the operation fails closed.
- Mutating ledgers validate existing records before writing, so a fresh object cannot overwrite unreadable data merely because its caller skipped an explicit load.
- An explicit user clear/recovery action is required before replacing unreadable data.

The shared JarvisAndroidKeystore.requireExistingAesKey helper enforces decrypt-only lookup for the task ledger, task conversation outbox, action-approval ledger, self-improvement history and mission stores. Dedicated tests cover conversation, voice inbox, encrypted preferences and gateway-token key-loss cases.

## Backup boundary

The Android manifest disables app-data backup. Keystore-backed ciphertext must not be restored to another installation without its original device key. A restored ciphertext with no corresponding key is not silently reset or overwritten.

## Recovery behavior

Missing keys and corrupted ciphertext are treated as data-recovery conditions, not empty records. The app preserves unreadable bytes and reports an error where the store exposes one. Do not clear app data or uninstall the app as a first-line recovery step; that can permanently remove the only local copy.


## Adjacent profile and library hardening

The separate private-profile and personal-library changes are tracked in PR #386. They are not part of this PR's base and must not be treated as qualified by the checks in this document. That work separately hardens profile key-loss recovery, encrypts saved folder URIs, limits Storage Access Framework grants to read-only, and isolates migration tests from real app preferences. It remains a production-readiness gate until its exact-head Android checks pass and the change is integrated.
