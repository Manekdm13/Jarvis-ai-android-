# Android Release Upgrade Signer Verification Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Prevent a signed JARVIS release from being published with a signing certificate that cannot upgrade the latest previously published stable JARVIS APK.

**Architecture:** Before publishing a release, the workflow discovers the newest published non-draft/non-prerelease release other than the requested target tag, downloads its app-release.apk using the job token, verifies both APK signatures, and compares their SHA-256 signing-certificate fingerprints. Any missing prior release, asset, signature, or matching fingerprint blocks publication.

**Tech Stack:** GitHub Actions, GitHub CLI, Android apksigner, Python unittest.

**Spec:** Existing release gate in .github/workflows/release.yml and Android release regression suite in tests/test_android_release_gate.py.

## Global Constraints

- The release workflow must not publish an APK whose signer differs from the previous published stable JARVIS APK.
- The previous release must be discovered dynamically, not hardcoded to v0.2.0.
- GitHub asset access must use the workflow's GITHUB_TOKEN via GH_TOKEN; do not expose credentials.
- Failure to discover/download/verify the prior APK must fail closed before publishing.
- No tag, release, deployment, APK or production setting is changed by CI validation.

## Review Focus

- No previous stable release exists: fail closed.
- Only draft or prerelease releases exist: fail closed.
- Previous release has no app-release.apk: fail closed.
- Previous APK signature is invalid: fail closed.
- New and previous certificate fingerprints differ: fail closed.
- Target tag is excluded from previous release selection.

---

### Task 1: Require signer continuity in the release workflow

**Files:**
- Modify: .github/workflows/release.yml
- Test: tests/test_android_release_gate.py

**Interfaces:**
- Add a release-gate step named "Verify APK upgrade signer continuity" after APK signature/package verification and before GitHub release publication.
- Use TARGET_TAG, GH_TOKEN, the newest eligible previous stable release, and apksigner fingerprints.

- [ ] **Step 1: Write the failing regression test**
  Add a test asserting the release workflow discovers the previous stable release dynamically, downloads app-release.apk with GH_TOKEN, verifies both APKs, compares PRIOR_CERT and NEW_CERT, and performs the check before "Publish APK as a GitHub release".

- [ ] **Step 2: Run the test and verify RED**
  Run: python3 -m unittest tests.test_android_release_gate.AndroidReleaseGateTests.test_release_requires_upgrade_signer_continuity_with_previous_stable_release -v
  Expected: FAIL because release.yml has no previous-release signer continuity gate.

- [ ] **Step 3: Implement the release gate**
  Add a dedicated workflow step. Exclude TARGET_TAG, drafts and prereleases; sort remaining releases by publishedAt; select newest. Fail when there is no candidate or the expected app-release.apk is missing. Use apksigner to extract both SHA-256 certificate fingerprints and require exact equality.

- [ ] **Step 4: Run release-gate regression tests**
  Run: python3 -m unittest tests.test_android_release_gate -v
  Expected: every release-gate regression test passes.

- [ ] **Step 5: Commit and validate**
  Run the Android workflow on this exact branch with signed APK creation disabled. Require Worker tests/type-check, Android build/emulator and all release-gate unit tests to pass.
