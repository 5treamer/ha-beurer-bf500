# Beurer BF 500 protocol (verified on a real scale)

Worked out on a scale with firmware 1.13 / hardware 1.1, read with `bleak`. Everything here was
observed, not assumed. The byte layouts are real; all example values (address, dates, body
values) are made up. Open questions are listed at the end.

## Reachability
- The scale advertises as `BF500` as soon as it wakes up (tapping or stepping on it) and
  advertises the Weight Scale service `0x181D`. Manufacturer data: company `0x0611`, bytes `0200`.
- Public address (example: `AA:BB:CC:DD:EE:FF`).

## Pairing (the reason version 0.1.0 could not read anything)
- Without a paired, encrypted connection the scale answers **every** access with
  `Insufficient Authentication`: reads (even battery and manufacturer), writes, subscriptions.
- Right after connecting, the scale itself sends a Security Request with MITM protection.
  Pairing uses LE Secure Connections **Numeric Comparison**: both sides show the same six-digit
  code, both have to agree.
- On the scale, agreeing is the **SET button**. Without it the scale stops answering and the
  other side gives up after 30 s with an SMP timeout. Three attempts without SET failed exactly
  like that; the attempt with SET succeeded immediately.
- After pairing, connecting takes under 1 s to 10 s (before: 40 s, which was the pairing
  timeout), and later connections need no confirmation.
- Consequence for Linux/BlueZ: Numeric Comparison is only offered with a pairing agent that
  reports a display and yes/no. `pairing.py` briefly registers such an agent
  (`KeyboardDisplay`) as the default agent.
- Seen under Home Assistant OS: if the scale switches itself off after showing the result before
  the code appears, it drops the connection (`scale disconnected while pairing`). Staying on the
  scale until the code shows avoids this.

## GATT
| Service | Characteristic | Properties | Meaning |
|---|---|---|---|
| `0x180F` Battery | `0x2A19` | read | battery in % |
| `0x1805` Current Time | `0x2A2B` | read, write, notify | the scale's clock (local time) |
| `0x180A` Device Information | `0x2A29`, `0x2A24`, `0x2A26`, `0x2A27`, `0x2A28` | read | `Beurer`, `BF500`, `1.13`, `1.1`, `1.0` |
| `0x181D` Weight Scale | `0x2A9E` | read | feature `9f000000` |
| | `0x2A9D` | indicate | weight measurement |
| `0x181B` Body Composition | `0x2A9B` | read | feature `cf010000` |
| | `0x2A9C` | indicate | body composition |
| `0x181C` User Data | `0x2A85`, `0x2A8C`, `0x2A8E` | read, write | date of birth, sex, height of the logged-in user |
| | `0x2A99` | read, write, notify | Database Change Increment |
| | `0x2A9A` | read | logged-in slot, `ff` = none |
| | `0x2A9F` | write, indicate | User Control Point |
| `0xFFFF` Beurer | `0xFFF1` | write, notify | user list |
| | `0xFFF2` | read, write | activity level 1–5 of the logged-in user |
| | `0xFFF4` | write, notify | request a measurement / `01` = measurement done |
| | `0xFFF0`, `0xFFF3`, `0xFFF5`, `0xFFF7` | | unknown |
| `00010203-…-1912` | | | firmware update (Telink OTA). **Do not touch.** |

## User Control Point `0x2A9F`
| Send | Answer | Meaning |
|---|---|---|
| `01` + PIN (uint16 LE) | `20 01 01 <slot>` | create a new slot; the scale picks the number |
| `02` + slot + PIN (uint16 LE) | `20 02 01` | consent accepted |
| | `20 02 04` | consent refused (wrong PIN; according to openScale) |
| `04` (list all users) | none | not supported, no answer at all |

The PIN of a slot created by the Beurer app cannot be read.

## User list `0xFFF1`
Write `00`, then one notification per user arrives and finally `01` (`02` = no users). No
consent is needed for this.

```
00 01 ffffff c607 04 0f af 00 03
   |  |      |    |  |  |  |  activity 3
   |  |      |    |  |  |  sex 0 = male, 1 = female
   |  |      |    |  |  height 175 cm
   |  |      |    month 4, day 15
   |  |      year 1990 (uint16 LE)
   |  initials, ffffff = none
   slot 1
```

## Measurements
Weight `0x2A9D`, example `0e 803e ea07010f071e00 03 0501 d606`:

| Bytes | Value |
|---|---|
| `0e` | flags: SI units, time stamp, user, BMI + height |
| `803e` | 16000 × 0.005 kg = 80.0 kg |
| `ea07 01 0f 07 1e 00` | 2026-01-15 07:30:00 (the scale's local time) |
| `03` | slot 3 |
| `0501` | BMI 26.1 |
| `d606` | height 1.750 m |

Body composition `0x2A9C`, example `9803 c800 6b1d 9001 e02e 6022 8813`:

| Bytes | Value |
|---|---|
| `9803` | flags `0x0398`: BMR, muscle share, soft lean mass, body water, impedance. **No time stamp, no user.** |
| `c800` | body fat 20.0 % |
| `6b1d` | BMR 7531 kJ = 1800 kcal |
| `9001` | muscle share 40.0 % |
| `e02e` | soft lean mass 60.0 kg |
| `6022` | body water 44.0 kg (55.0 % of 80.0 kg) |
| `8813` | impedance 500.0 Ω |

The body composition packet follows directly on the weight packet of the same weighing. Since it
carries neither time nor user, it is assigned to the weight received immediately before.

## Sequences that worked
**Fetch a stored weighing** (weighing without a connection, connect afterwards):
connect → subscribe to `0x2A9F`, `0x2A9D`, `0x2A9C` → consent → weight and body composition
arrive within 0.3 s, even **before** the answer `20 02 01`. The scale had assigned the weighing
to the matching slot itself. Weighings taken before the first pairing arrive this way too.

**Weighing in progress** (connected before the measurement is done):
consent → `0xFFF4` ← `00` → wait for the measurement → weight, body composition, then
`0xFFF4` = `01`.

**Create a new slot:**
`0x2A9F` ← `01` PIN → answer with slot number → consent → date of birth `0x2A85`,
sex `0x2A8C`, height `0x2A8E`, activity `0xFFF2`, change increment `0x2A99` ← 1 →
weigh once (reference measurement).

If the scale shows "USE APP" after weighing, it could not assign the weighing to a slot.

## Open questions
- Several people: whom does the scale assign a running weighing to while another slot's consent
  is active? The integration takes nothing in that case and asks again under the right consent.
  Not yet verified on the scale.
- Meaning of `0xFFF5` (a short notification after every measurement), `0xFFF0`, `0xFFF3`,
  `0xFFF7`.
- Whether the scale locks a slot after several wrong PINs.
