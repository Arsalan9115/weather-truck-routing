from datetime import datetime, timedelta, timezone
import math
import requests

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
NOMINATIM_GEOCODE_URL = "https://nominatim.openstreetmap.org/search"
OSRM_URL = "https://router.project-osrm.org/route/v1/driving"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
HEADERS = {
    "User-Agent": "CorridorWeatherTruckPlanner/1.0 (https://weather-truck-routing-ten.vercel.app; contact@arsalanbotawala.com)",
    "Accept": "application/json",
}

RISK_RANK = {
    "Low": 1,
    "Moderate": 2,
    "High": 3,
    "Severe": 4,
    "No Travel": 5,
}

RISK_SCORE = {
    "Low": 15,
    "Moderate": 35,
    "High": 60,
    "Severe": 82,
    "No Travel": 100,
}


def _safe_get_json(url, params, timeout=12, label="External API"):
    resp = requests.get(url, params=params, headers=HEADERS, timeout=timeout)
    resp.raise_for_status()
    raw = (resp.text or "").strip()
    if not raw:
        raise RuntimeError(f"{label} returned an empty response.")
    try:
        return resp.json()
    except ValueError as exc:
        raise RuntimeError(f"{label} returned invalid JSON: {raw[:120]}") from exc


def _max_risk(a, b):
    return a if RISK_RANK.get(a, 0) >= RISK_RANK.get(b, 0) else b


def _haversine_miles(lat1, lon1, lat2, lon2):
    r = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def geocode_place(place_str):
    # Primary: Open-Meteo Geocoding API (reliable from cloud servers like Render)
    city_query = place_str.split(",")[0].strip() or place_str
    try:
        data = _safe_get_json(
            OPEN_METEO_GEOCODE_URL,
            params={"name": city_query, "count": 5, "language": "en", "format": "json"},
            timeout=10,
            label="Open-Meteo Geocoding",
        )
        results = data.get("results") or []
        if results:
            # Prefer matching state/country token if user provided comma-separated input
            tokens = [t.strip().lower() for t in place_str.split(",")[1:] if t.strip()]
            chosen = results[0]
            if tokens:
                for item in results:
                    haystack = " ".join(
                        str(item.get(k, "")) for k in ("name", "admin1", "country", "country_code")
                    ).lower()
                    if any(tok in haystack for tok in tokens):
                        chosen = item
                        break
            parts = [chosen.get("name"), chosen.get("admin1"), chosen.get("country")]
            label = ", ".join(p for p in parts if p)
            return float(chosen["latitude"]), float(chosen["longitude"]), label
    except Exception:
        pass

    # Fallback: Nominatim
    items = _safe_get_json(
        NOMINATIM_GEOCODE_URL,
        params={"q": place_str, "format": "json", "limit": 1},
        timeout=10,
        label="Nominatim Geocoding",
    )
    if not items:
        raise ValueError(f"Could not find location: {place_str}")
    return float(items[0]["lat"]), float(items[0]["lon"]), items[0]["display_name"]


def fetch_osrm_routes(o_lat, o_lon, d_lat, d_lon):
    url = f"{OSRM_URL}/{o_lon},{o_lat};{d_lon},{d_lat}"
    data = _safe_get_json(
        url,
        params={"alternatives": "true", "overview": "full", "geometries": "geojson"},
        timeout=15,
        label="OSRM Routing",
    )
    routes = data.get("routes") or []
    if not routes:
        raise ValueError("No driving route found between origin and destination.")
    return routes[:3]


def _sample_checkpoints(coords_latlon, total_miles, interval_miles):
    if not coords_latlon:
        return []
    cum_miles = [0.0]
    for i in range(1, len(coords_latlon)):
        p, c = coords_latlon[i - 1], coords_latlon[i]
        cum_miles.append(cum_miles[-1] + _haversine_miles(p[0], p[1], c[0], c[1]))

    span = cum_miles[-1] or total_miles
    targets = [0.0]
    m = float(interval_miles)
    while m < span:
        targets.append(m)
        m += float(interval_miles)
    if span - targets[-1] > 2.0:
        targets.append(span)

    points = []
    idx = 0
    for t in targets:
        while idx < len(cum_miles) - 2 and cum_miles[idx + 1] < t:
            idx += 1
        lat, lon = coords_latlon[idx]
        points.append({"mile": round(t, 1), "lat": lat, "lon": lon})
    return points


def _fetch_batch_hourly_weather(checkpoints):
    if not checkpoints:
        return []
    lats = ",".join(f"{cp['lat']:.4f}" for cp in checkpoints)
    lons = ",".join(f"{cp['lon']:.4f}" for cp in checkpoints)
    payload = _safe_get_json(
        WEATHER_URL,
        params={
            "latitude": lats,
            "longitude": lons,
            "hourly": "wind_speed_10m,wind_gusts_10m,rain,snowfall,precipitation",
            "wind_speed_unit": "mph",
            "precipitation_unit": "inch",
            "forecast_days": 3,
            "timezone": "UTC",
        },
        timeout=15,
        label="Open-Meteo Weather",
    )
    if isinstance(payload, list):
        return [item.get("hourly") or {} for item in payload]
    return [payload.get("hourly") or {}]


def _classify_checkpoint(wind_mph, gust_mph, rain_in_hr, snow_in_hr, load_lb):
    peak_wind = max(wind_mph, gust_mph)

    # Wind thresholds
    if peak_wind >= 55.0:
        wind_risk = "No Travel"
    elif peak_wind >= 45.0:
        wind_risk = "Severe"
    elif peak_wind >= 35.0:
        wind_risk = "High"
    elif peak_wind >= 25.0:
        wind_risk = "Moderate"
    else:
        wind_risk = "Low"

    # Rain thresholds (in/hr)
    if rain_in_hr > 1.0:
        rain_risk = "No Travel"
    elif rain_in_hr >= 0.50:
        rain_risk = "Severe"
    elif rain_in_hr >= 0.25:
        rain_risk = "High"
    elif rain_in_hr >= 0.10:
        rain_risk = "Moderate"
    else:
        rain_risk = "Low"

    # Snow thresholds (in/hr)
    if snow_in_hr > 3.0:
        snow_risk = "No Travel"
    elif snow_in_hr >= 2.0:
        snow_risk = "Severe"
    elif snow_in_hr >= 1.0:
        snow_risk = "High"
    elif snow_in_hr >= 0.5:
        snow_risk = "Moderate"
    else:
        snow_risk = "Low"

    risk = _max_risk(_max_risk(wind_risk, rain_risk), snow_risk)

    # Load rules
    if peak_wind >= 55.0:
        risk = _max_risk(risk, "No Travel")
    elif 45.0 <= peak_wind <= 54.0 and load_lb > 30000:
        risk = _max_risk(risk, "No Travel")
    elif 35.0 <= peak_wind <= 44.0 and load_lb > 40000:
        risk = _max_risk(risk, "Severe")

    return risk, RISK_SCORE[risk]


def _pick_hour_index(hourly, target_dt):
    times = hourly.get("time") or []
    if not times:
        return 0
    target_ts = target_dt.timestamp()
    best_i = 0
    best_diff = float("inf")
    for i, t_str in enumerate(times):
        dt = datetime.fromisoformat(t_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        diff = abs(dt.timestamp() - target_ts)
        if diff < best_diff:
            best_diff = diff
            best_i = i
    return best_i


def _slot_metrics(hourly, idx, load_lb):
    winds = hourly.get("wind_speed_10m") or [0.0]
    gusts = hourly.get("wind_gusts_10m") or winds
    rains = hourly.get("rain") or [0.0]
    snows = hourly.get("snowfall") or [0.0]
    times = hourly.get("time") or [""]

    w = float(winds[min(idx, len(winds) - 1)] or 0.0)
    g = float(gusts[min(idx, len(gusts) - 1)] or w)
    r = float(rains[min(idx, len(rains) - 1)] or 0.0)
    s = float(snows[min(idx, len(snows) - 1)] or 0.0)
    risk, score = _classify_checkpoint(w, g, r, s, load_lb)
    return {
        "time": times[min(idx, len(times) - 1)],
        "wind_mph": round(w, 1),
        "gust_mph": round(g, 1),
        "rain_in": round(r, 2),
        "snow_in": round(s, 2),
        "risk": risk,
        "score": score,
    }


def build_route_analysis(origin_str, dest_str, depart_iso, load_lb, interval_miles):
    depart_dt = datetime.fromisoformat(depart_iso.replace("Z", "+00:00"))
    if depart_dt.tzinfo is None:
        depart_dt = depart_dt.replace(tzinfo=timezone.utc)

    o_lat, o_lon, o_label = geocode_place(origin_str)
    d_lat, d_lon, d_label = geocode_place(dest_str)
    raw_routes = fetch_osrm_routes(o_lat, o_lon, d_lat, d_lon)

    analyzed_routes = []

    for idx, r in enumerate(raw_routes):
        coords_lonlat = r["geometry"]["coordinates"]
        coords_latlon = [[c[1], c[0]] for c in coords_lonlat]
        dist_miles = round(float(r["distance"]) / 1609.344, 1)
        duration_min = max(1, int(round(float(r["duration"]) / 60.0)))

        sampled = _sample_checkpoints(coords_latlon, dist_miles, interval_miles)
        hourly_list = _fetch_batch_hourly_weather(sampled)

        checkpoints = []
        scores = []
        severe_mi = 0.0
        high_mi = 0.0
        no_travel_mi = 0.0
        seg_miles = float(interval_miles)

        for cp_idx, cp in enumerate(sampled):
            frac = min(1.0, cp["mile"] / max(dist_miles, 0.1))
            eta_dt = depart_dt + timedelta(minutes=duration_min * frac)
            hourly = hourly_list[min(cp_idx, len(hourly_list) - 1)] if hourly_list else {}
            h_idx = _pick_hour_index(hourly, eta_dt)
            cur = _slot_metrics(hourly, h_idx, load_lb)

            forecast_48h = []
            for offset in range(49):
                slot = _slot_metrics(hourly, h_idx + offset, load_lb)
                forecast_48h.append(
                    {
                        "hour_offset": offset,
                        "time": slot["time"],
                        "wind_mph": slot["wind_mph"],
                        "gust_mph": slot["gust_mph"],
                        "rain_in": slot["rain_in"],
                        "snow_in": slot["snow_in"],
                        "risk": slot["risk"],
                        "score": slot["score"],
                    }
                )

            scores.append(cur["score"])
            if cur["risk"] == "No Travel":
                no_travel_mi += seg_miles
            elif cur["risk"] == "Severe":
                severe_mi += seg_miles
            elif cur["risk"] == "High":
                high_mi += seg_miles

            checkpoints.append(
                {
                    "mile": cp["mile"],
                    "lat": cp["lat"],
                    "lon": cp["lon"],
                    "eta": eta_dt.isoformat(),
                    "risk": cur["risk"],
                    "score": cur["score"],
                    "weather": {
                        "wind_mph": cur["wind_mph"],
                        "gust_mph": cur["gust_mph"],
                        "rain_in": cur["rain_in"],
                        "snow_in": cur["snow_in"],
                    },
                    "forecast_48h": forecast_48h,
                }
            )

        avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0
        analyzed_routes.append(
            {
                "id": f"route-{idx + 1}",
                "name": "Primary Route" if idx == 0 else f"Alternate Route {idx}",
                "distance_miles": dist_miles,
                "duration_minutes": duration_min,
                "geometry": coords_latlon,
                "checkpoints": checkpoints,
                "summary": {
                    "avg_risk_score": avg_score,
                    "severe_miles": round(min(dist_miles, severe_mi), 1),
                    "high_miles": round(min(dist_miles, high_mi), 1),
                    "no_travel_miles": round(min(dist_miles, no_travel_mi), 1),
                },
                "recommended": False,
            }
        )

    best = min(
        analyzed_routes,
        key=lambda item: (
            item["summary"]["severe_miles"],
            item["summary"]["high_miles"],
            item["summary"]["avg_risk_score"],
            item["duration_minutes"],
        ),
    )
    best["recommended"] = True

    return {
        "origin": {"query": origin_str, "label": o_label, "lat": o_lat, "lon": o_lon},
        "destination": {"query": dest_str, "label": d_label, "lat": d_lat, "lon": d_lon},
        "departure_time": depart_dt.isoformat(),
        "load_weight_lb": load_lb,
        "interval_miles": interval_miles,
        "recommended_route_id": best["id"],
        "routes": analyzed_routes,
    }