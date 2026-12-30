# JARVIS Android — phone-first assistant prototype

Native Kotlin + Jetpack Compose Android application. The current main-branch app version is **0.3.3**. JARVIS is an evolving prototype, not yet a complete offline, hands-free, or full-device-control assistant.

## Verified capabilities on main

- Premium dark dashboard with an animated JARVIS core.
- Chat-first monochrome Android interface with selectable voice styles, natural Gemini-powered cloud speech, voice preview, and voice interruption/barge-in.
- Android speech-recognition intent and Text-to-Speech replies (press-to-talk; no wake-word service yet).
- HTTPS chat client for the Cloudflare Worker AI gateway.
- Task-aware direct-provider routing: Gemini and Groq are the default configured providers. Cloudflare Workers AI and xAI Grok are optional fallbacks and remain disabled unless their explicit enable flags are set.
- Direct-provider model routing keeps provider credentials exclusively in Cloudflare Worker secrets. Chat, browser, TTS and food-calculation POST routes require replay-protected Android Keystore signatures from a paired enrolled device.
- Gateway connection test in the app. It checks HTTPS reachability and provider/browser binding availability; this is not an authentication test.
- Device-local conversation history encrypted with Android Keystore, with a searchable **Remember** screen.
- Opt-in encrypted personal profile. The suggested profile is display-only until the owner explicitly saves it; only the saved profile is included in online chat context. It can be edited or cleared.
- User-directed, read-only web research through the Cloudflare Browser Run binding. The endpoint requires a replay-protected signature from the paired Android device.
- User-enabled Android Accessibility Service for explicit screen-text inspection (password fields excluded), scrolling, Back/Home, app switching, notification shade/Quick Settings/power-menu navigation, exact approved taps on common app sections, and focused-field text entry after one-time approval. This is a permission- and approval-gated UI bridge, not unrestricted device administration.
- User-enabled Notification Listener Service that keeps up to 30 recent notification summaries in process memory only; notification contents are surfaced only when the user asks JARVIS to check notifications.
- Scoped gallery index for images/videos (names, sizes and dates only), plus user-selected folder access through Android's Storage Access Framework. JARVIS can list top-level shared-folder files and read plain-text/JSON files; other document types are opened with their associated Android app.
- In-app **Check for updates** control. It checks the latest GitHub release, downloads the APK, and opens Android's package installer. Android still requires the owner to approve installation; JARVIS does not silently install updates.
- Signed release workflow and published [JARVIS v0.2.0 APK](https://github.com/Manekdm13/Jarvis-ai-android-/releases/tag/v0.2.0).
- Latest main-branch **v0.3.3 signed installable APK** was built and passed package/version/signature plus prior-release signer checks in [GitHub Actions run #438](https://github.com/Manekdm13/Jarvis-ai-android-/actions/runs/46247005417). Download its `jarvis-signed-installable-apk` artifact from the run page; the artifact expires on 2026-12-29. Physical Redmi 13 validation is still pending.

## Merged on main in PR #376

- APK-bundled Python 3.13 runtime for bounded local tools (currently a safe arithmetic calculator), using ARM64 for the Redmi target and x86_64 for CI. No Termux or network connection is needed for these local Python operations. This does not provide offline conversational AI.

## Draft PR stack #377/#378 (not yet merged to main; both remain drafts)

- Adds a native Kotlin LiteRT-LM provider using a pinned Qwen3-1.7B INT8 model artifact (about 1.63 GiB), manually downloaded into app-private storage with SHA-256 verification.
- Adds Auto (quality-first online, offline-model fallback), Online-only and Offline-only chat modes. The local runtime checks total and available system RAM, tries Adreno GPU first and uses CPU fallback only when Android reports sufficient available memory; Offline-only runs on the phone and never contacts the gateway.
- Fresh installations default to Offline-only. Auto and Online-only require an explicit owner selection; existing saved mode choices survive upgrades, and corrupt/unknown values fail closed to Offline-only.
- PR #378 adds process-wide LiteRT engine/conversation ownership across Activity lifecycles, serialized native operations, safer cancellation ownership, and socket-level downloader cancellation/resume regression tests. Its local TCP tests do not replace live Hugging Face endpoint or Redmi device qualification.
- Uses a 2,048-token context budget and bounded 384-token output / 128-token reasoning budgets. GPU compatibility, actual speed, memory, heat and battery use on the Redmi Note 13 4G remain unqualified.
- Extends native phone control with approval-gated launch of any uniquely named installed app (exact launcher label or package name) and shortcuts into major Android system settings. Accessibility screen reading excludes password fields; scrolling, Back/Home, focused-field text entry and exact taps on common app sections (Settings, Chats, Contacts, Gallery, Files, Notifications, and similar navigation labels) require a separate on-screen approval. Consequential controls such as Send, Submit, Pay, Delete, Publish, Approve and permission changes remain blocked from generic taps.
- Offline-only voice requires Android's on-device speech recognizer and refuses a network recognizer fallback; Auto prefers on-device voice recognition when available. This still requires physical-device language-pack qualification.
- Offline-only is an app-wide JARVIS network boundary: gateway AI, browser research, cloud TTS, remote pairing/mission actions and background network tasks are blocked. In-progress cloud tasks are paused as Planned and require a fresh user start/approval when online again. The explicitly requested model download in Settings is the only JARVIS setup-time network exception; other apps you open can still use their own internet access.
- Privacy controls: screen text is inspected only when explicitly requested (password fields excluded); notification contents are snapshotted only on request from currently active non-secret notifications and are not cached; gallery indexing is metadata-only and on request; shared-folder access requires an explicit Android folder grant. No generic tap can send, submit, publish, delete or pay.
- The model is not embedded in the APK and is not downloaded automatically. See [offline model and device qualification](docs/OFFLINE_LOCAL_MODEL.md).

## Current limitations / not implemented on main

- **Offline on-device conversational AI:** not present on `main` yet. The draft PR stack #377/#378 adds a pinned Qwen3 local model path, but it is not merged or device-qualified. The phone-local Python runtime foundation adds bounded local computation, not a language model. Cloudflare Workers AI is an online service and is not an offline fallback.
- **Full phone control:** core navigation and approved screen interaction are implemented, but unrestricted automation is not. JARVIS can launch uniquely named installed apps, open major Android settings, navigate common app sections, inspect visible non-password text, scroll, use Back/Home/Recents/notifications/Quick Settings/power menu, and enter text in a focused non-password field after approval. Sending, submitting, publishing, deleting, paying, calling, permission changes, arbitrary gestures and per-app transactional workflows remain separate or unsupported.
- Wake-word / always-listening service.
- Notification summarisation is currently a local digest; AI-powered contextual notification reasoning and reply workflows are not yet implemented.
- Complete local reminder/background task manager.
- Scholarship application workspace.
- GeoGuessr screenshot analysis and geography training.
- xAI/Grok provider integration. Adding a `GROK_API_KEY` Worker secret alone will not enable Grok; set `GROK_ENABLED=true` only after approving its usage costs.
- Physical-device validation on the owner's Redmi Note 13 4G.

## Online AI gateway setup

See [worker/README.md](worker/README.md) for Cloudflare deployment, provider secrets, direct routing, Browser Run configuration, and privacy notes. The presence of Worker source code and passing CI tests does not by itself prove that a live Worker has been deployed or that live provider secrets are configured.

## Permission and approval policy

- JARVIS does not grant Android permissions to itself.
- Accessibility and notification access must be explicitly enabled by the owner from JARVIS Connection settings → Device Access. Android owns these special-access grants.
- Every supported consequential phone action requires a separate **Approve once** tap; **Deny** cancels it.
- Sensitive actions such as sending, posting, deleting, purchases, changing security settings, or transmitting personal data must receive a fresh confirmation immediately before execution.
- No permission bypass, silent privilege escalation, hidden recording, or covert background control.
- The current Browser Run research path is read-only; it does not sign in, submit forms, purchase items, or change website data.

## Privacy and security

Conversation history and the optional personal profile are stored locally using Android Keystore-backed encryption. The gateway uses a paired-device P-256 signing key protected by Android Keystore; the private key never leaves the device. Provider API keys must never be placed in Android source code, APK assets, logs, or GitHub files; store them as Cloudflare Worker secrets. Online chat sends the message and recent conversation context, including a saved profile if enabled, to the configured provider. Do not send passwords, OTPs, or other secrets.

## Build and release

- Debug build and automated emulator/Worker checks: [GitHub Actions](https://github.com/Manekdm13/Jarvis-ai-android-/actions).
- Latest signed release: [v0.2.0](https://github.com/Manekdm13/Jarvis-ai-android-/releases/tag/v0.2.0).
- Build locally with JDK 17, Android SDK, and `gradle assembleDebug`.

A successful CI build or emulator test is not a substitute for installing and validating the APK on the owner's physical Android phone.
