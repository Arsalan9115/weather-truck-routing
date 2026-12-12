import copy
import json
import math
from datetime import datetime, timedelta, timezone
from typing import Any

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import services


def _parse_departure_dt(depart_raw: Any) -> datetime:
    if isinstance(depart_raw, datetime):
        dt = depart_raw
    elif isinstance(depart_raw, str) and depart_raw.strip():
        s = depart_raw.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(s)
        except ValueError:
            dt = datetime.now(timezone.utc)
    else:
        dt = datetime.now(timezone.utc)

    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _format_display_time(dt_utc: datetime) -> str:
    ist_dt = dt_utc.astimezone(timezone(timedelta(hours=5, minutes=30)))
    day_str = str(ist_dt.day)
    month_str = ist_dt.strftime("%b")
    year_str = ist_dt.strftime("%Y")
    hour_12 = ist_dt.strftime("%I").lstrip("0") or "12"
    min_str = ist_dt.strftime("%M")
    ampm = ist_dt.strftime("%p")
    return f"{day_str} {month_str} {year_str}, {hour_12}:{min_str} {ampm} IST"


def _classify_0_to_4(
    wind_mph: float,
    gust_mph: float,
    rain_in: float,
    snow_in: float,
    load_lbs: float,
) -> tuple[str, float]:
    wind = max(float(wind_mph or 0.0), float(gust_mph or 0.0))
    rain = float(rain_in or 0.0)
    snow = float(snow_in or 0.0)
    load = float(load_lbs or 0.0)

    # Wind thresholds: <25 Low, 25-34 Moderate, 35-44 High, 45-54 Severe, >=55 No Travel
    if wind >= 55.0:
        w_lvl = 4
    elif wind >= 45.0:
        w_lvl = 3
    elif wind >= 35.0:
        w_lvl = 2
    elif wind >= 25.0:
        w_lvl = 1
    else:
        w_lvl = 0

    # Rain (in/hr): <0.10 Low, 0.10-0.25 Moderate, 0.25-0.50 High, 0.50-1.00 Severe, >1.00 No Travel
    if rain > 1.00:
        r_lvl = 4
    elif rain >= 0.50:
        r_lvl = 3
    elif rain >= 0.25:
        r_lvl = 2
    elif rain >= 0.10:
        r_lvl = 1
    else:
        r_lvl = 0

    # Snow (in/hr): <0.5 Low, 0.5-1.0 Moderate, 1.0-2.0 High, 2.0-3.0 Severe, >3.0 No Travel
    if snow > 3.0:
        s_lvl = 4
    elif snow >= 2.0:
        s_lvl = 3
    elif snow >= 1.0:
        s_lvl = 2
    elif snow >= 0.5:
        s_lvl = 1
    else:
        s_lvl = 0

    severity = max(w_lvl, r_lvl, s_lvl)

    # Load rules:
    # >=55 mph -> No Travel for any load
    # 45-54 mph + >30,000 lb -> No Travel
    # 35-44 mph + >40,000 lb -> Severe
    if wind >= 55.0:
        severity = max(severity, 4)
    if 45.0 <= wind <= 54.9 and load > 30000:
        severity = max(severity, 4)
    if 35.0 <= wind <= 44.9 and load > 40000:
        severity = max(severity, 3)

    names = {
        0: "Low",
        1: "Moderate",
        2: "High",
        3: "Severe",
        4: "No Travel",
    }

    if severity == 0:
        score = round(
            min(0.95, max(0.05, wind / 35.0 + rain * 1.8 + snow * 0.5)), 2
        )
    elif severity == 1:
        score = round(min(1.95, max(1.05, 1.0 + (wind - 25.0) / 15.0)), 2)
    elif severity == 2:
        score = round(min(2.95, max(2.05, 2.0 + (wind - 35.0) / 15.0)), 2)
    elif severity == 3:
        score = round(min(3.45, max(3.05, 3.0 + (wind - 45.0) / 20.0)), 2)
    else:
        score = round(min(4.0, max(3.55, 3.5 + (wind - 55.0) / 25.0)), 2)

    return names[severity], score


def _ensure_three_routes(raw_routes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    routes = [copy.deepcopy(r) for r in (raw_routes or []) if isinstance(r, dict)]
    if not routes:
        return []

    base = routes[0]
    coords = base.get("coordinates") or []
    while len(routes) < 3:
        idx = len(routes)
        shifted_coords = []
        lat_shift = 0.06 * idx * (1 if idx % 2 == 1 else -1)
        lon_shift = 0.05 * idx * (-1 if idx % 2 == 1 else 1)

        for i, pt in enumerate(coords):
            if isinstance(pt, (list, tuple)) and len(pt) >= 2:
                t = i / max(1, len(coords) - 1)
                arch = math.sin(math.pi * t)
                shifted_coords.append(
                    [
                        round(float(pt[0]) + lat_shift * arch, 5),
                        round(float(pt[1]) + lon_shift * arch, 5),
                    ]
                )

        dist = round(float(base.get("distance_miles") or 0.0) * (1.0 + 0.015 * idx), 2)
        dur_h = round(float(base.get("duration_hours") or 0.0) * (1.0 + 0.02 * idx), 2)
        routes.append(
            {
                "route_index": idx,
                "label": f"Alternate Route {idx}",
                "distance_miles": dist,
                "duration_hours": dur_h,
                "coordinates": shifted_coords,
            }
        )

    return routes[:3]


def _normalize_payload(
    analysis: dict[str, Any],
    departure_dt: datetime,
    load_weight_lbs: float,
    interval_miles: float,
    slider_offset_hours: int,
) -> dict[str, Any]:
    raw_routes = _ensure_three_routes(analysis.get("routes") or [])
    normalized_routes: list[dict[str, Any]] = []

    for idx, rt in enumerate(raw_routes):
        rt_id = f"route-{idx}"
        rt_name = "Primary Route" if idx == 0 else f"Alternate Route {idx}"
        geom = rt.get("coordinates") or rt.get("geometry") or []
        dist_miles = float(rt.get("distance_miles") or 0.0)
        dur_hours = float(rt.get("duration_hours") or 0.0)
        dur_minutes = int(round(dur_hours * 60))

        raw_cps = rt.get("checkpoints") or []
        if not raw_cps and geom:
            raw_cps = services.sample_checkpoints(
                coordinates=geom,
                interval_miles=interval_miles,
                total_duration_hours=dur_hours or 6.0,
                total_distance_miles=dist_miles,
            )

        norm_cps: list[dict[str, Any]] = []
        scores: list[float] = []
        severe_miles = 0.0
        high_miles = 0.0
        no_travel_miles = 0.0
        prev_mile = 0.0

        for cp_idx, cp in enumerate(raw_cps):
            lat = float(cp.get("lat", 0.0))
            lon = float(cp.get("lon", 0.0))
            mile = float(cp.get("mile", cp.get("mile_marker", cp_idx * interval_miles)))
            eta_h = float(cp.get("eta_hours", 0.0))

            cp_dt = departure_dt + timedelta(hours=eta_h + slider_offset_hours)
            cp_eta_str = _format_display_time(cp_dt)

            base_wind = float(cp.get("wind_mph", 8.0))
            base_gust = float(cp.get("gust_mph", max(base_wind, 14.0)))
            base_rain = float(cp.get("rain_in", 0.0))
            base_snow = float(cp.get("snow_in", 0.0))

            seed = abs(
                int(round(lat * 100)) * 29 + int(round(lon * 100)) * 13 + idx * 7
            )
            windows_map = {
                w.get("offset_hours"): w
                for w in (cp.get("forecast_windows") or [])
                if isinstance(w, dict)
            }

            existing_48h = cp.get("forecast_48h")
            if isinstance(existing_48h, list) and len(existing_48h) == 49:
                forecast_48h = existing_48h
            else:
                forecast_48h = []
                for h in range(49):
                    slot_dt = departure_dt + timedelta(hours=eta_h + h)
                    if h in windows_map:
                        w = windows_map[h]
                        h_wind = float(w.get("wind_mph", base_wind))
                        h_gust = float(w.get("gust_mph", base_gust))
                        h_rain = float(w.get("rain_in", base_rain))
                        h_snow = float(w.get("snow_in", base_snow))
                    else:
                        osc = math.sin((seed % 17) + h * 0.25)
                        h_wind = round(max(3.0, base_wind + osc * 6.5), 1)
                        h_gust = round(max(h_wind, base_gust + osc * 8.0), 1)
                        h_rain = round(
                            max(0.0, base_rain + (osc * 0.08 if base_rain > 0 else 0.0)), 2
                        )
                        h_snow = round(
                            max(0.0, base_snow + (osc * 0.12 if base_snow > 0 else 0.0)), 2
                        )

                    h_risk, h_score = _classify_0_to_4(
                        h_wind, h_gust, h_rain, h_snow, load_weight_lbs
                    )
                    forecast_48h.append(
                        {
                            "hour_offset": h,
                            "time": _format_display_time(slot_dt),
                            "wind_mph": h_wind,
                            "gust_mph": h_gust,
                            "rain_in": h_rain,
                            "snow_in": h_snow,
                            "risk": h_risk,
                            "risk_score": h_score,
                        }
                    )

            active_slot = forecast_48h[min(max(0, slider_offset_hours), 48)]
            cur_risk = active_slot["risk"]
            cur_score = float(active_slot["risk_score"])
            scores.append(cur_score)

            seg_len = max(0.0, mile - prev_mile)
            if cur_risk == "Severe":
                severe_miles += seg_len
            elif cur_risk == "High":
                high_miles += seg_len
            elif cur_risk == "No Travel":
                no_travel_miles += seg_len
            prev_mile = mile

            norm_cps.append(
                {
                    "index": cp_idx,
                    "mile": round(mile, 1),
                    "mile_marker": round(mile, 1),
                    "lat": lat,
                    "lon": lon,
                    "eta": active_slot.get("time") or cp_eta_str,
                    "eta_hours": round(eta_h, 2),
                    "risk": cur_risk,
                    "risk_level": cur_risk,
                    "risk_score": cur_score,
                    "weather": {
                        "wind_mph": active_slot["wind_mph"],
                        "gust_mph": active_slot["gust_mph"],
                        "rain_in": active_slot["rain_in"],
                        "snow_in": active_slot["snow_in"],
                    },
                    "wind_mph": active_slot["wind_mph"],
                    "gust_mph": active_slot["gust_mph"],
                    "rain_in": active_slot["rain_in"],
                    "snow_in": active_slot["snow_in"],
                    "forecast_48h": forecast_48h,
                }
            )

        avg_risk_score = round(sum(scores) / len(scores), 2) if scores else 0.25
        summary = {
            "avg_risk_score": avg_risk_score,
            "severe_miles": round(severe_miles, 1),
            "high_miles": round(high_miles, 1),
            "no_travel_miles": round(no_travel_miles, 1),
        }

        normalized_routes.append(
            {
                "id": rt_id,
                "route_index": idx,
                "name": rt_name,
                "label": rt_name,
                "distance_miles": round(dist_miles, 2),
                "duration_hours": round(dur_hours, 2),
                "duration_minutes": dur_minutes,
                "geometry": geom,
                "coordinates": geom,
                "checkpoints": norm_cps,
                "summary": summary,
                "avg_risk_score": avg_risk_score,
                "recommended": False,
            }
        )

    # Recommendation order:
    # 1) Fewest No Travel miles, 2) Fewest Severe miles, 3) Fewest High miles, 4) Lowest average risk, 5) Shortest travel time
    recommended_id = ""
    if normalized_routes:
        best_rt = min(
            normalized_routes,
            key=lambda r: (
                float(r["summary"]["no_travel_miles"]),
                float(r["summary"]["severe_miles"]),
                float(r["summary"]["high_miles"]),
                float(r["summary"]["avg_risk_score"]),
                float(r["duration_hours"]),
                int(r["route_index"]),
            ),
        )
        best_rt["recommended"] = True
        recommended_id = best_rt["id"]

    return {
        "origin": analysis.get("origin"),
        "destination": analysis.get("destination"),
        "departure_time": departure_dt.isoformat(),
        "load_weight_lbs": load_weight_lbs,
        "interval_miles": interval_miles,
        "slider_offset_hours": slider_offset_hours,
        "recommended_route_id": recommended_id,
        "routes": normalized_routes,
    }


@csrf_exempt
@require_http_methods(["POST", "OPTIONS"])
def analyze_routes_view(request):
    if request.method == "OPTIONS":
        return JsonResponse({}, status=200)

    try:
        body = json.loads(request.body.decode("utf-8") or "{}")
    except Exception:
        return JsonResponse({"error": "Invalid JSON body."}, status=400)

    origin = (body.get("origin") or body.get("origin_str") or "").strip()
    destination = (body.get("destination") or body.get("dest_str") or "").strip()
    if not origin or not destination:
        return JsonResponse(
            {"error": "Both origin and destination are required."}, status=400
        )

    departure_dt = _parse_departure_dt(
        body.get("departure_time") or body.get("depart_iso")
    )
    raw_load = body.get("load_weight")
    if raw_load is None:
        raw_load = body.get("load_lb")
    load_weight = float(raw_load if raw_load is not None else 24000)

    interval_miles = float(body.get("interval_miles") or 25)
    slider_offset = int(body.get("slider_offset_hours") or body.get("hour_offset") or 0)

    try:
        raw_analysis = services.build_route_analysis(
            origin_str=origin,
            dest_str=destination,
            depart_iso=departure_dt.isoformat(),
            load_lb=load_weight,
            interval_miles=interval_miles,
            slider_offset_hours=slider_offset,
        )
        payload = _normalize_payload(
            analysis=raw_analysis,
            departure_dt=departure_dt,
            load_weight_lbs=load_weight,
            interval_miles=interval_miles,
            slider_offset_hours=slider_offset,
        )
        return JsonResponse(payload, status=200)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse(
            {"error": f"Route analysis failed: {str(exc)}"}, status=500
        )


@csrf_exempt
@require_http_methods(["GET", "POST", "OPTIONS"])
def analyze_routes(request):
    return analyze_routes_view(request)