from __future__ import annotations

import logging
from typing import Any

from datetime import datetime, timedelta, timezone
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .const import DEFAULT_UPDATE_INTERVAL, DOMAIN, CONF_API_KEY, CONF_LATITUDE, CONF_LONGITUDE, CONF_LANGUAGE
from .api import TwoGisWeatherClient


_LOGGER = logging.getLogger(__name__)


class TwoGisWeatherUpdateCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        api_key: str = entry.data[CONF_API_KEY]
        latitude: float = float(entry.data.get(CONF_LATITUDE, hass.config.latitude))
        longitude: float = float(entry.data.get(CONF_LONGITUDE, hass.config.longitude))
        language: str = entry.data.get(CONF_LANGUAGE, "en-US")
        self.client = TwoGisWeatherClient(hass, api_key, latitude, longitude, language)

        super().__init__(
            hass,
            _LOGGER,
            name=f"2GIS Weather ({latitude},{longitude})",
            update_interval=DEFAULT_UPDATE_INTERVAL,
        )

    async def _async_update_data(self) -> dict[str, Any]:
        try:
            raw = await self.client.async_get_current()
        except Exception as err:  # noqa: BLE001 - narrowed at integration time
            raise UpdateFailed(str(err)) from err

        if not raw:
            # Not modified: keep previous data
            return self.data or {}

        return _normalize_payload(raw)


def _mmhg_to_hpa(value: float | int | None) -> float | None:
    if value is None:
        return None
    return round(float(value) * 1.33322, 1)


def _tzinfo_from_offset(offset: str | None) -> timezone:
    if not offset:
        return timezone.utc
    sign = 1 if offset.startswith("+") else -1
    try:
        hours_str, mins_str = offset[1:].split(":", 1)
        hours = int(hours_str)
        minutes = int(mins_str)
    except Exception:  # noqa: BLE001
        return timezone.utc
    return timezone(sign * timedelta(hours=hours, minutes=minutes))


def _normalize_payload(data: dict[str, Any]) -> dict[str, Any]:
    from .icon_map import to_ha_condition  # local import to avoid circulars

    tzinfo = _tzinfo_from_offset(data.get("tz_offset"))
    cur = data.get("current", {})
    temp = (cur.get("temperature") or {})
    wind = (cur.get("wind") or {})
    pressure = (cur.get("pressure") or {})
    icon = cur.get("icon")
    time_of_day = cur.get("time_of_day")

    current: dict[str, Any] = {
        "temperature": temp.get("air"),
        "feels_like": temp.get("feels"),
        "wind_speed": wind.get("speed"),
        "wind_bearing": (wind.get("direction") or "").upper() or None,
        "pressure": _mmhg_to_hpa(pressure.get("value")),
        "description": cur.get("weather_description"),
        "icon": icon,
        "condition": to_ha_condition(icon, time_of_day),
    }

    hourly: list[dict[str, Any]] = []
    for item in data.get("forecast_hourly", []) or []:
        ts = item.get("date")
        icon_h = item.get("icon")
        temp_h = (item.get("temperature") or {}).get("air")
        if ts is None:
            continue
        dt = datetime.fromtimestamp(int(ts), tz=tzinfo)
        hourly.append(
            {
                "datetime": dt,
                "temperature": temp_h,
                "condition": to_ha_condition(icon_h, time_of_day),
            }
        )

    daily: list[dict[str, Any]] = []
    for item in data.get("forecast_daily", []) or []:
        ts = item.get("date")
        temps = item.get("temperature") or {}
        tmin = (temps.get("min") or {}).get("air")
        tmax = (temps.get("max") or {}).get("air")
        icon_d = item.get("icon")
        if ts is None:
            continue
        dt = datetime.fromtimestamp(int(ts), tz=tzinfo)
        daily.append(
            {
                "datetime": dt,
                "temperature": tmax,
                "templow": tmin,
                "condition": to_ha_condition(icon_d, time_of_day),
            }
        )

    return {
        "current": current,
        "hourly": hourly,
        "daily": daily,
        "tz_offset": data.get("tz_offset"),
    }


