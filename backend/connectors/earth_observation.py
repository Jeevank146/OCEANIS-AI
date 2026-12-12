import os
import math
import logging
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple
import requests
import numpy as np
from dotenv import load_dotenv

from connectors.base import BaseDataConnector, BaseMarineDataProvider
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    NormalizedMarineRecord,
    ProviderResponse,
    ProviderStatus,
)

logger = logging.getLogger(__name__)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BACKEND_DIR, ".env"), override=False)


def _first_non_empty(*values: Optional[str]) -> Optional[str]:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _normalize_utc_iso(raw_time: Any, fallback_iso: str) -> str:
    if raw_time is None:
        return fallback_iso
    if hasattr(raw_time, "to_pydatetime"):
        try:
            raw_time = raw_time.to_pydatetime()
        except Exception:
            pass
    if isinstance(raw_time, datetime):
        if raw_time.tzinfo is None:
            return raw_time.replace(tzinfo=timezone.utc).isoformat()
        return raw_time.astimezone(timezone.utc).isoformat()
    raw_str = str(raw_time).strip()
    if not raw_str or raw_str.lower() in ("nat", "none", "nan"):
        return fallback_iso
    try:
        parsed = datetime.fromisoformat(raw_str.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        else:
            parsed = parsed.astimezone(timezone.utc)
        return parsed.isoformat()
    except ValueError:
        return fallback_iso


def classify_ocean_colour(chl_value: Optional[float]) -> Optional[str]:
    """
    Classifies ocean optical water type and bio-optical colour category
    based on satellite-derived surface Chlorophyll-a concentration (mg/m^3).
    """
    if chl_value is None or np.isnan(chl_value):
        return None
    if chl_value < 0.1:
        return "Deep Blue (Oligotrophic / Ultra-Clear)"
    elif chl_value < 0.5:
        return "Blue (Low Chlorophyll / High Clarity)"
    elif chl_value < 1.5:
        return "Blue-Green (Mesotrophic / Productive Coastal)"
    elif chl_value < 4.0:
        return "Greenish (Eutrophic / Active Plankton Growth)"
    else:
        return "Dark Green / Turbid (Hyper-Eutrophic / Algal Bloom)"


class EarthObservationConnector(BaseDataConnector):
    """
    Production Earth Observation (EO) connector integrating official Copernicus Marine
    multi-mission satellite ocean colour telemetry (Sentinel-3A/B OLCI, Suomi-NPP VIIRS,
    Aqua MODIS) alongside atmospheric radiation and Sea Surface Temperature (SST).
    """

    source_name: str = "Copernicus Marine / Sentinel-3 EO"
    FALLBACK_SOURCE_NAME: str = "Open-Meteo (Atmospheric/Marine Assimilation)"
    DATASET_ID: str = "cmems_obs-oc_glo_bgc-plankton_nrt_l4-gapfree-multi-4km_P1D"
    PRODUCT_URL: str = "https://data.marine.copernicus.eu/product/OCEANCOLOUR_GLO_BGC_L4_NRT_009_102"
    ATMOSPHERE_URL: str = "https://api.open-meteo.com/v1/forecast"
    MARINE_URL: str = "http://marine-api.open-meteo.com/v1/marine"
    CHL_VARIABLES: Tuple[str, ...] = ("CHL", "CHL_uncertainty", "flags")

    def __init__(
        self,
        username: Optional[str] = None,
        password: Optional[str] = None,
        timeout_seconds: int = 25,
        enabled: Optional[bool] = None,
    ):
        self.username = (
            _first_non_empty(username)
            if username is not None
            else _first_non_empty(
                os.getenv("COPERNICUS_USERNAME"),
                os.getenv("COPERNICUSMARINE_SERVICE_USERNAME"),
            )
        )
        self.password = (
            _first_non_empty(password)
            if password is not None
            else _first_non_empty(
                os.getenv("COPERNICUS_PASSWORD"),
                os.getenv("COPERNICUSMARINE_SERVICE_PASSWORD"),
            )
        )
        self.timeout = timeout_seconds
        if enabled is None:
            self.enabled = os.getenv("COPERNICUS_ENABLED", "true").strip().lower() in (
                "true",
                "1",
                "yes",
            )
        else:
            self.enabled = bool(enabled)

        self.atmosphere_url = (
            _first_non_empty(os.getenv("FALLBACK_WEATHER_API_URL"))
            or self.ATMOSPHERE_URL
        )
        self.marine_url = (
            _first_non_empty(os.getenv("FALLBACK_MARINE_API_URL"))
            or self.MARINE_URL
        )

    @property
    def is_configured(self) -> bool:
        return bool(self.enabled and self.username and self.password)

    def fetch(
        self,
        latitude: float,
        longitude: float,
        product_type: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """
        Fetches satellite Chlorophyll-a from Copernicus Marine and atmospheric/SST telemetry.
        """
        if not (-90.0 <= latitude <= 90.0 and -180.0 <= longitude <= 180.0):
            raise ValueError(f"Invalid coordinates: latitude={latitude}, longitude={longitude}")
        
        now = datetime.now(timezone.utc)
        retrieved_at_iso = now.isoformat()

        raw_result: Dict[str, Any] = {
            "latitude": latitude,
            "longitude": longitude,
            "product_type": product_type or "SST_AND_OPTICAL",
            "chlorophyll": {},
            "atmosphere": {},
            "marine": {},
            "retrieved_at": retrieved_at_iso,
        }

        # 1. Fetch satellite Chlorophyll-a from Copernicus Marine if enabled and configured
        if self.is_configured:
            try:
                import copernicusmarine
                import pandas as pd

                start_date = (now - timedelta(days=5)).strftime("%Y-%m-%d")
                end_date = now.strftime("%Y-%m-%d")

                ds = copernicusmarine.open_dataset(
                    dataset_id=self.DATASET_ID,
                    variables=list(self.CHL_VARIABLES),
                    minimum_latitude=latitude - 0.15,
                    maximum_latitude=latitude + 0.15,
                    minimum_longitude=longitude - 0.15,
                    maximum_longitude=longitude + 0.15,
                    start_datetime=start_date,
                    end_datetime=end_date,
                    username=self.username,
                    password=self.password,
                )

                try:
                    lats = ds["latitude"].values
                    lons = ds["longitude"].values
                    times = ds["time"].values

                    if len(times) > 0:
                        # Select the latest time slice before materializing array values
                        latest_ds = ds.isel(time=-1)
                        latest_time_val = times[-1]
                        parsed_time = pd.to_datetime(latest_time_val)
                        valid_time_str = _normalize_utc_iso(parsed_time, fallback_iso=retrieved_at_iso)

                        slice_chl = latest_ds["CHL"].values
                        slice_flags = latest_ds["flags"].values if "flags" in latest_ds else None
                        slice_unc = latest_ds["CHL_uncertainty"].values if "CHL_uncertainty" in latest_ds else None

                        # Find nearest oceanic grid cell (not NaN and not flag==1)
                        best_cell = None
                        min_dist = float("inf")

                        for i, glat in enumerate(lats):
                            for j, glon in enumerate(lons):
                                val = slice_chl[i, j]
                                flag = slice_flags[i, j] if slice_flags is not None else 0
                                if not np.isnan(val) and flag != 1:  # Not land
                                    dist = (glat - latitude)**2 + (glon - longitude)**2
                                    if dist < min_dist:
                                        min_dist = dist
                                        best_cell = {
                                            "lat": float(glat),
                                            "lon": float(glon),
                                            "chl": float(val),
                                            "uncertainty": float(slice_unc[i, j]) if slice_unc is not None and not np.isnan(slice_unc[i, j]) else None,
                                            "observed_at": valid_time_str,
                                        }

                        if best_cell:
                            raw_result["chlorophyll"] = best_cell

                finally:
                    ds.close()

            except Exception as ce:
                logger.warning("Copernicus Chlorophyll retrieval error: %s", type(ce).__name__)
                raw_result["chlorophyll"] = {}

        ancillary_timeout = min(self.timeout, 10)

        # 2. Fetch ancillary atmospheric radiation and cloud cover from configured Open-Meteo Weather URL
        try:
            atmo_params = {
                "latitude": latitude,
                "longitude": longitude,
                "current": "cloud_cover,shortwave_radiation,direct_normal_irradiance",
                "timezone": "UTC",
            }
            atmo_resp = requests.get(self.atmosphere_url, params=atmo_params, timeout=ancillary_timeout)
            if atmo_resp.status_code == 200:
                raw_result["atmosphere"] = atmo_resp.json()
        except requests.RequestException as exc:
            logger.debug("Ancillary Open-Meteo weather request failed: %s", type(exc).__name__)

        # 3. Fetch ancillary sea surface temperature from configured Open-Meteo Marine URL
        try:
            marine_params = {
                "latitude": latitude,
                "longitude": longitude,
                "current": "sea_surface_temperature",
                "timezone": "UTC",
            }
            marine_resp = requests.get(self.marine_url, params=marine_params, timeout=ancillary_timeout)
            if marine_resp.status_code == 200:
                raw_result["marine"] = marine_resp.json()
        except requests.RequestException as exc:
            logger.debug("Ancillary Open-Meteo marine SST request failed: %s", type(exc).__name__)

        if not raw_result["chlorophyll"] and not raw_result["atmosphere"] and not raw_result["marine"]:
            raise requests.RequestException("Failed to retrieve EO metrics from upstream providers.")

        return raw_result

    def normalize(self, raw_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        Convert upstream raw EO data into a standard OCEANIS Earth Observation payload
        with explicit per-parameter source provenance (never misattributing Open-Meteo-only
        data as Sentinel-3 / Copernicus satellite observations).
        """
        chl_data = raw_data.get("chlorophyll", {})
        atmo_data = raw_data.get("atmosphere", {})
        marine_data = raw_data.get("marine", {})

        atmo_curr = atmo_data.get("current", {})
        marine_curr = marine_data.get("current", {})

        retrieved_at = _normalize_utc_iso(
            raw_data.get("retrieved_at"),
            fallback_iso=datetime.now(timezone.utc).isoformat(),
        )

        # Prefer satellite Chlorophyll observation time, then atmospheric/marine time, then retrieved_at
        raw_obs_time = chl_data.get("observed_at") or atmo_curr.get("time") or marine_curr.get("time")
        observed_at = _normalize_utc_iso(raw_obs_time, fallback_iso=retrieved_at)

        lat = chl_data.get("lat", raw_data.get("latitude"))
        lon = chl_data.get("lon", raw_data.get("longitude"))

        chl_val = round(chl_data["chl"], 3) if "chl" in chl_data and chl_data["chl"] is not None else None
        ocean_colour = classify_ocean_colour(chl_val)
        sst = marine_curr.get("sea_surface_temperature")
        cloud_cover = atmo_curr.get("cloud_cover")
        solar_rad = atmo_curr.get("shortwave_radiation")

        is_direct_satellite = chl_val is not None
        source = self.source_name if is_direct_satellite else self.FALLBACK_SOURCE_NAME
        data_type = "SATELLITE_DIRECT" if is_direct_satellite else "OBSERVATION_ASSIMILATION"
        quality_flag = "VALIDATED" if is_direct_satellite else "OPERATIONAL_QUALITY"
        satellite_platform = (
            "Sentinel-3A/B OLCI, Suomi-NPP VIIRS, Aqua MODIS (Copernicus-GlobColour L4 Multi-Mission)"
            if is_direct_satellite
            else None
        )
        sensor_instrument = (
            "OLCI, VIIRS, MODIS"
            if is_direct_satellite
            else "Open-Meteo NWP / Marine Assimilation"
        )
        source_url = self.PRODUCT_URL if is_direct_satellite else "https://open-meteo.com/en/docs"

        parameter_sources: Dict[str, str] = {}
        if chl_val is not None:
            parameter_sources["chlorophyll_a_mg_m3"] = self.source_name
            if ocean_colour is not None:
                parameter_sources["ocean_colour"] = self.source_name
        if sst is not None:
            parameter_sources["sea_surface_temperature_c"] = "Open-Meteo Marine"
        if cloud_cover is not None:
            parameter_sources["cloud_cover_percent"] = "Open-Meteo Weather"
        if solar_rad is not None:
            parameter_sources["solar_radiation_w_m2"] = "Open-Meteo Weather"

        return {
            "source": source,
            "product_type": raw_data.get("product_type", "SST_AND_OPTICAL"),
            "observed_at": observed_at,
            "retrieved_at": retrieved_at,
            "data_type": data_type,
            "quality_flag": quality_flag,
            "location": {
                "latitude": lat,
                "longitude": lon,
            },
            "measurements": {
                "sea_surface_temperature_c": float(sst) if sst is not None else None,
                "chlorophyll_a_mg_m3": chl_val,
                "ocean_colour": ocean_colour,
                "cloud_cover_percent": float(cloud_cover) if cloud_cover is not None else None,
                "solar_radiation_w_m2": float(solar_rad) if solar_rad is not None else None,
            },
            "metadata": {
                "satellite_platform": satellite_platform,
                "sensor_instrument": sensor_instrument,
                "dataset_id": self.DATASET_ID if is_direct_satellite else None,
                "source_url": source_url,
                "source_timezone": "UTC",
                "chl_uncertainty_percent": chl_data.get("uncertainty"),
                "parameter_sources": parameter_sources,
            },
        }

    def health_check(self) -> Dict[str, Any]:
        """
        Verify connector operational availability.
        """
        try:
            self.fetch(
                latitude=16.9891,
                longitude=82.2475,
                product_type="HEALTH_CHECK",
            )
            return {
                "source": self.source_name,
                "status": "healthy",
            }
        except Exception as exc:
            return {
                "source": self.source_name,
                "status": "unavailable",
                "error": str(exc),
            }
