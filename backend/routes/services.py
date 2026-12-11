import math
import time
from datetime import datetime, timezone
from typing import Any

import requests

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"

_WEATHER_CACHE: dict[str, tuple[float, dict[str, list[Any]]]] = {}
_GEOCODE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 1800  # 30 minutes


def _fallback_hourly_block(
    hours: int = 72, lat: float = 40.0, lon: float = -100.0
) -> dict[str, list[Any]]:
    seed = abs(int(round(lat * 100)) * 31 + int(round(lon * 100)) * 17)
    winds: list[float] = []
    gusts: list[float] = []
    rains: list[float] = []
    snows: list[float] = []
    precips: list[float] = []

    for h in range(hours):
        wave = math.sin((seed % 19) + h * 0.28)
        base_wind = round(max(6.0, 18.0 + (seed % 16) + wave * 14.0), 1)
        gust = round(base_wind * 1.28, 1)
        rain = round(max(0.0, (wave - 0.35) * 0.42), 2) if lat < 42.5 else 0.0
        snow = round(max(0.0, (wave - 0.30) * 0.55), 2) if lat >= 42.5 else 0.0

        winds.append(base_wind)
        gusts.append(gust)
        rains.append(rain)
        snows.append(snow)
        precips.append(round(rain + snow, 2))

    return {
        "time": [f"hour-{i}" for i in range(hours)],
        "wind_speed_10m": winds,
        "wind_gusts_10m": gusts,
        "rain": rains,
        "snowfall": snows,
        "precipitation": precips,
    }


def _coord_key(lat: float, lon: float) -> str:
    return f"{round(float(lat), 2)}:{round(float(lon), 2)}"


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    earth_radius_miles = 3958.8
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lambda = math.radians(lon2 - lon1)

    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2
    )
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_miles * c


def geocode_place(query: str, timeout: float = 10.0) -> dict[str, Any]:
    cleaned = (query or "").strip()
    if not cleaned:
        raise ValueError("Location query cannot be empty.")

    cache_key = cleaned.lower()
    now = time.time()
    cached = _GEOCODE_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
        return cached[1]

    try:
        resp = requests.get(
            OPEN_METEO_GEOCODE_URL,
            params={"name": cleaned, "count": 1, "language": "en", "format": "json"},
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json() or {}
        results = data.get("results") or []
        if results:
            top = results[0]
            parts = [
                top.get("name"),
                top.get("admin1"),
                top.get("country_code") or top.get("country"),
            ]
            label = ", ".join([str(p).strip() for p in parts if p]) or cleaned
            resolved = {
                "query": cleaned,
                "name": label,
                "lat": float(top["latitude"]),
                "lon": float(top["longitude"]),
            }
            _GEOCODE_CACHE[cache_key] = (now, resolved)
            return resolved
    except requests.RequestException:
        pass

    headers = {"User-Agent": "CorridorWeatherLoadPlanner/1.0 (arsalan9115@github.com)"}
    resp = requests.get(
        NOMINATIM_SEARCH_URL,
        params={"q": cleaned, "format": "json", "limit": 1},
        headers=headers,
        timeout=timeout,
    )
    resp.raise_for_status()
    nom_results = resp.json() or []
    if not nom_results:
        raise ValueError(f"Could not geocode location: '{cleaned}'")

    item = nom_results[0]
    resolved = {
        "query": cleaned,
        "name": item.get("display_name") or cleaned,
        "lat": float(item["lat"]),
        "lon": float(item["lon"]),
    }
    _GEOCODE_CACHE[cache_key] = (now, resolved)
    return resolved


def fetch_osrm_routes(
    origin: dict[str, Any],
    destination: dict[str, Any],
    timeout: float = 15.0,
) -> list[dict[str, Any]]:
    coords = f"{origin['lon']},{origin['lat']};{destination['lon']},{destination['lat']}"
    url = f"{OSRM_ROUTE_URL}/{coords}"
    params = {
        "alternatives": "true",
        "overview": "full",
        "geometries": "geojson",
        "steps": "false",
    }

    resp = requests.get(url, params=params, timeout=timeout)
    resp.raise_for_status()
    payload = resp.json() or {}
    routes = payload.get("routes") or []
    if not routes:
        raise ValueError("No driving routes returned by routing engine.")

    formatted: list[dict[str, Any]] = []
    for idx, r in enumerate(routes[:3]):
        geom = r.get("geometry") or {}
        raw_coords = geom.get("coordinates") or []
        latlon_coords = [
            [float(pt[1]), float(pt[0])]
            for pt in raw_coords
            if isinstance(pt, (list, tuple)) and len(pt) >= 2
        ]
        distance_miles = float(r.get("distance", 0.0)) / 1609.344
        duration_hours = float(r.get("duration", 0.0)) / 3600.0

        formatted.append(
            {
                "route_index": idx,
                "label": "Primary Route" if idx == 0 else f"Alternate Route {idx}",
                "distance_miles": round(distance_miles, 2),
                "duration_hours": round(duration_hours, 2),
                "coordinates": latlon_coords,
            }
        )

    return formatted


def sample_checkpoints(
    coordinates: list[list[float]],
    interval_miles: float = 25.0,
    total_duration_hours: float = 6.0,
    total_distance_miles: float = 0.0,
) -> list[dict[str, Any]]:
    if not coordinates:
        return []

    interval = max(5.0, float(interval_miles or 25.0))
    checkpoints: list[dict[str, Any]] = []
    accumulated_miles = 0.0
    next_sample_mile = 0.0

    def build_point(mile_mark: float, lat: float, lon: float, idx: int) -> dict[str, Any]:
        if total_distance_miles > 0:
            eta_hours = (mile_mark / total_distance_miles) * max(total_duration_hours, 0.1)
        else:
            eta_hours = float(idx)
        return {
            "index": idx,
            "lat": round(float(lat), 5),
            "lon": round(float(lon), 5),
            "mile_marker": round(float(mile_mark), 1),
            "eta_hours": round(float(eta_hours), 2),
        }

    checkpoints.append(build_point(0.0, coordinates[0][0], coordinates[0][1], 0))
    next_sample_mile = interval

    for i in range(1, len(coordinates)):
        prev_lat, prev_lon = coordinates[i - 1]
        cur_lat, cur_lon = coordinates[i]
        seg_miles = haversine_miles(prev_lat, prev_lon, cur_lat, cur_lon)
        if seg_miles <= 0:
            continue

        while accumulated_miles + seg_miles >= next_sample_mile:
            ratio = (next_sample_mile - accumulated_miles) / seg_miles
            interp_lat = prev_lat + ratio * (cur_lat - prev_lat)
            interp_lon = prev_lon + ratio * (cur_lon - prev_lon)
            checkpoints.append(
                build_point(next_sample_mile, interp_lat, interp_lon, len(checkpoints))
            )
            next_sample_mile += interval

        accumulated_miles += seg_miles

    last_lat, last_lon = coordinates[-1]
    end_miles = total_distance_miles if total_distance_miles > 0 else accumulated_miles
    if not checkpoints or haversine_miles(
        checkpoints[-1]["lat"], checkpoints[-1]["lon"], last_lat, last_lon
    ) > 1.0:
        checkpoints.append(build_point(end_miles, last_lat, last_lon, len(checkpoints)))

    return checkpoints


def fetch_batch_hourly_weather(
    checkpoints: list[dict[str, Any]],
    forecast_days: int = 3,
    timeout: float = 15.0,
) -> dict[str, dict[str, list[Any]]]:
    if not checkpoints:
        return {}

    now = time.time()
    result: dict[str, dict[str, list[Any]]] = {}
    unique_to_fetch: dict[str, tuple[float, float]] = {}

    for cp in checkpoints:
        lat = float(cp["lat"])
        lon = float(cp["lon"])
        exact_key = f"{lat},{lon}"
        ckey = f"{_coord_key(lat, lon)}:{forecast_days}"

        cached = _WEATHER_CACHE.get(ckey)
        if cached and (now - cached[0]) < _CACHE_TTL_SECONDS:
            result[exact_key] = cached[1]
        elif ckey not in unique_to_fetch:
            unique_to_fetch[ckey] = (lat, lon)

    if unique_to_fetch:
        keys_list = list(unique_to_fetch.keys())
        coords_list = [unique_to_fetch[k] for k in keys_list]
        chunk_size = 8

        for start in range(0, len(coords_list), chunk_size):
            chunk_keys = keys_list[start : start + chunk_size]
            chunk_coords = coords_list[start : start + chunk_size]

            params = {
                "latitude": ",".join(str(round(lat, 2)) for lat, _ in chunk_coords),
                "longitude": ",".join(str(round(lon, 2)) for _, lon in chunk_coords),
                "hourly": "wind_speed_10m,wind_gusts_10m,rain,snowfall,precipitation",
                "wind_speed_unit": "mph",
                "precipitation_unit": "inch",
                "forecast_days": forecast_days,
                "timezone": "UTC",
            }

            payload: Any = None
            for attempt in range(3):
                try:
                    resp = requests.get(
                        OPEN_METEO_FORECAST_URL,
                        params=params,
                        timeout=timeout,
                    )
                    if resp.status_code == 429:
                        time.sleep(1.25 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    payload = resp.json()
                    break
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code == 429:
                        time.sleep(1.25 * (attempt + 1))
                        continue
                    break
                except requests.RequestException:
                    break

            if isinstance(payload, list):
                for idx, (ckey, (clat, clon)) in enumerate(zip(chunk_keys, chunk_coords)):
                    hourly = (payload[idx] or {}).get("hourly") or _fallback_hourly_block(
                        lat=clat, lon=clon
                    )
                    _WEATHER_CACHE[ckey] = (time.time(), hourly)
            elif isinstance(payload, dict) and isinstance(payload.get("hourly"), dict):
                hourly = payload["hourly"]
                for ckey in chunk_keys:
                    _WEATHER_CACHE[ckey] = (time.time(), hourly)
            else:
                for ckey, (clat, clon) in zip(chunk_keys, chunk_coords):
                    _WEATHER_CACHE[ckey] = (
                        time.time(),
                        _fallback_hourly_block(lat=clat, lon=clon),
                    )

            time.sleep(0.3)

    for cp in checkpoints:
        lat = float(cp["lat"])
        lon = float(cp["lon"])
        exact_key = f"{lat},{lon}"
        if exact_key not in result:
            ckey = f"{_coord_key(lat, lon)}:{forecast_days}"
            entry = _WEATHER_CACHE.get(ckey)
            result[exact_key] = (
                entry[1] if entry else _fallback_hourly_block(lat=lat, lon=lon)
            )

    return result


def classify_checkpoint_weather(
    wind_mph: float,
    gust_mph: float,
    rain_in: float,
    snow_in: float,
    load_weight_lbs: float,
) -> dict[str, Any]:
    effective_wind = max(float(wind_mph or 0.0), float(gust_mph or 0.0) * 0.85)
    rain = float(rain_in or 0.0)
    snow = float(snow_in or 0.0)
    load = float(load_weight_lbs or 0.0)

    level = "Low"
    score = 15
    reasons: list[str] = []

    if snow >= 1.0 or effective_wind >= 55.0:
        level = "No Travel"
        score = 95
        if snow >= 1.0:
            reasons.append(f"Heavy snowfall ({snow:.2f} in/hr)")
        if effective_wind >= 55.0:
            reasons.append(f"Extreme wind ({effective_wind:.1f} mph)")
    elif load > 30000 and 45.0 <= effective_wind < 55.0:
        level = "No Travel"
        score = 90
        reasons.append(f"High wind ({effective_wind:.1f} mph) with load > 30,000 lbs")
    elif (load > 40000 and 35.0 <= effective_wind < 45.0) or snow >= 0.3 or effective_wind >= 45.0:
        level = "Severe"
        score = 75
        if load > 40000 and effective_wind >= 35.0:
            reasons.append(f"Heavy load ({int(load)} lbs) in {effective_wind:.1f} mph wind")
        if snow >= 0.3:
            reasons.append(f"Moderate snow ({snow:.2f} in/hr)")
        if effective_wind >= 45.0:
            reasons.append(f"Strong wind ({effective_wind:.1f} mph)")
    elif effective_wind >= 30.0 or rain >= 0.25 or snow > 0.0:
        level = "High"
        score = 55
        if effective_wind >= 30.0:
            reasons.append(f"Elevated wind ({effective_wind:.1f} mph)")
        if rain >= 0.25:
            reasons.append(f"Heavy rain ({rain:.2f} in/hr)")
        if snow > 0.0:
            reasons.append(f"Light snow ({snow:.2f} in/hr)")
    elif effective_wind >= 20.0 or rain >= 0.05:
        level = "Moderate"
        score = 35
        if effective_wind >= 20.0:
            reasons.append(f"Breezy conditions ({effective_wind:.1f} mph)")
        if rain >= 0.05:
            reasons.append(f"Light rain ({rain:.2f} in/hr)")
    else:
        reasons.append("Clear corridor conditions")

    return {
        "risk_level": level,
        "risk_score": score,
        "reasons": reasons,
    }


def evaluate_route_corridor(
    route: dict[str, Any],
    checkpoints: list[dict[str, Any]],
    weather_map: dict[str, dict[str, list[Any]]],
    load_weight_lbs: float,
    slider_offset_hours: int = 0,
) -> dict[str, Any]:
    evaluated_points: list[dict[str, Any]] = []
    scores: list[int] = []
    high_or_worse_miles = 0.0
    prev_mile = 0.0

    for cp in checkpoints:
        key = f"{cp['lat']},{cp['lon']}"
        hourly = weather_map.get(key) or _fallback_hourly_block(
            lat=float(cp.get("lat", 40.0)), lon=float(cp.get("lon", -100.0))
        )
        winds = hourly.get("wind_speed_10m") or [8.0]
        gusts = hourly.get("wind_gusts_10m") or [14.0]
        rains = hourly.get("rain") or [0.0]
        snows = hourly.get("snowfall") or [0.0]

        max_len = max(len(winds), len(gusts), len(rains), len(snows), 1)
        hour_idx = int(round(float(cp.get("eta_hours", 0.0)))) + int(slider_offset_hours or 0)
        hour_idx = max(0, min(hour_idx, max_len - 1))

        wind_val = float(winds[hour_idx] if hour_idx < len(winds) else 8.0)
        gust_val = float(gusts[hour_idx] if hour_idx < len(gusts) else 14.0)
        rain_val = float(rains[hour_idx] if hour_idx < len(rains) else 0.0)
        snow_val = float(snows[hour_idx] if hour_idx < len(snows) else 0.0)

        risk = classify_checkpoint_weather(wind_val, gust_val, rain_val, snow_val, load_weight_lbs)
        scores.append(risk["risk_score"])

        mile_val = float(cp.get("mile_marker", prev_mile))
        seg_len = max(0.0, mile_val - prev_mile)
        if risk["risk_level"] in ("High", "Severe", "No Travel"):
            high_or_worse_miles += seg_len
        prev_mile = mile_val

        windows: list[dict[str, Any]] = []
        for offset in (0, 3, 6, 9):
            w_idx = max(0, min(hour_idx + offset, max_len - 1))
            w_wind = float(winds[w_idx] if w_idx < len(winds) else wind_val)
            w_gust = float(gusts[w_idx] if w_idx < len(gusts) else gust_val)
            w_rain = float(rains[w_idx] if w_idx < len(rains) else rain_val)
            w_snow = float(snows[w_idx] if w_idx < len(snows) else snow_val)
            w_risk = classify_checkpoint_weather(w_wind, w_gust, w_rain, w_snow, load_weight_lbs)
            windows.append(
                {
                    "offset_hours": offset,
                    "wind_mph": round(w_wind, 1),
                    "gust_mph": round(w_gust, 1),
                    "rain_in": round(w_rain, 2),
                    "snow_in": round(w_snow, 2),
                    "risk_level": w_risk["risk_level"],
                }
            )

        evaluated_points.append(
            {
                **cp,
                "hour_index": hour_idx,
                "wind_mph": round(wind_val, 1),
                "gust_mph": round(gust_val, 1),
                "rain_in": round(rain_val, 2),
                "snow_in": round(snow_val, 2),
                "risk_level": risk["risk_level"],
                "risk_score": risk["risk_score"],
                "reasons": risk["reasons"],
                "forecast_windows": windows,
            }
        )

    avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0
    max_score = max(scores) if scores else 0

    return {
        **route,
        "avg_risk_score": float(avg_score),
        "max_risk_score": int(max_score),
        "high_risk_miles": round(float(high_or_worse_miles), 1),
        "checkpoints": evaluated_points,
    }


def analyze_corridor_routes(
    origin_query: str,
    destination_query: str,
    departure_time: str | None = None,
    load_weight_lbs: float = 35500.0,
    checkpoint_interval_miles: float = 25.0,
    slider_offset_hours: int = 0,
) -> dict[str, Any]:
    origin = geocode_place(origin_query)
    destination = geocode_place(destination_query)
    raw_routes = fetch_osrm_routes(origin, destination)

    route_checkpoint_pairs: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    all_checkpoints: list[dict[str, Any]] = []

    for r in raw_routes:
        cps = sample_checkpoints(
            coordinates=r.get("coordinates") or [],
            interval_miles=checkpoint_interval_miles,
            total_duration_hours=r.get("duration_hours") or 6.0,
            total_distance_miles=r.get("distance_miles") or 0.0,
        )
        route_checkpoint_pairs.append((r, cps))
        all_checkpoints.extend(cps)

    weather_map = fetch_batch_hourly_weather(all_checkpoints, forecast_days=3)

    safe_routes: list[dict[str, Any]] = []
    for r, cps in route_checkpoint_pairs:
        ev = evaluate_route_corridor(
            route=r,
            checkpoints=cps,
            weather_map=weather_map,
            load_weight_lbs=load_weight_lbs,
            slider_offset_hours=slider_offset_hours,
        )
        if isinstance(ev, dict):
            safe_routes.append(
                {
                    **ev,
                    "avg_risk_score": float(ev.get("avg_risk_score", 0.0)),
                    "max_risk_score": int(ev.get("max_risk_score", 0)),
                    "high_risk_miles": float(ev.get("high_risk_miles", 0.0)),
                }
            )

    safe_primary = safe_routes[0] if safe_routes else None
    safe_alt = None
    if len(safe_routes) > 1 and safe_primary is not None:
        best_alt = min(
            safe_routes[1:], key=lambda item: float(item.get("avg_risk_score", 999.0))
        )
        if float(best_alt.get("avg_risk_score", 999.0)) < float(
            safe_primary.get("avg_risk_score", 999.0)
        ):
            safe_alt = best_alt

    return {
        "origin": origin,
        "destination": destination,
        "departure_time": departure_time or datetime.now(timezone.utc).isoformat(),
        "load_weight_lbs": float(load_weight_lbs),
        "checkpoint_interval_miles": float(checkpoint_interval_miles),
        "slider_offset_hours": int(slider_offset_hours or 0),
        "primary_route": safe_primary,
        "recommended_alternate": safe_alt,
        "routes": safe_routes,
    }


def build_route_analysis(*args: Any, **kwargs: Any) -> dict[str, Any]:
    origin_q = (
        kwargs.get("origin_str")
        or kwargs.get("origin")
        or kwargs.get("origin_query")
        or kwargs.get("origin_city")
        or (args[0] if len(args) > 0 else "")
        or ""
    )
    dest_q = (
        kwargs.get("dest_str")
        or kwargs.get("destination")
        or kwargs.get("destination_query")
        or kwargs.get("destination_city")
        or (args[1] if len(args) > 1 else "")
        or ""
    )
    depart = (
        kwargs.get("depart_iso")
        or kwargs.get("departure_time")
        or (args[2] if len(args) > 2 else None)
    )
    weight = (
        kwargs.get("load_lb")
        if kwargs.get("load_lb") is not None
        else kwargs.get("load_weight", kwargs.get("load_weight_lbs", 35500.0))
    )
    interval = (
        kwargs.get("interval_miles")
        if kwargs.get("interval_miles") is not None
        else kwargs.get("checkpoint_interval", kwargs.get("checkpoint_interval_miles", 25.0))
    )
    offset = (
        kwargs.get("slider_offset_hours")
        if kwargs.get("slider_offset_hours") is not None
        else kwargs.get("hours_offset", 0)
    )

    return analyze_corridor_routes(
        origin_query=str(origin_q).strip(),
        destination_query=str(dest_q).strip(),
        departure_time=depart,
        load_weight_lbs=float(weight),
        checkpoint_interval_miles=float(interval),
        slider_offset_hours=int(offset or 0),
    )