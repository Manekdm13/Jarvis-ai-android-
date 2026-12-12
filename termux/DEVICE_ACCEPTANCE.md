# JARVIS Redmi Note 13 4G / Termux device acceptance

This is a **read-only compatibility probe** for the target Redmi Note 13 4G
(model code commonly reported as `23129RAA4G`). It collects Android properties
and checks Termux prerequisites without reading credentials or personal data.

## Run on the phone

1. Open Termux and enter the JARVIS repository checkout.
2. Ensure Python is installed (`pkg install python` if needed).
3. Run:

```sh
python scripts/jarvis_termux_device_acceptance.py
```

4. Copy the complete JSON output back into the JARVIS project chat. The report
   contains model/runtime properties and pass/warn/fail checks, but no device
   token, gateway credential, messages, contacts, photos, or account data.

## What it checks

- Redmi Note 13 4G model identity and ARM64 ABI.
- Android release/SDK and HyperOS/MIUI version properties.
- Whether the process is running inside Termux and Python is available.
- Termux:Boot package presence and the executable boot launcher at
  `~/.termux/boot/10-jarvis-agent`.
- Availability of `termux-wake-lock`.
- Best-effort Android Doze whitelist and background-app-op status.
- A credential-free HTTPS request to the gateway's public `/v1/health` endpoint (no device token is sent).

A `ready_for_device_trial` verdict means the probe found all checked
prerequisites. `trial_with_warnings` means Android withheld one or more
settings signals; `needs_attention` means a required prerequisite failed.

## What it cannot prove

The probe does not reboot the phone, kill or launch processes, change battery
settings, grant permissions, or install Termux:Boot. Android/HyperOS can still
stop background work even when the static checks pass. Final acceptance needs
a user-observed reboot test and an idle/background soak on the actual Redmi
Note 13 4G. Keep manual Termux startup available as a fallback.

## Safe manual device trial after the probe

Only after reviewing the report, the owner can separately verify:
1. Open Termux once and confirm the agent starts manually.
2. Reboot the phone and inspect `~/.local/state/jarvis-termux-agent/logs/boot-agent.log`.
3. Leave the phone idle with screen off, then inspect the log and latest agent
   heartbeat after waking it.
4. Force-stop Termux only if intentionally testing recovery; then reopen it and
   confirm no duplicate supervisor is running.

Do not share or paste the private device bridge token.
