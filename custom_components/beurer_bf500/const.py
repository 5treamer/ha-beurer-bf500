"""Constants for the Beurer BF 500 integration."""

from __future__ import annotations

DOMAIN = "beurer_bf500"

SUBENTRY_PERSON = "person"

CONF_SLOT = "slot"
CONF_PIN = "pin"
CONF_DATA_DIR = "data_dir"

# /share is visible to Home Assistant and to add-ons that map it (OpenGymNutri: `share:ro`).
SHARE_DIR = "/share"
DATA_SUBDIR = "beurer_bf500"

# After a sync, ignore further advertisements for this long: an awake scale keeps advertising,
# and everything it stores is fetched in one go anyway.
SYNC_COOLDOWN = 60.0
# How long "add a new person on the scale" waits for the scale to wake up.
REGISTER_WAIT = 120.0
# First connection only: how long to wait for someone to press SET on the scale.
PAIRING_WAIT = 60.0
# Later connections: how long encryption with the stored keys may take before access is given.
STORED_PAIRING_WAIT = 10.0

EVENT_MEASUREMENT = f"{DOMAIN}_measurement"


def signal_update(entry_id: str) -> str:
    return f"{DOMAIN}_update_{entry_id}"
