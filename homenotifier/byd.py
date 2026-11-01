"""Fetch BYD vehicle telemetry (battery percentage) with fail-fast error handling."""

from __future__ import annotations

import asyncio
import logging

from pybyd import BydClient, BydConfig
from pybyd.models.realtime import VehicleRealtimeData

from .config import settings

log = logging.getLogger(__name__)

_cached_vin: str | None = None


def _build_config() -> BydConfig:
    if not settings.byd_username or not settings.byd_password:
        raise RuntimeError(
            "BYD_USERNAME and BYD_PASSWORD must be configured (in .env or ~/.bashrc)"
        )
    return BydConfig.from_env(
        username=settings.byd_username,
        password=settings.byd_password,
        base_url=settings.byd_base_url,
        country_code=settings.byd_country_code,
    )


async def _resolve_vin(client: BydClient) -> str:
    global _cached_vin
    if settings.byd_vin:
        return settings.byd_vin
    if _cached_vin:
        return _cached_vin

    vehicles = await asyncio.wait_for(client.get_vehicles(), timeout=20)
    if not vehicles:
        raise RuntimeError("No BYD vehicles found on account")
    _cached_vin = vehicles[0].vin
    return _cached_vin


async def verify() -> str:
    """Fail-fast startup check: authenticate with BYD cloud and verify vehicle access."""
    global _cached_vin
    config = _build_config()
    async with BydClient(config) as client:
        vehicles = await asyncio.wait_for(client.get_vehicles(), timeout=20)
        if not vehicles:
            raise RuntimeError("No BYD vehicles found on account")
        if settings.byd_vin:
            matching = [v for v in vehicles if v.vin == settings.byd_vin]
            if not matching:
                available = ", ".join(v.vin for v in vehicles)
                raise RuntimeError(
                    f"Configured BYD_VIN {settings.byd_vin!r} not found on account "
                    f"(available: {available})"
                )
            vin = settings.byd_vin
        else:
            vin = vehicles[0].vin

        _cached_vin = vin
        log.info("BYD verified (VIN: %s)", vin)
        return vin


async def get_battery_percentage() -> float:
    """Fetch the live battery percentage for the BYD vehicle. Raises on any failure."""
    config = _build_config()
    async with BydClient(config) as client:
        vin = await _resolve_vin(client)
        realtime = await asyncio.wait_for(client.get_vehicle_realtime(vin), timeout=45)

        if not VehicleRealtimeData.is_ready_raw(realtime.raw):
            raise RuntimeError(
                f"BYD realtime telemetry not ready for VIN {vin} (vehicle offline or timed out)"
            )

        percent = (
            realtime.elec_percent
            if realtime.elec_percent is not None
            else realtime.power_battery
        )
        if percent is None:
            raise RuntimeError(
                f"BYD realtime data did not contain battery percentage for VIN {vin}"
            )

        value = float(percent)
        log.info("BYD battery percentage: %.0f%% (VIN: %s)", value, vin)
        return value
