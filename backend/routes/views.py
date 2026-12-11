from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from . import services


@api_view(["POST"])
def analyze_routes(request):
    data = request.data or {}
    origin = (
        data.get("origin")
        or data.get("origin_query")
        or data.get("source")
        or ""
    ).strip()
    destination = (
        data.get("destination")
        or data.get("destination_query")
        or data.get("target")
        or ""
    ).strip()
    departure_time = data.get("departure_time") or data.get("depart_iso")
    load_weight = data.get("load_weight", data.get("load_weight_lbs", 20000))
    interval = int(data.get("interval_miles", data.get("checkpoint_interval", 25)) or 25)

    if not origin or not destination:
        return Response(
            {"error": "Origin and destination are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if interval not in (10, 25, 50):
        interval = 25

    try:
        if hasattr(services, "analyze_corridor_routes"):
            result = services.analyze_corridor_routes(
                origin_query=origin,
                destination_query=destination,
                departure_time=departure_time,
                load_weight_lbs=float(load_weight),
                checkpoint_interval_miles=float(interval),
            )
        else:
            result = services.build_route_analysis(
                origin_str=origin,
                dest_str=destination,
                depart_iso=departure_time,
                load_lb=float(load_weight),
                interval_miles=interval,
            )
        return Response(result)
    except ValueError as err:
        return Response({"error": str(err)}, status=status.HTTP_400_BAD_REQUEST)
    except Exception as err:
        return Response(
            {"error": f"Failed to compute route forecast: {str(err)}"},
            status=status.HTTP_502_BAD_GATEWAY,
        )