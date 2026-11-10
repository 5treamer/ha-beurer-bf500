"""Sensors: one device per person (their readings), one device for the scale itself."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfMass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import CONNECTION_BLUETOOTH, DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BF500ConfigEntry
from .const import DOMAIN, signal_update
from .coordinator import BF500Coordinator, Person


def _at(rec: dict[str, Any]) -> datetime | None:
    return dt_util.utc_from_timestamp(rec["at"] / 1000) if "at" in rec else None


@dataclass(frozen=True, kw_only=True)
class PersonSensorDescription(SensorEntityDescription):
    value: Callable[[dict[str, Any]], Any]


PERSON_SENSORS: tuple[PersonSensorDescription, ...] = (
    PersonSensorDescription(
        key="weight",
        translation_key="weight",
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        suggested_display_precision=1,
        value=lambda r: r.get("weightKg"),
    ),
    PersonSensorDescription(
        key="body_fat",
        translation_key="body_fat",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value=lambda r: r.get("bodyFat"),
    ),
    PersonSensorDescription(
        key="water",
        translation_key="water",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value=lambda r: r.get("waterPct"),
    ),
    PersonSensorDescription(
        key="muscle",
        translation_key="muscle",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=PERCENTAGE,
        suggested_display_precision=1,
        value=lambda r: r.get("musclePct"),
    ),
    PersonSensorDescription(
        key="muscle_mass",
        translation_key="muscle_mass",
        device_class=SensorDeviceClass.WEIGHT,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfMass.KILOGRAMS,
        suggested_display_precision=1,
        value=lambda r: r.get("muscleKg"),
    ),
    PersonSensorDescription(
        key="bmi",
        translation_key="bmi",
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=1,
        value=lambda r: r.get("bmi"),
    ),
    PersonSensorDescription(
        key="bmr",
        translation_key="bmr",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="kcal",
        suggested_display_precision=0,
        value=lambda r: r.get("bmrKcal"),
    ),
    PersonSensorDescription(
        key="impedance",
        translation_key="impedance",
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement="Ω",
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        value=lambda r: r.get("impedanceOhm"),
    ),
    PersonSensorDescription(
        key="last_measurement",
        translation_key="last_measurement",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=_at,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BF500ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities([ScaleBatterySensor(coordinator), ScaleLastSyncSensor(coordinator)])
    for person in coordinator.persons:
        async_add_entities(
            [PersonSensor(coordinator, person, d) for d in PERSON_SENSORS],
            config_subentry_id=person.key,
        )


class _Base(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: BF500Coordinator) -> None:
        self.coordinator = coordinator

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_update(self.coordinator.entry.entry_id), self._updated
            )
        )

    @callback
    def _updated(self) -> None:
        self.async_write_ha_state()


def _scale_device(coordinator: BF500Coordinator) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, coordinator.scale_id)},
        connections={(CONNECTION_BLUETOOTH, coordinator.address)},
        manufacturer="Beurer",
        model="BF 500",
        name=coordinator.entry.title,
    )


class PersonSensor(_Base):
    """A reading of exactly one person. Its unique id carries the person key, not the slot."""

    entity_description: PersonSensorDescription

    def __init__(
        self, coordinator: BF500Coordinator, person: Person, description: PersonSensorDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._key = person.key
        self._attr_unique_id = f"{coordinator.scale_id}_{person.key}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{coordinator.scale_id}_{person.key}")},
            name=person.name,
            manufacturer="Beurer",
            model=f"BF 500 · Platz {person.slot}",
            via_device=(DOMAIN, coordinator.scale_id),
        )

    @property
    def native_value(self) -> Any:
        rec = self.coordinator.latest.get(self._key)
        return self.entity_description.value(rec) if rec else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.key != "weight":
            return None
        rec = self.coordinator.latest.get(self._key)
        if not rec:
            return None
        return {"measured_at": _at(rec), "time_source": rec.get("timeSource")}


class ScaleBatterySensor(_Base):
    _attr_device_class = SensorDeviceClass.BATTERY
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: BF500Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.scale_id}_battery"
        self._attr_device_info = _scale_device(coordinator)

    @property
    def native_value(self) -> int | None:
        return self.coordinator.battery


class ScaleLastSyncSensor(_Base):
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_translation_key = "last_sync"

    def __init__(self, coordinator: BF500Coordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.scale_id}_last_sync"
        self._attr_device_info = _scale_device(coordinator)

    @property
    def native_value(self) -> datetime | None:
        return self.coordinator.last_sync

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {
            "last_error": self.coordinator.last_error,
            "data_dir": str(self.coordinator.store.dir),
            "persons": [f"{p.slot}: {p.name}" for p in self.coordinator.persons],
        }
