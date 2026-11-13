# Changelog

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
