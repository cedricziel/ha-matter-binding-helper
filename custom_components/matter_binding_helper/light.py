"""Light platform: one light entity per Matter light group (issue #397)."""

from __future__ import annotations

from homeassistant.components.light import ColorMode, LightEntity, LightEntityFeature
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import CLUSTER_LEVEL_CONTROL
from .group_entity import MatterGroupEntity, async_setup_group_platform
from .matter.group_entities import LIGHT_DOMAIN
from .matter.group_store import GroupRecord


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Matter group lights."""
    await async_setup_group_platform(
        hass, entry, async_add_entities, LIGHT_DOMAIN, MatterGroupLight
    )


class MatterGroupLight(MatterGroupEntity, LightEntity):
    """A Matter group exposed as a light; commands fan out to its members."""

    _group_domain = LIGHT_DOMAIN
    _attr_supported_features = LightEntityFeature.TRANSITION

    def __init__(self, record: GroupRecord) -> None:
        super().__init__(record)
        self._has_level_cluster = CLUSTER_LEVEL_CONTROL in record.clusters

    @property
    def _supports_brightness(self) -> bool:
        return self._has_level_cluster or self._aggregate.supports_brightness

    @property
    def color_mode(self) -> ColorMode:
        """Return the mode from ``_pick_color_mode``, which can be ``UNKNOWN``.

        If no member supports color, return ``BRIGHTNESS`` or ``ONOFF``.
        """
        if self._aggregate.color_mode is not None:
            return ColorMode(self._aggregate.color_mode)
        return ColorMode.BRIGHTNESS if self._supports_brightness else ColorMode.ONOFF

    @property
    def supported_color_modes(self) -> set[ColorMode]:
        """Return each of ``HS``, ``XY``, and ``COLOR_TEMP`` that any member supports.

        If none do, return only ``BRIGHTNESS`` or only ``ONOFF``.
        """
        if not self._aggregate.supported_color_modes:
            return {self.color_mode}
        color_modes = set()
        for mode in self._aggregate.supported_color_modes:
            color_modes.add(ColorMode(mode))
        return color_modes

    @property
    def brightness(self) -> int | None:
        """Mean brightness of the members that are on."""
        return self._aggregate.brightness if self._supports_brightness else None

    @property
    def hs_color(self) -> tuple[float, float] | None:
        """Average HS color of the members that are on and report one, or None.

        Hues are averaged as angles.
        """
        return self._aggregate.hs_color

    @property
    def xy_color(self) -> tuple[float, float] | None:
        """Average XY color of the members that are on and report one, or None."""
        return self._aggregate.xy_color

    @property
    def color_temp_kelvin(self) -> int | None:
        """Average color temperature that members report while on, or None."""
        return self._aggregate.color_temp_kelvin

    @property
    def min_color_temp_kelvin(self) -> int:
        """Lowest color temperature limit of any member, or HA's default."""
        return self._aggregate.min_color_temp_kelvin

    @property
    def max_color_temp_kelvin(self) -> int:
        """Highest color temperature limit of any member, or HA's default."""
        return self._aggregate.max_color_temp_kelvin
