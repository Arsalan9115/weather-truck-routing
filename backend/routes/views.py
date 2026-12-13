import json
from datetime import datetime
from typing import Any

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from . import services


def _normalize_payload(
    analysis: dict[str, Any],
    departure_dt: datetime,
    load_weight_lbs: float,
    interval_miles: float,
    slider_offset_hours: int,
) -> dict[str, Any]:
    raw_routes = (analysis.get("routes") or [])[:3]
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

            forecast_48h = cp["forecast_48h"]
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
                    "eta": active_slot["time"],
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

    departure_raw = body.get("departure_time") or body.get("depart_iso") or ""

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
            depart_iso=departure_raw,
            load_lb=load_weight,
            interval_miles=interval_miles,
            slider_offset_hours=slider_offset,
        )
        departure_dt = datetime.fromisoformat(raw_analysis["departure_time"])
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