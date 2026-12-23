"""Reusable Haversine distance and approximate delivery ETA estimation service."""

from dataclasses import dataclass
import math
from typing import Mapping

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import ValidationDomainError
from app.models.entities import Restaurant

EARTH_RADIUS_KM = 6371.0


@dataclass(frozen=True)
class EtaEstimate:
    """Structured approximate delivery ETA breakdown."""

    distance_km: float | None
    prep_minutes: int
    travel_minutes: int | None
    estimated_eta_minutes: int | None
    eta_source: str  # "origin_coordinates" | "city_center_estimate" | "unavailable"
    is_approximate: bool = True


def validate_coordinates(
    lat: float | None,
    lng: float | None,
) -> tuple[float | None, float | None]:
    """Validate optional latitude/longitude pair."""
    if lat is None and lng is None:
        return None, None
    if lat is None or lng is None:
        raise ValidationDomainError("Both origin_lat and origin_lng must be provided together.")
    if not (-90.0 <= lat <= 90.0):
        raise ValidationDomainError("origin_lat must be between -90 and 90 degrees.")
    if not (-180.0 <= lng <= 180.0):
        raise ValidationDomainError("origin_lng must be between -180 and 180 degrees.")
    return float(lat), float(lng)


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Compute great-circle distance in kilometers between two coordinates using Haversine."""
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lng2 - lng1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))
    return EARTH_RADIUS_KM * c


def compute_city_centers(db: Session) -> dict[str, tuple[float, float]]:
    """Compute deterministic city-centre reference coordinates from dataset restaurants.

    Uses the arithmetic mean of latitude/longitude for restaurants in each city so no
    customer coordinates are fabricated when origin coordinates are omitted.
    """
    rows = db.execute(
        select(
            Restaurant.city,
            func.avg(Restaurant.latitude),
            func.avg(Restaurant.longitude),
        )
        .where(
            Restaurant.city != "",
            Restaurant.latitude.is_not(None),
            Restaurant.longitude.is_not(None),
        )
        .group_by(Restaurant.city)
    ).all()
    centers: dict[str, tuple[float, float]] = {}
    for city, avg_lat, avg_lng in rows:
        if city and avg_lat is not None and avg_lng is not None:
            centers[str(city).strip().lower()] = (float(avg_lat), float(avg_lng))
    return centers


def estimate_delivery_eta(
    restaurant: Restaurant,
    *,
    prep_minutes: int | None = None,
    origin_lat: float | None = None,
    origin_lng: float | None = None,
    city_centers: Mapping[str, tuple[float, float]] | None = None,
    speed_kmh: float | None = None,
) -> EtaEstimate:
    """Estimate approximate delivery ETA = prep_minutes + ceil(distance_km / speed_kmh * 60)."""
    resolved_speed = speed_kmh if speed_kmh is not None else get_settings().default_delivery_speed_kmh
    if resolved_speed <= 0:
        raise ValidationDomainError("Delivery speed must be greater than zero.")

    v_lat, v_lng = validate_coordinates(origin_lat, origin_lng)
    resolved_prep = int(prep_minutes) if prep_minutes is not None else 0
    if resolved_prep < 0:
        resolved_prep = 0

    if restaurant.latitude is None or restaurant.longitude is None:
        return EtaEstimate(
            distance_km=None,
            prep_minutes=resolved_prep,
            travel_minutes=None,
            estimated_eta_minutes=None,
            eta_source="unavailable",
            is_approximate=True,
        )

    if v_lat is not None and v_lng is not None:
        ref_lat, ref_lng = v_lat, v_lng
        source = "origin_coordinates"
    else:
        city_key = (restaurant.city or restaurant.location or "").strip().lower()
        center = city_centers.get(city_key) if city_centers else None
        if center is None:
            return EtaEstimate(
                distance_km=None,
                prep_minutes=resolved_prep,
                travel_minutes=None,
                estimated_eta_minutes=None,
                eta_source="unavailable",
                is_approximate=True,
            )
        ref_lat, ref_lng = center
        source = "city_center_estimate"

    distance = haversine_km(ref_lat, ref_lng, float(restaurant.latitude), float(restaurant.longitude))
    travel_minutes = math.ceil((distance / resolved_speed) * 60.0) if distance > 0 else 0
    total_eta = resolved_prep + travel_minutes

    return EtaEstimate(
        distance_km=round(distance, 2),
        prep_minutes=resolved_prep,
        travel_minutes=travel_minutes,
        estimated_eta_minutes=total_eta,
        eta_source=source,
        is_approximate=True,
    )
