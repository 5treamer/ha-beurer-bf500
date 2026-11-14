# Beurer BF 500 for Home Assistant

Fetches the measurements of the **Beurer BF 500** body composition scale over Bluetooth directly
onto the Raspberry Pi running Home Assistant OS. The Beurer app is no longer needed. Up to
**8 people**, kept strictly apart: on the scale, in Home Assistant and in the files that other
programs (e.g. OpenGymNutri) read.

> **Status: 0.2.2.** Protocol, pairing and fetching were worked out on a real BF 500
> (firmware 1.13); the bytes are documented in [docs/PROTOCOL.md](docs/PROTOCOL.md). Pairing and
> fetching have since also worked under Home Assistant OS, see
> [Pairing problems we ran into](#pairing-problems-we-ran-into). If something goes wrong: turn on
> debug logging (see below) and include the log.

## How it works

1. You step on the scale. It measures, stores the measurement under your user slot and
   advertises over Bluetooth.
2. Home Assistant notices, connects and logs in for each configured person in turn: slot + PIN.
3. For each slot the scale hands out only that slot's measurements. Stored measurements that
   were not fetched yet come along (e.g. if HA was restarting, or before the first pairing).
4. Each person's sensors update, and each measurement is written to that person's file.

## Installation

### Via the add-on store (recommended)
The repository contains a small installer add-on that copies the integration to
`/config/custom_components`:

1. Settings → Add-ons → Add-on store → ⋮ → **Repositories** → add this repository's URL.
   For a private repository the URL must contain a read-only access token.
2. Install and start **Beurer BF 500 Installer**, then restart Home Assistant.
3. For updates: update the add-on, start it, restart Home Assistant.

Details: [`beurer_bf500_installer/DOCS.md`](beurer_bf500_installer/DOCS.md).

### Manually
Copy the folder `custom_components/beurer_bf500` to `/config/custom_components/`, e.g. with the
Samba or File editor add-on, and restart Home Assistant. HACS cannot reliably include private
repositories.

### Setup
1. Step on the scale briefly. Home Assistant lists it under **Settings → Devices & services** as
   "Discovered". Alternatively: **Add integration → Beurer BF 500**.
2. Then use **"Add person"** on the integration, once per person:
   - **Slot already exists:** name, user slot (1–8), 4-digit PIN. This only works if you know
     the PIN. The Beurer app assigns the PINs of its slots itself and never shows them; Home
     Assistant cannot read such slots.
   - **Create a new slot** (without the app): name, new PIN, date of birth, sex, height. Then
     step on the scale and HA creates the slot. The scale picks the number itself (the next
     free slot).
3. **Pair once** (see below). It starts by itself on the first weighing.

### One-time Bluetooth pairing (SET button)
The BF 500 hands out nothing — not even the battery level — until the connection is paired.
The first connection therefore runs a pairing with numeric comparison:

1. Step on the scale **and stay on it**.
2. The scale shows a six-digit code. Home Assistant shows the same code as a notification
   ("Pair Beurer BF 500").
3. Press the **SET button on the scale within 30 seconds**.

After that the pairing persists and you never have to do this again: Home Assistant's Bluetooth
stores the keys, marks the scale as trusted, and every later connection (one per weighing — the
scale is only awake for a few seconds) is encrypted with them, without a code. Without the button press
the pairing gives up after 30 seconds and *Repairs* shows "Scale: pairing not completed"; the next
weighing tries again.

Pairing needs a Bluetooth adapter attached directly to Home Assistant (the Pi's built-in chip or
a USB stick). The code cannot be confirmed through an ESPHome Bluetooth proxy. The pairing
belongs to exactly the adapter it was made with.

What matters is entering the right PIN for each slot. A wrong PIN yields no data (and a message
under *Repairs*), but never another person's data.

## Pairing problems we ran into

These came up when setting the integration up on a real Home Assistant OS install:

- **Missed the pairing notification.** The notification "Pair Beurer BF 500" appeared, but SET
  was not pressed in time. Result: nothing is fetched at all, and the "Last sync" sensor stays
  **unknown**. Fix: simply step on the scale again and press SET when the code shows. A new
  attempt starts on every weighing, at most once a minute — wait at least one minute between
  attempts.
- **The scale shows its result but never a code.** The log shows
  `Pairing with the scale failed: scale disconnected while pairing`. Home Assistant did connect,
  but the scale dropped the connection before the code appeared, usually because it switched
  itself off after showing the result. Fix: stay on the scale (or keep it awake) until the code
  appears, keep your phone ready for the notification, and put the scale close to the Pi for
  the first pairing.
- **Keeping the scale awake with a foot creates an extra weighing.** While the scale is held
  awake by touching it with a foot, it may store a short "weighing" of a few kilograms with all
  body values at 0 under your slot. It shows up in the sensors and the file like any other
  weighing. Ignore it or delete the line from the file.
- **The code was asked for again and again.** One cause found in the code: up to 0.2.1 the
  integration connected through a client that, on a services error, "clears its cache" by
  removing the device from Bluetooth — stored pairing included — so the next weighing asked for
  the code again. 0.2.2 no longer does that, marks the scale as trusted after pairing and checks that the
  keys were stored. Pair once more after updating. If the code is still asked for every time,
  the log says why: `paired for this connection only` (Bluetooth did not store the keys) or
  `refused the stored pairing` (the scale has forgotten it, e.g. after pairing with the Beurer
  app or a battery change).
- **Earlier weighings arrive late, all at once.** Weighings taken before the pairing succeeded
  are kept on the scale and are fetched together right after pairing (all with the same
  receive time, each with its own measurement time).

## What you get in Home Assistant

One device per person (e.g. "Alex") with:

| Sensor | Unit |
|---|---|
| Weight | kg |
| Body fat | % |
| Body water | % |
| Muscle | % |
| Muscle mass | kg (if the scale sends it) |
| BMI | – |
| Basal metabolic rate | kcal |
| Last measurement | timestamp |
| Impedance | Ω (diagnostic, disabled by default) |

Plus the device "Beurer BF 500" with battery and "Last sync". Its attribute `last_error` shows
what went wrong during the last fetch.

Every new measurement fires the event `beurer_bf500_measurement` with `person`, `person_key`,
`slot`, `weight_kg`, `body_fat` and `measured_at`, e.g. for a notification.

## How people are kept apart

**On the scale:** The scale recognises you when you weigh yourself and stores the measurement
under your user slot. Home Assistant logs in with slot + PIN. A measurement is only accepted if
it belongs to exactly the slot the current login is for. Measurements of guests (unknown user)
or of other slots are discarded and never reassigned.

**In Home Assistant:** Every person gets a fixed internal key — the ID HA assigns when the person
is added, not the slot number. Sensors and files are tied to that key. If a slot later gets a
different person (delete the old person, add the new one), the new person starts with new
sensors and a new file, and their history never mixes with the previous person's. For the same
reason the slot of an existing person cannot be changed, only name and PIN.

> **Home Assistant limitation:** HA has no per-sensor permissions. Every HA user can in principle
> see all sensors. Separate dashboards per person prevent mix-ups but are no access control. Real
> access control lives in the program that reads the files (e.g. OpenGymNutri with its own login
> per person).

## Files for other programs (e.g. OpenGymNutri)

By default under `/share/beurer_bf500/<scale>/`:

```
/share/beurer_bf500/aabbccddeeff/
├── persons.json                  who is who (key, slot, name) – without PIN
├── 01JCX…PERSON1.jsonl           all measurements of person 1, one per line
└── 01JCX…PERSON2.jsonl           all measurements of person 2
```

Add-ons can read `/share` when they map `share:ro`. The full format is in
[`docs/DATA_FORMAT.md`](docs/DATA_FORMAT.md). The folder can be changed under *Configure*. The
files are part of regular HA backups (folder "Share").

## Troubleshooting

### Information that is collected anyway

Bluetooth problems are hard to see after the fact, so the integration keeps a small record of
every connection, whether debug logging is on or not:

- **What is recorded per weighing:** when the sync started and through which adapter (signal
  strength), what Bluetooth knew about the pairing beforehand (adapter, paired, keys stored,
  trusted), whether the pairing helper could be registered, how long connecting took and why it
  failed, how access went (immediately, after a short wait with the stored pairing, refused,
  not paired), whether the pairing code was shown and how pairing ended, the pairing state
  afterwards, and per slot: accepted or refused, number of measurements and their times, how many
  were new.
- **Never recorded:** PINs, pairing codes, names, weights or other body values.
- **Where:** the last 300 events in memory and in
  `/config/beurer_bf500/diagnostics-<scale>.jsonl` (one line per event, at most 256 KB; the
  oldest lines are dropped). The file survives restarts and is part of HA backups.
- **Sharing it:** **Settings → Devices & services → Beurer BF 500 → ⋮ → Download diagnostics.**
  The download contains the integration's state, what Bluetooth knows about the scale and the
  recent events. The scale's address, the adapter's address and people's names are redacted.
  Attach that file when reporting a problem.

### Debug logging

For even more detail (every message from the scale as hex), turn on debug logging, either in the UI (**Settings → Devices & services → Beurer BF 500 → ⋮ →
Enable debug logging**; disabling it downloads the log) or in `configuration.yaml`:

```yaml
logger:
  logs:
    custom_components.beurer_bf500: debug
```

- **Scale not found:** The Pi's built-in Bluetooth chip often reaches only a few metres. Remedy:
  a USB Bluetooth stick on an extension cable, or an ESP32 with ESPHome as Bluetooth proxy near
  the scale (active connections must be allowed; pairing itself still needs a local adapter).
- **"Last sync" stays unknown / pairing fails:** see
  [Pairing problems we ran into](#pairing-problems-we-ran-into).
- **"Scale: no access to slot X":** slot or PIN is wrong, or the slot is empty on the scale. The BF 500
  reports a wrong PIN as "operation failed".
- **"Scale: pairing not completed":** SET was not pressed in time, or the scale is behind a Bluetooth
  proxy. See "One-time Bluetooth pairing".
- **Scale shows "USE APP":** it could not assign the weighing to a user slot. Create the slot
  via "Add person → Create a new slot" and weigh yourself once afterwards.
- **What exactly was sent:** with debug logging every message from the scale is logged as hex
  (`RX weight …`, `RX body composition …`, `RX control point …`). PINs never appear in the log.
  [docs/PROTOCOL.md](docs/PROTOCOL.md) explains the bytes.
- **Values arrive late:** the scale advertises only briefly after a weighing. Whatever HA misses
  stays stored on the scale and comes along with the next weighing.

## Development

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest
```

After every change to the integration run `python3 scripts/sync_addon.py` and keep the version
in `beurer_bf500_installer/config.yaml` equal to `manifest.json`. The add-on ships its own copy
because its Docker build only sees its own folder. The tests fail while the copy or the version
differ.

`protocol.py` (bytes ↔ values), `session.py` (the course of one connection) and `store.py`
(files) do not depend on Home Assistant and are tested on their own. `coordinator.py`,
`sensor.py` and `config_flow.py` are the HA side.

---

Written with Claude.
