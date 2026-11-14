# Changelog

## 0.2.2
- The pairing is kept: the integration no longer connects through the client that "clears its
  cache" on a services error by removing the device from Bluetooth, which also threw away the
  stored pairing and made the next weighing ask for the code again.
- After pairing, the scale is marked as trusted in Bluetooth and the integration checks that the
  keys were stored; if not, it logs a warning.
- If the scale has forgotten the pairing (Bluetooth still has keys, the scale refuses them), the
  stale keys are removed and the next weighing pairs again, with a clear log message, instead
  of failing on every weighing.
- The pairing agent is in place on every connection, so a pairing that is needed again shows its
  code.
- Troubleshooting record: every connection writes a few short events (adapter and signal,
  pairing state before and after, connect time, access and pairing result, per-slot outcome) to
  memory and to `/config/beurer_bf500/diagnostics-<scale>.jsonl` (at most 256 KB). No PINs,
  codes, names or body values.
- "Download diagnostics" on the integration: state, Bluetooth view of the scale and the recent
  events in one file, with addresses and names redacted.
- After the update, restart Home Assistant. A pairing made with 0.2.1 or earlier may have to be
  done once more.

## 0.2.1
- Documentation in English, including the pairing problems seen on a real Home Assistant OS
  install (missed SET, scale switching off before the code, extra weighing when kept awake
  with a foot).
- Pairing notification, error texts and installer messages in English (the German UI
  translation stays).
- After the update, restart Home Assistant.

## 0.2.0
- Bluetooth pairing: the BF 500 hands out nothing without a paired connection. The integration
  now pairs on the first weighing. Press the SET button on the scale once when it shows the
  six-digit code.
- Flow verified on a real BF 500: stored weighings arrive right after the login, a weighing in
  progress is waited for.
- Body values (fat, water, muscle, BMR, impedance) are assigned to the right weighing.
- The debug log shows every message from the scale as hex, never the PIN.
- New slot: the activity level is written too.
- After the update, restart Home Assistant.

## 0.1.0
- First version: installs the Beurer BF 500 integration 0.1.0.
