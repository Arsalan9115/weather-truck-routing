from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response
from .services import build_route_analysis


@api_view(["POST"])
def analyze_routes(request):
    origin = (request.data.get("origin") or "").strip()
    destination = (request.data.get("destination") or "").strip()
    departure_time = request.data.get("departure_time")
    load_weight = request.data.get("load_weight", 20000)
    interval = int(request.data.get("interval_miles", 25))

    if not origin or not destination or not departure_time:
        return Response(
            {"error": "Origin, destination, and departure_time are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if interval not in (10, 25, 50):
        interval = 25

    try:
        result = build_route_analysis(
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
