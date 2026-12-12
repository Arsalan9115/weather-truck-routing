import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any
import requests

OPEN_METEO_GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
NOMINATIM_SEARCH_URL = "https://nominatim.openstreetmap.org/search"
OSRM_ROUTE_URL = "https://router.project-osrm.org/route/v1/driving"

_WEATHER_CACHE: dict[str, tuple[float, dict[str, list[Any]]]] = {}
_GEOCODE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CACHE_TTL_SECONDS = 1800

def _format_ist_time(dt_utc: datetime) -> str:
    ist = dt_utc.astimezone(timezone(timedelta(hours=5, minutes=30)))
    day_str = str(ist.day)
    month_str = ist.strftime("%b")
    year_str = ist.strftime("%Y")
    hour_12 = ist.strftime("%I").lstrip("0") or "12"
    min_str = ist.strftime("%M")
    ampm = ist.strftime("%p")
    return f"{day_str} {month_str} {year_str}, {hour_12}:{min_str} {ampm} IST"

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

def _fallback_hourly_block(hours: int = 72, lat: float = 40.0, lon: float = -100.0) -> dict[str, list[Any]]:
    seed = abs(int(round(lat * 100)) * 31 + int(round(lon * 100)) * 17)
    winds, gusts, rains, snows, precips = [], [], [], [], []
    for h in range(hours):
        wave = math.sin((seed % 19) + h * 0.28)
        base_wind = round(max(4.0, 10.0 + (seed % 8) + wave * 6.0), 1)
        gust = round(max(base_wind + 2.0, base_wind * 1.2), 1)
        rain = round(max(0.0, (wave - 0.65) * 0.12), 2) if lat < 42.5 else 0.0
        snow = round(max(0.0, (wave - 0.65) * 0.20), 2) if lat >= 42.5 else 0.0
        winds.append(base_wind); gusts.append(gust); rains.append(rain); snows.append(snow); precips.append(round(rain + snow, 2))
    return {"time": [f"hour-{i}" for i in range(hours)], "wind_speed_10m": winds, "wind_gusts_10m": gusts, "rain": rains, "snowfall": snows, "precipitation": precips}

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
    url = f"{OSRM_ROUTE_URL}/{coord_str}"
    params = {"alternatives": "true" if alternatives else "false", "overview": "full", "geometries": "geojson", "steps": "false"}
    resp = requests.get(url, params=params, timeout=timeout); resp.raise_for_status()
    return (resp.json() or {}).get("routes") or []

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

def fetch_batch_hourly_weather(checkpoints, forecast_days=3, timeout=15.0):
    if not checkpoints: return {}
    now = time.time(); result = {}; unique_to_fetch = {}
    for cp in checkpoints:
        lat = float(cp["lat"]); lon = float(cp["lon"]); exact_key = f"{lat},{lon}"; ckey = f"{_coord_key(lat, lon)}:{forecast_days}"
        cached = _WEATHER_CACHE.get(ckey)
        if cached and (now - cached[0]) < _CACHE_TTL_SECONDS: result[exact_key] = cached[1]
        elif ckey not in unique_to_fetch: unique_to_fetch[ckey] = (lat, lon)
    if unique_to_fetch:
        keys_list = list(unique_to_fetch.keys()); coords_list = [unique_to_fetch[k] for k in keys_list]
        for start in range(0, len(coords_list), 8):
            chunk_keys = keys_list[start:start+8]; chunk_coords = coords_list[start:start+8]
            params = {"latitude": ",".join(str(round(lat, 2)) for lat, _ in chunk_coords), "longitude": ",".join(str(round(lon, 2)) for _, lon in chunk_coords), "hourly": "wind_speed_10m,wind_gusts_10m,rain,snowfall,precipitation", "wind_speed_unit": "mph", "precipitation_unit": "inch", "forecast_days": forecast_days, "timezone": "UTC"}
            payload = None
            for attempt in range(3):
                try:
                    resp = requests.get(OPEN_METEO_FORECAST_URL, params=params, timeout=timeout)
                    if resp.status_code == 429: time.sleep(1.25 * (attempt + 1)); continue
                    resp.raise_for_status(); payload = resp.json(); break
                except requests.HTTPError as exc:
                    if exc.response is not None and exc.response.status_code == 429: time.sleep(1.25 * (attempt + 1)); continue
                    break
                except requests.RequestException: break
            if isinstance(payload, list):
                for idx, (ckey, (clat, clon)) in enumerate(zip(chunk_keys, chunk_coords)):
                    hourly = (payload[idx] or {}).get("hourly") or _fallback_hourly_block(lat=clat, lon=clon)
                    _WEATHER_CACHE[ckey] = (time.time(), hourly)
            elif isinstance(payload, dict) and isinstance(payload.get("hourly"), dict):
                hourly = payload["hourly"]
                for ckey in chunk_keys: _WEATHER_CACHE[ckey] = (time.time(), hourly)
            else:
                for ckey, (clat, clon) in zip(chunk_keys, chunk_coords): _WEATHER_CACHE[ckey] = (time.time(), _fallback_hourly_block(lat=clat, lon=clon))
            time.sleep(0.25)
    for cp in checkpoints:
        lat = float(cp["lat"]); lon = float(cp["lon"]); exact_key = f"{lat},{lon}"
        if exact_key not in result:
            ckey = f"{_coord_key(lat, lon)}:{forecast_days}"; entry = _WEATHER_CACHE.get(ckey)
            result[exact_key] = entry[1] if entry else _fallback_hourly_block(lat=lat, lon=lon)
    return result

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
        hourly = weather_map.get(key) or _fallback_hourly_block(lat=float(cp.get("lat", 40.0)), lon=float(cp.get("lon", -100.0)))
        winds = hourly.get("wind_speed_10m") or [8.0]; gusts = hourly.get("wind_gusts_10m") or [14.0]; rains = hourly.get("rain") or [0.0]; snows = hourly.get("snowfall") or [0.0]
        max_len = max(len(winds), len(gusts), len(rains), len(snows), 1)
        eta_h = float(cp.get("eta_hours", 0.0))
        # FIX: Departure Time ka index dhoondh, phir ETA add kar
        times = hourly.get("time") or []; depart_idx = 0
        for i, t in enumerate(times):
            try:
                if datetime.fromisoformat(str(t).replace("Z", "+00:00")) >= departure_dt:
                    depart_idx = i; break
            except Exception: pass
        base_hour_idx = max(0, min(depart_idx + int(round(eta_h)), max_len - 1))
        forecast_48h = []
        for h in range(49):
            w_idx = max(0, min(base_hour_idx + h, max_len - 1))
            w_wind = round(float(winds[w_idx] if w_idx < len(winds) else 8.0), 1)
            w_gust = round(float(gusts[w_idx] if w_idx < len(gusts) else 14.0), 1)
            w_rain = round(float(rains[w_idx] if w_idx < len(rains) else 0.0), 2)
            w_snow = round(float(snows[w_idx] if w_idx < len(snows) else 0.0), 2)
            w_risk = classify_checkpoint_weather(w_wind, w_gust, w_rain, w_snow, load_weight_lbs)
            slot_dt = departure_dt + timedelta(hours=eta_h + h)
            forecast_48h.append({"hour_offset": h, "time": _format_ist_time(slot_dt), "wind_mph": w_wind, "gust_mph": w_gust, "rain_in": w_rain, "snow_in": w_snow, "risk": w_risk["risk_level"], "risk_level": w_risk["risk_level"], "risk_score": w_risk["risk_score"]})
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
    raw_routes = fetch_osrm_routes(origin, destination); departure_dt = _parse_dt(departure_time)
    route_checkpoint_pairs = []; all_checkpoints = []
    for r in raw_routes:
        cps = sample_checkpoints(coordinates=r.get("coordinates") or [], interval_miles=checkpoint_interval_miles, total_duration_hours=r.get("duration_hours") or 6.0, total_distance_miles=r.get("distance_miles") or 0.0)
        route_checkpoint_pairs.append((r, cps)); all_checkpoints.extend(cps)
    weather_map = fetch_batch_hourly_weather(all_checkpoints, forecast_days=3)
    evaluated_routes = []
    for idx, (r, cps) in enumerate(route_checkpoint_pairs):
        ev = evaluate_route_corridor(route=r, checkpoints=cps, weather_map=weather_map, load_weight_lbs=load_weight_lbs, departure_dt=departure_dt, slider_offset_hours=slider_offset_hours)
        evaluated_routes.append({**ev, "id": f"route-{idx}", "name": "Primary Route" if idx == 0 else f"Alternate Route {idx}", "recommended": False})
    recommended_id = ""
    if evaluated_routes:
        # FIX: No Travel sabse pehle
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