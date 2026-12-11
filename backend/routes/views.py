def build_route_analysis(
    origin_str: str = "",
    dest_str: str = "",
    depart_iso: str | None = None,
    load_lb: float = 20000.0,
    interval_miles: float = 25.0,
    slider_offset_hours: int = 0,
    **kwargs: Any,
) -> dict[str, Any]:
    resolved_origin = (
        origin_str
        or kwargs.get("origin")
        or kwargs.get("origin_query")
        or ""
    )
    resolved_dest = (
        dest_str
        or kwargs.get("destination")
        or kwargs.get("destination_query")
        or ""
    )
    resolved_depart = depart_iso or kwargs.get("departure_time")
    resolved_load = kwargs.get("load_weight_lbs", kwargs.get("load_weight", load_lb))
    resolved_interval = kwargs.get(
        "checkpoint_interval_miles",
        kwargs.get("checkpoint_interval", interval_miles),
    )
    resolved_offset = kwargs.get(
        "hours_offset",
        kwargs.get("slider_offset_hours", slider_offset_hours),
    )

    return analyze_corridor_routes(
        origin_query=str(resolved_origin).strip(),
        destination_query=str(resolved_dest).strip(),
        departure_time=resolved_depart,
        load_weight_lbs=float(resolved_load),
        checkpoint_interval_miles=float(resolved_interval),
        slider_offset_hours=int(resolved_offset or 0),
    )