import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any
import requests

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
# The second server is used when the public OSRM demo is down
OSRM_ROUTE_URLS = [
    "https://router.project-osrm.org/route/v1/driving",
    "https://routing.openstreetmap.de/routed-car/route/v1/driving",
]

_WEATHER_CACHE: dict[str, tuple[float, dict[str, list[Any]]]] = {}
_GEOCODE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 1800

def _format_local_time(dt_utc: datetime, offset_seconds: int, abbr: str) -> str:
    local = dt_utc.astimezone(timezone(timedelta(seconds=offset_seconds)))
    return f"{local.day} {local:%b %Y, %I:%M %p} {abbr}"

def _parse_dt(depart_iso: str | None) -> datetime:
    if depart_iso and str(depart_iso).strip():
        cleaned = str(depart_iso).strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(cleaned)
        except ValueError:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)

def _coord_key(lat: float, lon: float) -> str:
    return f"{round(float(lat), 2)}:{round(float(lon), 2)}"

def haversine_miles(lat1, lon1, lat2, lon2) -> float:
    earth_radius_miles = 3958.8
    phi1 = math.radians(lat1); phi2 = math.radians(lat2)
    d_phi = math.radians(lat2 - lat1); d_lambda = math.radians(lon2 - lon1)
    a = (math.sin(d_phi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(d_lambda / 2.0) ** 2)
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return earth_radius_miles * c

def geocode_place(query: str, timeout: float = 10.0) -> dict[str, Any]:
    cleaned = (query or "").strip()
    if not cleaned: raise ValueError("Location query cannot be empty.")
    cache_key = cleaned.lower(); now = time.time()
    cached = _GEOCODE_CACHE.get(cache_key)
    if cached and (now - cached[0]) < _CACHE_TTL_SECONDS: return cached[1]
    try:
        resp = requests.get(OPEN_METEO_GEOCODE_URL, params={"name": cleaned, "count": 1, "language": "en", "format": "json"}, timeout=timeout)
        resp.raise_for_status(); data = resp.json() or {}; results = data.get("results") or []
        if results:
            top = results[0]
            parts = [top.get("name"), top.get("admin1"), top.get("country_code") or top.get("country")]
            label = ", ".join([str(p).strip() for p in parts if p]) or cleaned
            resolved = {"query": cleaned, "name": label, "lat": float(top["latitude"]), "lon": float(top["longitude"])}
            _GEOCODE_CACHE[cache_key] = (now, resolved); return resolved
    except requests.RequestException: pass
    headers = {"User-Agent": "CorridorWeatherLoadPlanner/1.0 (arsalan9115@github.com)"}
    resp = requests.get(NOMINATIM_SEARCH_URL, params={"q": cleaned, "format": "json", "limit": 1}, headers=headers, timeout=timeout)
    resp.raise_for_status(); nom_results = resp.json() or []
    if not nom_results: raise ValueError(f"Could not geocode location: '{cleaned}'")
    item = nom_results[0]
    resolved = {"query": cleaned, "name": item.get("display_name") or cleaned, "lat": float(item["lat"]), "lon": float(item["lon"])}
    _GEOCODE_CACHE[cache_key] = (now, resolved); return resolved

def _request_osrm_chain(waypoints_latlon, alternatives=False, timeout=15.0):
    coord_str = ";".join(f"{lon},{lat}" for lat, lon in waypoints_latlon)
    params = {"alternatives": "true" if alternatives else "false", "overview": "full", "geometries": "geojson", "steps": "false"}
    for base in OSRM_ROUTE_URLS:
        try:
            resp = requests.get(f"{base}/{coord_str}", params=params, timeout=min(timeout, 10), headers={"User-Agent": "weather-truck-routing"})
            resp.raise_for_status()
            return resp.json().get("routes") or []
        except (requests.RequestException, ValueError):
            continue
    raise requests.ConnectionError("Routing service is busy. Please try again in a minute.")

def _format_osrm_route(raw, idx, label):
    geom = raw.get("geometry") or {}; raw_coords = geom.get("coordinates") or []
    latlon_coords = [[float(pt[1]), float(pt[0])] for pt in raw_coords if isinstance(pt, (list, tuple)) and len(pt) >= 2]
    return {"route_index": idx, "label": label, "distance_miles": round(float(raw.get("distance", 0.0)) / 1609.344, 2), "duration_hours": round(float(raw.get("duration", 0.0)) / 3600.0, 2), "coordinates": latlon_coords}

def fetch_osrm_routes(origin, destination, timeout=15.0):
    o_pt = (float(origin["lat"]), float(origin["lon"])); d_pt = (float(destination["lat"]), float(destination["lon"]))
    raw_routes = _request_osrm_chain([o_pt, d_pt], alternatives=True, timeout=timeout)
    if not raw_routes: raise ValueError("No driving routes returned by routing engine.")
    formatted = []
    for idx, r in enumerate(raw_routes[:3]):
        lbl = "Primary Route" if idx == 0 else f"Alternate Route {idx}"
        formatted.append(_format_osrm_route(r, idx, lbl))
    base_coords = formatted[0].get("coordinates") or []
    if len(formatted) < 3 and len(base_coords) >= 2:
        mid_idx = len(base_coords) // 2
        m_lat, m_lon = float(base_coords[mid_idx][0]), float(base_coords[mid_idx][1])
        d_lat = d_pt[0] - o_pt[0]; d_lon = d_pt[1] - o_pt[1]
        norm = math.hypot(d_lat, d_lon) or 1.0; perp_lat = -d_lon / norm; perp_lon = d_lat / norm
        for off in [0.45, -0.45, 0.85, -0.85]:
            if len(formatted) >= 3: break
            via_pt = (round(m_lat + perp_lat * off, 5), round(m_lon + perp_lon * off, 5))
            try:
                via_routes = _request_osrm_chain([o_pt, via_pt, d_pt], alternatives=False, timeout=timeout)
                if via_routes:
                    cand = _format_osrm_route(via_routes[0], len(formatted), f"Alternate Route {len(formatted)}")
                    if cand["coordinates"]: formatted.append(cand)
            except requests.RequestException: continue
    return formatted[:3]

def sample_checkpoints(coordinates, interval_miles=25.0, total_duration_hours=6.0, total_distance_miles=0.0):
    if not coordinates: return []
    interval = max(5.0, float(interval_miles or 25.0)); checkpoints = []; accumulated_miles = 0.0
    def build_point(mile_mark, lat, lon, idx):
        eta_hours = (mile_mark / total_distance_miles) * max(total_duration_hours, 0.1) if total_distance_miles > 0 else float(idx)
        return {"index": idx, "lat": round(float(lat), 5), "lon": round(float(lon), 5), "mile_marker": round(float(mile_mark), 1), "eta_hours": round(float(eta_hours), 2)}
    checkpoints.append(build_point(0.0, coordinates[0][0], coordinates[0][1], 0)); next_sample_mile = interval
    for i in range(1, len(coordinates)):
        prev_lat, prev_lon = coordinates[i - 1]; cur_lat, cur_lon = coordinates[i]
        seg_miles = haversine_miles(prev_lat, prev_lon, cur_lat, cur_lon)
        if seg_miles <= 0: continue
        while accumulated_miles + seg_miles >= next_sample_mile:
            ratio = (next_sample_mile - accumulated_miles) / seg_miles
            checkpoints.append(build_point(next_sample_mile, prev_lat + ratio * (cur_lat - prev_lat), prev_lon + ratio * (cur_lon - prev_lon), len(checkpoints)))
            next_sample_mile += interval
        accumulated_miles += seg_miles
    last_lat, last_lon = coordinates[-1]; end_miles = total_distance_miles if total_distance_miles > 0 else accumulated_miles
    if not checkpoints or haversine_miles(checkpoints[-1]["lat"], checkpoints[-1]["lon"], last_lat, last_lon) > 1.0:
        checkpoints.append(build_point(end_miles, last_lat, last_lon, len(checkpoints)))
    return checkpoints

def fetch_batch_hourly_weather(checkpoints, forecast_days=3, timeout=20.0):
    """Hourly forecast per checkpoint. Raises ValueError rather than guessing weather."""
    now = time.time(); keys = {}
    for cp in checkpoints:
        keys[f"{cp['lat']},{cp['lon']}"] = (f"{_coord_key(cp['lat'], cp['lon'])}:{forecast_days}", cp["lat"], cp["lon"])
    missing = {ck: (lat, lon) for ck, lat, lon in keys.values()
               if ck not in _WEATHER_CACHE or now - _WEATHER_CACHE[ck][0] >= _CACHE_TTL_SECONDS}
    items = list(missing.items())
    for start in range(0, len(items), 50):
        chunk = items[start:start + 50]
        params = {"latitude": ",".join(str(round(lat, 2)) for _, (lat, _lon) in chunk),
                  "longitude": ",".join(str(round(lon, 2)) for _, (_lat, lon) in chunk),
                  "hourly": "wind_speed_10m,wind_gusts_10m,rain,showers,snowfall",
                  "wind_speed_unit": "mph", "precipitation_unit": "inch",
                  "forecast_days": forecast_days, "timezone": "auto", "timeformat": "unixtime"}
        payload = None
        for attempt in range(3):
            try:
                resp = requests.get(OPEN_METEO_FORECAST_URL, params=params, timeout=timeout)
                resp.raise_for_status(); payload = resp.json(); break
            except requests.RequestException:
                time.sleep(1.5 * (attempt + 1))
        if payload is None:
            raise ValueError("Weather service is unavailable. Please try again.")
        for (ck, _), loc in zip(chunk, payload if isinstance(payload, list) else [payload]):
            _WEATHER_CACHE[ck] = (now, {**loc["hourly"], "utc_offset": loc["utc_offset_seconds"], "tz": loc["timezone_abbreviation"]})
    return {key: _WEATHER_CACHE[ck][1] for key, (ck, _, _) in keys.items()}

def classify_checkpoint_weather(wind_mph, gust_mph, rain_in, snow_in, load_weight_lbs):
    wind = float(wind_mph or 0.0); rain = float(rain_in or 0.0); snow = float(snow_in or 0.0); load = float(load_weight_lbs or 0.0)
    w_lvl = 4 if wind >= 55.0 else 3 if wind >= 45.0 else 2 if wind >= 35.0 else 1 if wind >= 25.0 else 0
    r_lvl = 4 if rain > 1.00 else 3 if rain >= 0.50 else 2 if rain >= 0.25 else 1 if rain >= 0.10 else 0
    s_lvl = 4 if snow > 3.0 else 3 if snow >= 2.0 else 2 if snow >= 1.0 else 1 if snow >= 0.5 else 0
    severity = max(w_lvl, r_lvl, s_lvl)
    if wind >= 55.0: severity = max(severity, 4)
    if 45.0 <= wind < 55.0 and load > 30000: severity = max(severity, 4)
    if 35.0 <= wind < 45.0 and load > 40000: severity = max(severity, 3)
    names = {0: "Low", 1: "Moderate", 2: "High", 3: "Severe", 4: "No Travel"}
    if severity == 0: score = round(min(0.95, max(0.05, wind / 45.0 + rain * 1.5 + snow * 0.4)), 2)
    elif severity == 1: score = round(min(1.95, max(1.05, 1.0 + (wind - 25.0) / 15.0)), 2)
    elif severity == 2: score = round(min(2.95, max(2.05, 2.0 + (wind - 35.0) / 15.0)), 2)
    elif severity == 3: score = round(min(3.45, max(3.05, 3.0 + (wind - 45.0) / 20.0)), 2)
    else: score = round(min(4.0, max(3.55, 3.5 + (wind - 55.0) / 25.0)), 2)
    return {"risk_level": names[severity], "risk_score": float(score), "severity_level": severity}

def evaluate_route_corridor(route, checkpoints, weather_map, load_weight_lbs, departure_dt, slider_offset_hours=0):
    evaluated_points = []; scores = []; severe_miles = 0.0; high_miles = 0.0; no_travel_miles = 0.0; prev_mile = 0.0
    for cp in checkpoints:
        key = f"{cp['lat']},{cp['lon']}"
        hourly = weather_map[key]
        times = hourly["time"]
        eta_h = float(cp.get("eta_hours", 0.0))
        arrival = departure_dt + timedelta(hours=eta_h)
        forecast_48h = []
        for h in range(49):
            slot_dt = arrival + timedelta(hours=h)
            # hourly precipitation is the total for the hour ENDING at times[i]
            target = slot_dt.timestamp()
            w_idx = next((i for i, t in enumerate(times) if t >= target), None)
            if w_idx is None:
                raise ValueError("Trip goes beyond the 16-day forecast. Choose an earlier departure.")
            value = lambda name: float(hourly[name][w_idx] or 0.0)
            w_wind = round(value("wind_speed_10m"), 1)
            w_gust = round(value("wind_gusts_10m"), 1)
            w_rain = round(value("rain") + value("showers"), 2)
            w_snow = round(value("snowfall"), 2)
            w_risk = classify_checkpoint_weather(w_wind, w_gust, w_rain, w_snow, load_weight_lbs)
            forecast_48h.append({"hour_offset": h, "time": _format_local_time(slot_dt, hourly["utc_offset"], hourly["tz"]), "wind_mph": w_wind, "gust_mph": w_gust, "rain_in": w_rain, "snow_in": w_snow, "risk": w_risk["risk_level"], "risk_level": w_risk["risk_level"], "risk_score": w_risk["risk_score"]})
        slider_h = max(0, min(int(slider_offset_hours or 0), 48))
        active_slot = forecast_48h[slider_h]; cur_risk = active_slot["risk"]; cur_score = float(active_slot["risk_score"]); scores.append(cur_score)
        mile_val = float(cp.get("mile_marker", prev_mile)); seg_len = max(0.0, mile_val - prev_mile)
        if cur_risk == "Severe": severe_miles += seg_len
        elif cur_risk == "High": high_miles += seg_len
        elif cur_risk == "No Travel": no_travel_miles += seg_len
        prev_mile = mile_val
        evaluated_points.append({**cp, "mile": round(mile_val, 1), "eta": active_slot["time"], "wind_mph": active_slot["wind_mph"], "gust_mph": active_slot["gust_mph"], "rain_in": active_slot["rain_in"], "snow_in": active_slot["snow_in"], "risk": cur_risk, "risk_level": cur_risk, "risk_score": cur_score, "forecast_48h": forecast_48h})
    avg_score = round(sum(scores) / len(scores), 2) if scores else 0.2
    return {**route, "avg_risk_score": float(avg_score), "severe_miles": round(severe_miles, 1), "high_miles": round(high_miles, 1), "no_travel_miles": round(no_travel_miles, 1), "summary": {"avg_risk_score": float(avg_score), "severe_miles": round(severe_miles, 1), "high_miles": round(high_miles, 1), "no_travel_miles": round(no_travel_miles, 1)}, "checkpoints": evaluated_points}

def analyze_corridor_routes(origin_query, destination_query, departure_time=None, load_weight_lbs=24000.0, checkpoint_interval_miles=25.0, slider_offset_hours=0):
    origin = geocode_place(origin_query); destination = geocode_place(destination_query)
    raw_routes = fetch_osrm_routes(origin, destination)
    route_checkpoint_pairs = []; all_checkpoints = []
    for r in raw_routes:
        cps = sample_checkpoints(coordinates=r.get("coordinates") or [], interval_miles=checkpoint_interval_miles, total_duration_hours=r.get("duration_hours") or 6.0, total_distance_miles=r.get("distance_miles") or 0.0)
        route_checkpoint_pairs.append((r, cps)); all_checkpoints.extend(cps)
    # A departure without a timezone means local time at the origin
    text = str(departure_time or "").strip().replace("Z", "+00:00")
    parsed = datetime.fromisoformat(text) if text else datetime.now(timezone.utc)
    approx = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    longest = max(r["duration_hours"] for r in raw_routes)
    hours_ahead = (approx - datetime.now(timezone.utc)).total_seconds() / 3600 + longest + 48
    days = max(3, min(16, math.ceil(hours_ahead / 24) + 2))
    weather_map = fetch_batch_hourly_weather(all_checkpoints, forecast_days=days)
    if parsed.tzinfo:
        departure_dt = parsed.astimezone(timezone.utc)
    else:
        first = all_checkpoints[0]
        offset = weather_map[f"{first['lat']},{first['lon']}"]["utc_offset"]
        departure_dt = parsed.replace(tzinfo=timezone(timedelta(seconds=offset))).astimezone(timezone.utc)
    evaluated_routes = []
    for idx, (r, cps) in enumerate(route_checkpoint_pairs):
        ev = evaluate_route_corridor(route=r, checkpoints=cps, weather_map=weather_map, load_weight_lbs=load_weight_lbs, departure_dt=departure_dt, slider_offset_hours=slider_offset_hours)
        evaluated_routes.append({**ev, "id": f"route-{idx}", "name": "Primary Route" if idx == 0 else f"Alternate Route {idx}", "recommended": False})
    recommended_id = ""
    if evaluated_routes:
        best = min(evaluated_routes, key=lambda item: (float(item["summary"]["no_travel_miles"]), float(item["summary"]["severe_miles"]), float(item["summary"]["high_miles"]), float(item["summary"]["avg_risk_score"]), float(item.get("duration_hours", 0.0)), int(item.get("route_index", 0))))
        best["recommended"] = True; recommended_id = best["id"]
    return {"origin": origin, "destination": destination, "departure_time": departure_dt.isoformat(), "load_weight_lbs": float(load_weight_lbs), "checkpoint_interval_miles": float(checkpoint_interval_miles), "slider_offset_hours": int(slider_offset_hours or 0), "recommended_route_id": recommended_id, "routes": evaluated_routes}

def build_route_analysis(*args, **kwargs):
    origin_q = kwargs.get("origin_str") or kwargs.get("origin") or kwargs.get("origin_query") or kwargs.get("origin_city") or (args[0] if len(args) > 0 else "") or ""
    dest_q = kwargs.get("dest_str") or kwargs.get("destination") or kwargs.get("destination_query") or kwargs.get("destination_city") or (args[1] if len(args) > 1 else "") or ""
    depart = kwargs.get("depart_iso") or kwargs.get("departure_time") or (args[2] if len(args) > 2 else None)
    weight = kwargs.get("load_lb") if kwargs.get("load_lb") is not None else kwargs.get("load_weight", kwargs.get("load_weight_lbs", 24000.0))
    interval = kwargs.get("interval_miles") if kwargs.get("interval_miles") is not None else kwargs.get("checkpoint_interval", kwargs.get("checkpoint_interval_miles", 25.0))
    offset = kwargs.get("slider_offset_hours") if kwargs.get("slider_offset_hours") is not None else kwargs.get("hours_offset", 0)
    return analyze_corridor_routes(origin_query=str(origin_q).strip(), destination_query=str(dest_q).strip(), departure_time=depart, load_weight_lbs=float(weight), checkpoint_interval_miles=float(interval), slider_offset_hours=int(offset or 0))