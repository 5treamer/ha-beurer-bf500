# Data format (version 1)

For every program that reads the scale data, above all OpenGymNutri.

## Folders

```
<data_dir>/<scale_id>/persons.json
<data_dir>/<scale_id>/<person_key>.jsonl
```

- `data_dir`: default `/share/beurer_bf500` (readable on HAOS for add-ons with `map: [share:ro]`).
- `scale_id`: Bluetooth address of the scale, lower case, without colons (`aabbccddeeff`).
- `person_key`: fixed key of a person (`[A-Za-z0-9_-]`, at most 64 characters). It never changes
  and is never handed to another person.

Only the integration writes. Readers open the files read-only.

## persons.json

Rewritten atomically on every start of the integration and on every change of the people.

```json
{
  "format": 1,
  "scale": "aabbccddeeff",
  "scaleName": "Beurer BF 500",
  "updated": 1762758000000,
  "persons": [
    { "key": "01JCXAMPLEPERSON1", "slot": 1, "name": "Alex", "file": "01JCXAMPLEPERSON1.jsonl" }
  ]
}
```

A person missing here who used to be listed was deleted in HA. Their file stays as history but
gets nothing new. PINs are **never** in here.

## <person_key>.jsonl

One line = one weighing as a JSON object. Lines are only ever appended. Skip a truncated last
line (power cut).

```json
{"v":1,"id":"3f2a9c0d1e4b5a6c7d8e","person":"01JCXAMPLEPERSON1","slot":1,"at":1762755120000,"timeSource":"scale","receivedAt":1762755400000,"weightKg":82.35,"bodyFat":18.2,"waterPct":55.1,"musclePct":41.5,"bmrKcal":1800,"bmi":24.1,"impedanceOhm":512.3}
```

| Field | Type | Always | Meaning |
|---|---|---|---|
| `v` | int | ✓ | format version (1) |
| `id` | string | ✓ | stable per weighing. If the same weighing arrives again it has the same id and is not written again |
| `person` | string | ✓ | `person_key`, equal to the file name. Readers should check it |
| `slot` | int | ✓ | user slot on the scale (1–8), for information only. Always use `person` to assign |
| `at` | int | ✓ | time of the measurement, ms since 1970 (UTC) |
| `timeSource` | string | ✓ | `scale` = the scale's clock, `received` = the scale had no time, time of the fetch |
| `receivedAt` | int | ✓ | when HA fetched the measurement, ms |
| `weightKg` | number | ✓ | weight in kg |
| `bodyFat` | number | | body fat % |
| `waterPct` | number | | body water % |
| `musclePct` | number | | muscle share % |
| `muscleKg`, `fatFreeKg`, `softLeanKg`, `waterKg` | number | | masses in kg, if the scale sends them |
| `bmrKcal` | number | | basal metabolic rate kcal/day |
| `bmi` | number | | BMI according to the scale |
| `heightM` | number | | height in m according to the scale |
| `impedanceOhm` | number | | bioimpedance Ω |

Missing values are left out, they are not written as `null`. Ignore unknown fields (later
versions may add some without raising `v`; `v` only rises when the meaning of an existing field
changes).

Note: the scale can store short, implausible weighings (e.g. a few kilograms with all body values
at `0`, when it is kept awake by touching it with a foot). They are written like any other
weighing; readers should filter them if needed.

`id`, `at`, `weightKg` and `bodyFat` match the `Weighing` type in OpenGymNutri
(`opengymnutri/api/devices.js`).

## Recommendation for readers (OpenGymNutri)

- Every profile is linked to exactly **one** `person_key`. The person does this themselves,
  signed in ("I am on the scale: Alex, slot 1"). A `person_key` can be linked to only one
  profile.
- A profile reads only the file of its `person_key`. The server interface hands out only the
  weighings of the signed-in profile, so nobody gets at other people's data, not even through
  the app.
- Because the scale already assigns the person through slot + PIN, a "Was that you?" prompt is
  not needed for this source.
