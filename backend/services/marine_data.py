import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy import func
from sqlalchemy.orm import Session

from connectors.base import BaseMarineDataProvider
from connectors.copernicus import CopernicusProvider
from connectors.fallback import FallbackMarineProvider
from connectors.imd import IMDProvider
from connectors.incois import INCOISProvider
from models.earth_observation import EarthObservation
from models.marine import MarineObservation
from models.weather import WeatherObservation
from schemas.marine_provider import (
    DataFreshnessStatus,
    DataQualityStatus,
    MarineDataType,
    MultiSourceMarineResponse,
    NormalizedMarineRecord,
    ProviderHealthResponse,
    ProviderResponse,
    ProviderStatus,
    RegionalMarineBulletin,
)
from services.freshness import evaluate_parameter_freshness
from services.location import LocationService
from services.validation import DataValidator

logger = logging.getLogger(__name__)


class MarineDataService:
    """
    Unified, provider-independent Marine Data Foundation Service for OCEANIS.
    
    Responsibilities:
    1. Multi-source provider orchestration (INCOIS, IMD, Copernicus, Fallback).
    2. Physical validation gatekeeping (DataValidator) before database storage.
    3. Fine-grained parameter freshness evaluation.
    4. Provenance preservation: Every observation retains source attribution and validity window.
    5. Clean separation between live telemetry, models, warnings, and demo data.
    6. Downstream agent integration gateway.
    """

    def __init__(
        self,
        providers: Optional[Dict[str, BaseMarineDataProvider]] = None,
    ):
        self.providers: Dict[str, BaseMarineDataProvider] = providers or {
            "INCOIS": INCOISProvider(),
            "IMD": IMDProvider(),
            "Copernicus": CopernicusProvider(),
            "Fallback": FallbackMarineProvider(),
        }

    def get_provider_health(self) -> List[ProviderHealthResponse]:
        """
        Reports status, credentials readiness, and health for all registered data providers.
        """
        results: List[ProviderHealthResponse] = []
        for name, provider in self.providers.items():
            results.append(provider.check_health())
        return results

    def fetch_marine_intelligence(
        self,
        latitude: float,
        longitude: float,
        variables: Optional[List[str]] = None,
        db: Optional[Session] = None,
        save_to_db: bool = True,
        now: Optional[datetime] = None,
        location_name: Optional[str] = None,
        use_cache: bool = True,
    ) -> MultiSourceMarineResponse:
        """
        Queries registered marine providers for coordinates, validates physics,
        evaluates freshness, optionally persists observations, and returns
        the normalized multi-source payload.
        """
        current_time = now or datetime.now(timezone.utc)
        current_iso = current_time.isoformat()

        # Step 1: Geographic & Coastal Bound Verification
        location_val = LocationService.validate_coordinates(
            latitude, longitude, custom_name=location_name
        )
        resolved_name = location_name or location_val.location_name
        is_coastal = location_val.is_coastal or location_val.is_marine

        if not is_coastal or location_val.status == "INLAND":
            logger.info(f"Coordinates ({latitude}, {longitude}) are inland ({location_val.distance_to_coast_km:.1f} km from coast). Blocking marine data.")
            return MultiSourceMarineResponse(
                latitude=latitude,
                longitude=longitude,
                location_name=resolved_name,
                is_coastal=False,
                primary_source="OCEANIS PostGIS Boundary Engine",
                records=[],
                provider_statuses={"ALL": ProviderStatus.NO_DATA},
                generated_at=current_iso,
                warnings=[
                    f"Inland location detected ({location_val.distance_to_coast_km:.0f} km from nearest coast). "
                    "Physical oceanographic parameters are blocked to prevent false marine readings."
                ],
            )

        # Step 1.5: Cache-First Serving from PostgreSQL
        if use_cache and db is not None and len(self.providers) >= 3:
            cached_records = self._check_database_cache(db, latitude, longitude, current_time, list(self.providers.keys()))
            if cached_records:
                logger.debug(f"Serving {len(cached_records)} fresh marine records from PostgreSQL cache for ({latitude}, {longitude})")
                primary_src = cached_records[0].source
                prov_statuses = {k: ProviderStatus.HEALTHY for k in self.providers.keys()}
                prov_statuses["DATABASE_CACHE"] = ProviderStatus.HEALTHY
                return MultiSourceMarineResponse(
                    latitude=latitude,
                    longitude=longitude,
                    location_name=resolved_name,
                    is_coastal=True,
                    primary_source=f"{primary_src} (Database Cache)",
                    records=cached_records,
                    provider_statuses=prov_statuses,
                    generated_at=current_iso,
                    warnings=[],
                )

        # Step 2: Query Providers
        collected_records: List[NormalizedMarineRecord] = []
        collected_regional_bulletins: List[RegionalMarineBulletin] = []
        provider_statuses: Dict[str, ProviderStatus] = {}
        primary_source: Optional[str] = None

        # Preferred order: INCOIS -> Copernicus -> IMD -> Fallback
        priority_keys = ["INCOIS", "Copernicus", "IMD", "Fallback"]

        for key in priority_keys:
            provider = self.providers.get(key)
            if not provider:
                continue

            try:
                res: ProviderResponse = provider.fetch_marine_data(
                    latitude=latitude,
                    longitude=longitude,
                    variables=variables,
                )
                provider_statuses[key] = res.status

                if res.status == ProviderStatus.HEALTHY and res.regional_bulletins:
                    collected_regional_bulletins.extend(res.regional_bulletins)
                    if not primary_source:
                        primary_source = provider.provider_name

                if res.status == ProviderStatus.HEALTHY and res.records:
                    # Validate incoming records
                    valid_recs, rejected = DataValidator.filter_and_validate_records(res.records)
                    
                    if rejected:
                        for rec, reason in rejected:
                            logger.warning(
                                f"Rejected record from {rec.source} for {rec.parameter}={rec.value}: {reason}"
                            )

                    # Update freshness for validated records
                    for rec in valid_recs:
                        valid_dt = datetime.fromisoformat(rec.valid_time.replace("Z", "+00:00"))
                        rec.freshness_status = evaluate_parameter_freshness(
                            timestamp=valid_dt,
                            parameter=rec.parameter,
                            provider=rec.source,
                            current_time=current_time,
                        )

                    if valid_recs:
                        collected_records.extend(valid_recs)
                        if not primary_source:
                            primary_source = provider.provider_name

            except Exception as exc:
                logger.error(f"Provider {key} encountered unhandled exception: {exc}", exc_info=True)
                provider_statuses[key] = ProviderStatus.UNAVAILABLE

        # Step 2.5: Ingest or synchronize Earth Observation satellite bio-optics dynamically
        if db is not None:
            try:
                from ingestion.earth_observation import EarthObservationIngestionService
                eo_svc = EarthObservationIngestionService()
                eo_res = eo_svc.ingest(db=db, latitude=latitude, longitude=longitude, use_cache=True)
                if eo_res and "measurements" in eo_res:
                    eo_m = eo_res["measurements"]
                    chl_val = eo_m.get("chlorophyll_a_mg_m3")
                    if chl_val is not None and not any(r.parameter == "chlorophyll_a" for r in collected_records):
                        obs_time_str = eo_res.get("observed_at", current_iso)
                        valid_eo_dt = datetime.fromisoformat(obs_time_str.replace("Z", "+00:00"))
                        eo_p_freshness = evaluate_parameter_freshness(
                            timestamp=valid_eo_dt,
                            parameter="chlorophyll_a",
                            provider=eo_res.get("source", "Copernicus"),
                            current_time=current_time,
                        )
                        collected_records.append(
                            NormalizedMarineRecord(
                                parameter="chlorophyll_a",
                                value=chl_val,
                                unit="mg/m3",
                                latitude=latitude,
                                longitude=longitude,
                                valid_time=obs_time_str,
                                retrieved_at=eo_res.get("retrieved_at", current_iso),
                                source=eo_res.get("source", "Copernicus Marine / Sentinel-3 EO"),
                                data_type=MarineDataType.OBSERVED,
                                freshness_status=eo_p_freshness,
                                quality_status=DataQualityStatus.VALIDATED,
                                confidence=0.95,
                                metadata={"persisted_by_eo_service": True},
                            )
                        )
                    colour_val = eo_m.get("ocean_colour")
                    if colour_val and not any(r.parameter == "ocean_colour" for r in collected_records):
                        collected_records.append(
                            NormalizedMarineRecord(
                                parameter="ocean_colour",
                                value=None,
                                text_value=colour_val,
                                unit="classification",
                                latitude=latitude,
                                longitude=longitude,
                                valid_time=eo_res.get("observed_at", current_iso),
                                retrieved_at=eo_res.get("retrieved_at", current_iso),
                                source=eo_res.get("source", "Copernicus Marine / Sentinel-3 EO"),
                                data_type=MarineDataType.OBSERVED,
                                freshness_status=DataFreshnessStatus.FRESH,
                                quality_status=DataQualityStatus.VALIDATED,
                                confidence=0.95,
                                metadata={"ocean_colour": colour_val, "persisted_by_eo_service": True},
                            )
                        )
            except Exception as eo_err:
                logger.warning(f"Dynamic Earth Observation sync encountered error at ({latitude}, {longitude}): {eo_err}")

        # Step 3: Persist Validated Records to PostgreSQL (if DB session provided)
        if db is not None and save_to_db and collected_records:
            self._persist_records(db, latitude, longitude, collected_records, current_time)

        return MultiSourceMarineResponse(
            latitude=latitude,
            longitude=longitude,
            location_name=resolved_name,
            is_coastal=True,
            primary_source=primary_source,
            records=collected_records,
            regional_bulletins=collected_regional_bulletins,
            provider_statuses=provider_statuses,
            generated_at=current_iso,
            warnings=[] if (collected_records or collected_regional_bulletins) else ["No live marine telemetry available for active coordinates."],
        )

    def _check_database_cache(
        self,
        db: Session,
        latitude: float,
        longitude: float,
        current_time: datetime,
        allowed_sources: Optional[List[str]] = None,
    ) -> Optional[List[NormalizedMarineRecord]]:
        """Checks PostgreSQL for fresh validated observations for coordinates."""
        from datetime import timedelta
        q = db.query(MarineObservation).filter(
            func.abs(MarineObservation.latitude - latitude) < 0.08,
            func.abs(MarineObservation.longitude - longitude) < 0.08,
            MarineObservation.observed_at <= current_time + timedelta(minutes=5),
        )
        if allowed_sources and len(allowed_sources) < 4:
            # Match allowed provider prefixes
            conds = [MarineObservation.source.ilike(f"%{s}%") for s in allowed_sources]
            from sqlalchemy import or_
            q = q.filter(or_(*conds))

        cached_marine = q.order_by(MarineObservation.observed_at.desc()).first()

        if not cached_marine or not cached_marine.observed_at:
            return None

        freshness_wh = evaluate_parameter_freshness(
            timestamp=cached_marine.observed_at,
            parameter="wave_height",
            provider=cached_marine.source,
            current_time=current_time,
        )

        if freshness_wh not in (DataFreshnessStatus.FRESH, DataFreshnessStatus.AGING):
            return None

        records: List[NormalizedMarineRecord] = []
        observed_iso = cached_marine.observed_at.isoformat()
        retrieved_iso = (cached_marine.created_at or cached_marine.observed_at).isoformat()
        src = cached_marine.source or "OCEANIS Database Cache"

        param_map = [
            ("wave_height", cached_marine.wave_height_m, "m"),
            ("wave_direction", cached_marine.wave_direction_deg, "deg"),
            ("wave_period", cached_marine.wave_period_s, "s"),
            ("swell_wave_height", cached_marine.swell_wave_height_m, "m"),
            ("swell_wave_direction", cached_marine.swell_wave_direction_deg, "deg"),
            ("swell_wave_period", cached_marine.swell_wave_period_s, "s"),
            ("wind_wave_height", cached_marine.wind_wave_height_m, "m"),
            ("ocean_current_velocity", cached_marine.ocean_current_velocity_kmh, "km/h"),
            ("ocean_current_direction", cached_marine.ocean_current_direction_deg, "deg"),
            ("sea_surface_temperature", cached_marine.sea_surface_temperature_c, "C"),
            ("salinity", cached_marine.salinity_psu, "psu"),
        ]

        for param_name, val, unit in param_map:
            if val is not None:
                p_freshness = evaluate_parameter_freshness(
                    timestamp=cached_marine.observed_at,
                    parameter=param_name,
                    provider=src,
                    current_time=current_time,
                )
                records.append(
                    NormalizedMarineRecord(
                        parameter=param_name,
                        value=val,
                        unit=unit,
                        latitude=latitude,
                        longitude=longitude,
                        valid_time=observed_iso,
                        retrieved_at=retrieved_iso,
                        source=src,
                        data_type=MarineDataType.OBSERVED,
                        freshness_status=p_freshness,
                        quality_status=DataQualityStatus.VALIDATED,
                        confidence=0.95,
                    )
                )

        cached_wx = (
            db.query(WeatherObservation)
            .filter(
                func.abs(WeatherObservation.latitude - latitude) < 0.08,
                func.abs(WeatherObservation.longitude - longitude) < 0.08,
            )
            .order_by(WeatherObservation.observed_at.desc())
            .first()
        )
        if cached_wx and cached_wx.observed_at:
            wx_iso = cached_wx.observed_at.isoformat()
            wx_src = cached_wx.source or src
            wx_map = [
                ("temperature", cached_wx.temperature_c, "C"),
                ("relative_humidity", cached_wx.humidity_percent, "%"),
                ("wind_speed", cached_wx.wind_speed_kmh, "km/h"),
                ("wind_direction", cached_wx.wind_direction_deg, "deg"),
                ("precipitation", cached_wx.precipitation_mm, "mm"),
            ]
            for param_name, val, unit in wx_map:
                if val is not None:
                    p_freshness = evaluate_parameter_freshness(
                        timestamp=cached_wx.observed_at,
                        parameter=param_name,
                        provider=wx_src,
                        current_time=current_time,
                    )
                    records.append(
                        NormalizedMarineRecord(
                            parameter=param_name,
                            value=val,
                            unit=unit,
                            latitude=latitude,
                            longitude=longitude,
                            valid_time=wx_iso,
                            retrieved_at=retrieved_iso,
                            source=wx_src,
                            data_type=MarineDataType.OBSERVED,
                            freshness_status=p_freshness,
                            quality_status=DataQualityStatus.VALIDATED,
                            confidence=0.90,
                        )
                    )

        cached_eo = (
            db.query(EarthObservation)
            .filter(
                func.abs(EarthObservation.latitude - latitude) < 0.08,
                func.abs(EarthObservation.longitude - longitude) < 0.08,
                EarthObservation.chlorophyll_a_mg_m3.isnot(None),
                EarthObservation.source.ilike("%Sentinel-3%"),
            )
            .order_by(EarthObservation.retrieved_at.desc(), EarthObservation.observed_at.desc())
            .first()
        )
        if cached_eo and cached_eo.observed_at:
            obs_eo_dt = cached_eo.observed_at if cached_eo.observed_at.tzinfo else cached_eo.observed_at.replace(tzinfo=timezone.utc)
            eo_freshness = evaluate_parameter_freshness(
                timestamp=obs_eo_dt,
                parameter="chlorophyll_a",
                provider=cached_eo.source or "Copernicus",
                current_time=current_time,
            )
            if eo_freshness in (DataFreshnessStatus.FRESH, DataFreshnessStatus.AGING):
                eo_iso = obs_eo_dt.isoformat()
                eo_retrieved_iso = (cached_eo.retrieved_at or cached_eo.observed_at).isoformat()
                eo_src = cached_eo.source or "Copernicus Marine / Sentinel-3 EO"
                if cached_eo.chlorophyll_a_mg_m3 is not None:
                    records.append(
                        NormalizedMarineRecord(
                            parameter="chlorophyll_a",
                            value=cached_eo.chlorophyll_a_mg_m3,
                            unit="mg/m3",
                            latitude=cached_eo.latitude,
                            longitude=cached_eo.longitude,
                            valid_time=eo_iso,
                            retrieved_at=eo_retrieved_iso,
                            source=eo_src,
                            data_type=MarineDataType.OBSERVED,
                            freshness_status=eo_freshness,
                            quality_status=DataQualityStatus.VALIDATED,
                            confidence=0.95,
                        )
                    )
                if cached_eo.ocean_colour:
                    records.append(
                        NormalizedMarineRecord(
                            parameter="ocean_colour",
                            value=None,
                            text_value=cached_eo.ocean_colour,
                            unit="classification",
                            latitude=cached_eo.latitude,
                            longitude=cached_eo.longitude,
                            valid_time=eo_iso,
                            retrieved_at=eo_retrieved_iso,
                            source=eo_src,
                            data_type=MarineDataType.OBSERVED,
                            freshness_status=eo_freshness,
                            quality_status=DataQualityStatus.VALIDATED,
                            confidence=0.95,
                            metadata={"ocean_colour": cached_eo.ocean_colour},
                        )
                    )

        return records if records else None

    def _persist_records(
        self,
        db: Session,
        latitude: float,
        longitude: float,
        records: List[NormalizedMarineRecord],
        current_time: datetime,
    ) -> None:
        """Groups normalized records by domain model and stores them in PostgreSQL with de-duplication."""
        marine_by_source: Dict[str, Dict[str, Any]] = {}
        marine_time_by_source: Dict[str, datetime] = {}
        weather_by_source: Dict[str, Dict[str, Any]] = {}
        weather_time_by_source: Dict[str, datetime] = {}
        eo_map: Dict[str, Any] = {}
        eo_source: Optional[str] = None
        eo_valid_time: Optional[datetime] = None
        valid_time = current_time

        marine_param_columns = {
            "wave_height": "wave_height_m",
            "wave_direction": "wave_direction_deg",
            "wave_period": "wave_period_s",
            "swell_wave_height": "swell_wave_height_m",
            "swell_wave_direction": "swell_wave_direction_deg",
            "swell_wave_period": "swell_wave_period_s",
            "wind_wave_height": "wind_wave_height_m",
            "wind_wave_direction": "wind_wave_direction_deg",
            "wind_wave_period": "wind_wave_period_s",
            "ocean_current_velocity": "ocean_current_velocity_kmh",
            "ocean_current_direction": "ocean_current_direction_deg",
            "sea_surface_temperature": "sea_surface_temperature_c",
            "salinity": "salinity_psu",
        }
        weather_param_columns = {
            "temperature": "temperature_c",
            "relative_humidity": "humidity_percent",
            "wind_speed": "wind_speed_kmh",
            "wind_direction": "wind_direction_deg",
            "precipitation": "precipitation_mm",
        }

        for rec in records:
            rec_valid_time = current_time
            if rec.valid_time:
                try:
                    if "T" in str(rec.valid_time):
                        rec_valid_time = datetime.fromisoformat(str(rec.valid_time).replace("Z", "+00:00"))
                    elif len(str(rec.valid_time).split()) == 2:
                        rec_valid_time = datetime.strptime(str(rec.valid_time), "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
                    valid_time = rec_valid_time
                except Exception:
                    pass

            rec_source = (rec.source or "").strip() or "OCEANIS Marine Data Service"
            rec_meta = rec.metadata or {}
            rec_source_upper = rec_source.upper()
            is_genuine_eo_record = (
                ("SENTINEL" in rec_source_upper or " EO" in rec_source_upper)
                and "DATABASE CACHE" not in rec_source_upper
                and not rec_meta.get("persisted_by_eo_service")
            )

            marine_col = marine_param_columns.get(rec.parameter)
            if marine_col is not None and rec.value is not None:
                marine_by_source.setdefault(rec_source, {})[marine_col] = rec.value
                marine_time_by_source[rec_source] = rec_valid_time
                if rec.parameter == "sea_surface_temperature" and is_genuine_eo_record:
                    eo_map["sea_surface_temperature_c"] = rec.value
                    eo_source = rec_source
                    eo_valid_time = rec_valid_time
            elif rec.parameter == "chlorophyll_a":
                if is_genuine_eo_record:
                    eo_map["chlorophyll_a_mg_m3"] = rec.value
                    eo_source = rec_source
                    eo_valid_time = rec_valid_time

            weather_col = weather_param_columns.get(rec.parameter)
            if weather_col is not None and rec.value is not None:
                weather_by_source.setdefault(rec_source, {})[weather_col] = rec.value
                weather_time_by_source[rec_source] = rec_valid_time

        try:
            # 1. Save / Update MarineObservation per actual source (with duplicate protection)
            from datetime import timedelta
            for primary_src, wave_map in marine_by_source.items():
                src_valid_time = marine_time_by_source.get(primary_src, valid_time)
                time_min = src_valid_time - timedelta(minutes=30)
                time_max = src_valid_time + timedelta(minutes=30)
                existing_marine = (
                    db.query(MarineObservation)
                    .filter(
                        MarineObservation.latitude == latitude,
                        MarineObservation.longitude == longitude,
                        MarineObservation.source == primary_src,
                        MarineObservation.observed_at.between(time_min, time_max),
                    )
                    .first()
                )

                if existing_marine:
                    for k, v in wave_map.items():
                        if v is not None:
                            setattr(existing_marine, k, v)
                    existing_marine.updated_at = datetime.now(timezone.utc)
                else:
                    marine_obs = MarineObservation(
                        latitude=latitude,
                        longitude=longitude,
                        observed_at=src_valid_time,
                        wave_height_m=wave_map.get("wave_height_m"),
                        wave_direction_deg=wave_map.get("wave_direction_deg"),
                        wave_period_s=wave_map.get("wave_period_s"),
                        swell_wave_height_m=wave_map.get("swell_wave_height_m"),
                        swell_wave_direction_deg=wave_map.get("swell_wave_direction_deg"),
                        swell_wave_period_s=wave_map.get("swell_wave_period_s"),
                        wind_wave_height_m=wave_map.get("wind_wave_height_m"),
                        wind_wave_direction_deg=wave_map.get("wind_wave_direction_deg"),
                        wind_wave_period_s=wave_map.get("wind_wave_period_s"),
                        ocean_current_velocity_kmh=wave_map.get("ocean_current_velocity_kmh"),
                        ocean_current_direction_deg=wave_map.get("ocean_current_direction_deg"),
                        sea_surface_temperature_c=wave_map.get("sea_surface_temperature_c"),
                        salinity_psu=wave_map.get("salinity_psu"),
                        source=primary_src,
                        data_type="OBSERVATION",
                        quality_flag="VALIDATED",
                    )
                    db.add(marine_obs)

            # 2. Save / Update WeatherObservation per actual source
            for wx_src, weather_map in weather_by_source.items():
                wx_valid_time = weather_time_by_source.get(wx_src, valid_time)
                existing_weather = (
                    db.query(WeatherObservation)
                    .filter(
                        WeatherObservation.latitude == latitude,
                        WeatherObservation.longitude == longitude,
                        WeatherObservation.observed_at == wx_valid_time,
                        WeatherObservation.source == wx_src,
                    )
                    .first()
                )
                if existing_weather:
                    for k, v in weather_map.items():
                        if v is not None:
                            setattr(existing_weather, k, v)
                    existing_weather.updated_at = datetime.now(timezone.utc)
                else:
                    weather_obs = WeatherObservation(
                        latitude=latitude,
                        longitude=longitude,
                        observed_at=wx_valid_time,
                        temperature_c=weather_map.get("temperature_c"),
                        humidity_percent=weather_map.get("humidity_percent"),
                        wind_speed_kmh=weather_map.get("wind_speed_kmh"),
                        wind_direction_deg=weather_map.get("wind_direction_deg"),
                        precipitation_mm=weather_map.get("precipitation_mm"),
                        source=wx_src,
                    )
                    db.add(weather_obs)

            # 3. Save / Update EarthObservation (genuine satellite EO records only, preserving actual EO source)
            if eo_map and eo_source and (eo_map.get("chlorophyll_a_mg_m3") is not None or eo_map.get("sea_surface_temperature_c") is not None):
                effective_eo_time = eo_valid_time or valid_time
                existing_eo = (
                    db.query(EarthObservation)
                    .filter(
                        EarthObservation.latitude == latitude,
                        EarthObservation.longitude == longitude,
                        EarthObservation.observed_at == effective_eo_time,
                        EarthObservation.source == eo_source,
                    )
                    .first()
                )
                if existing_eo:
                    for k, v in eo_map.items():
                        if v is not None:
                            setattr(existing_eo, k, v)
                    existing_eo.retrieved_at = current_time
                    existing_eo.updated_at = datetime.now(timezone.utc)
                else:
                    eo_obs = EarthObservation(
                        latitude=latitude,
                        longitude=longitude,
                        observed_at=effective_eo_time,
                        retrieved_at=current_time,
                        source=eo_source,
                        product_type="BIO_OPTICS_AND_THERMAL",
                        satellite_platform="Sentinel-3 / CMEMS",
                        sensor_instrument="OLCI / SLSTR",
                        sea_surface_temperature_c=eo_map.get("sea_surface_temperature_c"),
                        chlorophyll_a_mg_m3=eo_map.get("chlorophyll_a_mg_m3"),
                        data_type="SATELLITE_DIRECT",
                        quality_flag="VALIDATED",
                    )
                    db.add(eo_obs)

            db.commit()
        except Exception as err:
            db.rollback()
            logger.error(f"Failed to persist marine records: {err}", exc_info=True)
