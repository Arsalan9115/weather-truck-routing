import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import "./styles.css";

const API_URL =
  import.meta.env.VITE_API_URL || "http://127.0.0.1:8000/api/routes/analyze/";

const RISK_COLOR = {
  Low: "#16a34a",
  Moderate: "#eab308",
  High: "#f97316",
  Severe: "#dc2626",
  "No Travel": "#0f172a",
};

function formatLocalInput(dateObj) {
  const pad = (n) => String(n).padStart(2, "0");
  return `${dateObj.getFullYear()}-${pad(dateObj.getMonth() + 1)}-${pad(
    dateObj.getDate()
  )}T${pad(dateObj.getHours())}:${pad(dateObj.getMinutes())}`;
}

export default function App() {
  const [origin, setOrigin] = useState("Denver, CO");
  const [destination, setDestination] = useState("Salt Lake City, UT");
  const [departureTime, setDepartureTime] = useState(() =>
    formatLocalInput(new Date(Date.now() + 3600 * 1000))
  );
  const [loadWeight, setLoadWeight] = useState("24000");
  const [intervalMiles, setIntervalMiles] = useState("25");
  const [hourOffset, setHourOffset] = useState(0);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [analysis, setAnalysis] = useState(null);
  const [selectedRouteId, setSelectedRouteId] = useState("");
  const [selectedCheckpoint, setSelectedCheckpoint] = useState(null);

  const mapContainerRef = useRef(null);
  const mapInstanceRef = useRef(null);
  const layerGroupRef = useRef(null);

  useEffect(() => {
    if (!mapContainerRef.current || mapInstanceRef.current) return;
    const map = L.map(mapContainerRef.current).setView([39.8, -104.9], 6);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
    const group = L.layerGroup().addTo(map);
    mapInstanceRef.current = map;
    layerGroupRef.current = group;
  }, []);

  const routes = Array.isArray(analysis?.routes)
    ? analysis.routes.filter(Boolean)
    : [];

  const getRouteKey = (rt, idx = 0) => rt?.id ?? rt?.route_index ?? idx;

  const activeRoute =
    routes.find((r, idx) => getRouteKey(r, idx) === selectedRouteId) ||
    routes[0] ||
    null;

  const getCheckpointMile = (cp) => cp?.mile ?? cp?.mile_marker ?? 0;

  useEffect(() => {
    const cps = Array.isArray(activeRoute?.checkpoints)
      ? activeRoute.checkpoints.filter(Boolean)
      : [];
    if (!cps.length) {
      setSelectedCheckpoint(null);
      return;
    }
    const stillExists = cps.find(
      (cp) => getCheckpointMile(cp) === getCheckpointMile(selectedCheckpoint)
    );
    setSelectedCheckpoint(stillExists || cps[0] || null);
  }, [activeRoute]);

  function getCheckpointAtOffset(cp, offset) {
    if (!cp) return null;
    const baseWeather = cp.weather || {};
    const baseRisk = cp.risk || cp.risk_level || "Low";
    const baseWind = cp.wind_mph ?? baseWeather.wind_mph ?? 0;
    const baseGust = cp.gust_mph ?? baseWeather.gust_mph ?? baseWind;
    const baseRain = cp.rain_in ?? baseWeather.rain_in ?? 0;
    const baseSnow = cp.snow_in ?? baseWeather.snow_in ?? 0;
    const baseTime = cp.eta || cp.time || "";

    if (offset === 0) {
      return {
        risk: baseRisk,
        wind_mph: baseWind,
        gust_mph: baseGust,
        rain_in: baseRain,
        snow_in: baseSnow,
        time: baseTime,
      };
    }

    const slots = Array.isArray(cp.forecast_48h) ? cp.forecast_48h : [];
    const slot = slots[offset];
    if (!slot) {
      return {
        risk: baseRisk,
        wind_mph: baseWind,
        gust_mph: baseGust,
        rain_in: baseRain,
        snow_in: baseSnow,
        time: baseTime,
      };
    }

    return {
      risk: slot.risk || slot.risk_level || baseRisk,
      wind_mph: slot.wind_mph ?? baseWind,
      gust_mph: slot.gust_mph ?? slot.wind_mph ?? baseGust,
      rain_in: slot.rain_in ?? baseRain,
      snow_in: slot.snow_in ?? baseSnow,
      time: slot.time || baseTime,
    };
  }

  useEffect(() => {
    const map = mapInstanceRef.current;
    const group = layerGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();
    if (!analysis || !routes.length) return;

    const bounds = [];
    const activeId = activeRoute ? getRouteKey(activeRoute, 0) : null;

    routes.forEach((rt, idx) => {
      const rtId = getRouteKey(rt, idx);
      const isSelected = activeRoute && rtId === activeId;
      const geom = Array.isArray(rt?.geometry)
        ? rt.geometry
        : Array.isArray(rt?.coordinates)
        ? rt.coordinates
        : [];

      if (geom.length > 0) {
        const line = L.polyline(geom, {
          color: isSelected ? "#1d4ed8" : "#94a3b8",
          weight: isSelected ? 4 : 3,
          opacity: isSelected ? 0.55 : 0.35,
          dashArray: isSelected ? undefined : "6 6",
        });
        line.on("click", () => setSelectedRouteId(rtId));
        line.addTo(group);
        geom.forEach(([lat, lon]) => {
          if (typeof lat === "number" && typeof lon === "number") {
            bounds.push([lat, lon]);
          }
        });
      }
    });

    if (activeRoute) {
      const cps = Array.isArray(activeRoute.checkpoints)
        ? activeRoute.checkpoints.filter(Boolean)
        : [];

      for (let i = 0; i < cps.length - 1; i += 1) {
        const a = cps[i];
        const b = cps[i + 1];
        if (
          typeof a?.lat !== "number" ||
          typeof a?.lon !== "number" ||
          typeof b?.lat !== "number" ||
          typeof b?.lon !== "number"
        ) {
          continue;
        }
        const mA = getCheckpointAtOffset(a, hourOffset);
        const segColor = RISK_COLOR[mA?.risk] || "#2563eb";
        L.polyline(
          [
            [a.lat, a.lon],
            [b.lat, b.lon],
          ],
          {
            color: segColor,
            weight: 7,
            opacity: 0.9,
          }
        ).addTo(group);
      }

      cps.forEach((cp) => {
        if (typeof cp?.lat !== "number" || typeof cp?.lon !== "number") return;
        const m = getCheckpointAtOffset(cp, hourOffset);
        const color = RISK_COLOR[m?.risk] || "#2563eb";
        const cpMile = getCheckpointMile(cp);
        const isPicked =
          selectedCheckpoint && getCheckpointMile(selectedCheckpoint) === cpMile;

        L.circleMarker([cp.lat, cp.lon], {
          radius: isPicked ? 18 : 14,
          stroke: false,
          fillColor: color,
          fillOpacity: 0.22,
        }).addTo(group);

        const marker = L.circleMarker([cp.lat, cp.lon], {
          radius: isPicked ? 8 : 6,
          color: "#0f172a",
          weight: isPicked ? 2.5 : 1.5,
          fillColor: color,
          fillOpacity: 0.95,
        });
        marker.bindTooltip(
          `Mile ${cpMile} | +${hourOffset}h: ${m?.risk || "Low"}`
        );
        marker.on("click", () => setSelectedCheckpoint(cp));
        marker.addTo(group);
      });
    }

    if (bounds.length > 0) {
      map.fitBounds(bounds, { padding: [30, 30] });
    }
  }, [analysis, activeRoute, selectedCheckpoint, hourOffset]);

  async function handleAnalyze(e) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      const isoDepart = new Date(departureTime).toISOString();
      const res = await fetch(API_URL, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          origin,
          destination,
          departure_time: isoDepart,
          load_weight: Number(loadWeight),
          interval_miles: Number(intervalMiles),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.error || "Route analysis request failed.");
      }
      setAnalysis(data);
      setHourOffset(0);
      const firstId =
        data?.recommended_route_id ??
        data?.routes?.[0]?.id ??
        data?.routes?.[0]?.route_index ??
        "";
      setSelectedRouteId(firstId);
    } catch (err) {
      setError(err.message || "Unable to connect to backend.");
    } finally {
      setLoading(false);
    }
  }

  const activeMetrics = getCheckpointAtOffset(selectedCheckpoint, hourOffset);
  const activeRouteKey = activeRoute ? getRouteKey(activeRoute, 0) : 0;

  const forecastRows =
    Array.isArray(selectedCheckpoint?.forecast_48h) &&
    selectedCheckpoint.forecast_48h.length > 0
      ? selectedCheckpoint.forecast_48h.filter((_, i) => i % 3 === 0)
      : Array.isArray(selectedCheckpoint?.forecast_windows)
      ? selectedCheckpoint.forecast_windows
      : [];

  return (
    <div>
      <header className="topbar">
        <h1>Corridor Weather &amp; Load Route Planner</h1>
        <span>Dispatch Route &amp; Checkpoint Forecast</span>
      </header>

      <main className="workspace">
        <section className="panel">
          <form
            onSubmit={handleAnalyze}
            style={{ display: "flex", flexDirection: "column", gap: "10px" }}
          >
            <div className="field">
              <label htmlFor="origin">Origin</label>
              <input
                id="origin"
                value={origin}
                onChange={(e) => setOrigin(e.target.value)}
                required
              />
            </div>

            <div className="field">
              <label htmlFor="destination">Destination</label>
              <input
                id="destination"
                value={destination}
                onChange={(e) => setDestination(e.target.value)}
                required
              />
            </div>

            <div className="field">
              <label htmlFor="departure">Departure Time</label>
              <input
                id="departure"
                type="datetime-local"
                value={departureTime}
                onChange={(e) => setDepartureTime(e.target.value)}
                required
              />
            </div>

            <div className="field">
              <label htmlFor="load">Load Weight (lbs)</label>
              <input
                id="load"
                type="number"
                min="0"
                step="500"
                value={loadWeight}
                onChange={(e) => setLoadWeight(e.target.value)}
                required
              />
            </div>

            <div className="field">
              <label htmlFor="interval">Checkpoint Interval (miles)</label>
              <select
                id="interval"
                value={intervalMiles}
                onChange={(e) => setIntervalMiles(e.target.value)}
              >
                <option value="10">Every 10 miles</option>
                <option value="25">Every 25 miles</option>
                <option value="50">Every 50 miles</option>
              </select>
            </div>

            <button type="submit" className="btn-primary" disabled={loading}>
              {loading ? "Analyzing Corridor..." : "Analyze Routes"}
            </button>
          </form>

          {error && <div className="error-box">{error}</div>}

          {routes.length > 0 && (
            <div className="route-list">
              {routes.map((rt, idx) => {
                const rtId = getRouteKey(rt, idx);
                const isActive = activeRoute && rtId === activeRouteKey;
                const summary = rt?.summary || {};
                const avgScore =
                  rt?.avg_risk_score ?? summary?.avg_risk_score ?? 0;
                const severeMiles = summary?.severe_miles ?? 0;
                const highMiles =
                  summary?.high_miles ?? rt?.high_risk_miles ?? 0;
                const noTravelMiles = summary?.no_travel_miles ?? 0;
                const durationMin =
                  rt?.duration_minutes ??
                  Math.round((rt?.duration_hours || 0) * 60);

                return (
                  <div
                    key={rtId}
                    className={`route-card ${isActive ? "active" : ""}`}
                    onClick={() => setSelectedRouteId(rtId)}
                  >
                    <div className="route-head">
                      <span>{rt?.name || rt?.label || `Route ${idx + 1}`}</span>
                      {rt?.recommended && (
                        <span className="badge-rec">Recommended</span>
                      )}
                    </div>
                    <div className="route-meta">
                      {rt?.distance_miles ?? 0} mi ·{" "}
                      {Math.round(durationMin / 60)}h {durationMin % 60}m · Avg
                      Score: {avgScore}
                    </div>
                    <div className="route-meta">
                      Severe: {severeMiles} mi · High: {highMiles} mi · No
                      Travel: {noTravelMiles} mi
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className="right-col">
          <div className="slider-bar">
            <div className="slider-top">
              <span>0–48 Hour Corridor Forecast Slider: +{hourOffset}h</span>
              <input
                type="range"
                min="0"
                max="48"
                step="1"
                value={hourOffset}
                onChange={(e) => setHourOffset(Number(e.target.value))}
                style={{ width: "260px" }}
              />
            </div>
            <div className="legend-row">
              {Object.entries(RISK_COLOR).map(([label, hex]) => (
                <span key={label} className="legend-item">
                  <span
                    className="legend-dot"
                    style={{ backgroundColor: hex }}
                  />
                  {label}
                </span>
              ))}
            </div>
          </div>

          <div ref={mapContainerRef} className="map-box" />

          {selectedCheckpoint && activeMetrics && (
            <div className="detail-card">
              <h2>
                Checkpoint at Mile {getCheckpointMile(selectedCheckpoint)} (
                {activeRoute?.name || activeRoute?.label || "Route"})
              </h2>

              <div className="metrics-grid">
                <div className="metric-item">
                  <small>ETA / Forecast Time</small>
                  <strong>
                    {hourOffset === 0 && selectedCheckpoint.eta
                      ? new Date(selectedCheckpoint.eta).toLocaleString()
                      : String(activeMetrics.time || "").replace("T", " ") +
                        " UTC"}
                  </strong>
                </div>
                <div className="metric-item">
                  <small>Risk Level (+{hourOffset}h)</small>
                  <span className={`risk-pill risk-${activeMetrics.risk}`}>
                    {activeMetrics.risk}
                  </span>
                </div>
                <div className="metric-item">
                  <small>Wind / Gust</small>
                  <strong>
                    {activeMetrics.wind_mph} / {activeMetrics.gust_mph} mph
                  </strong>
                </div>
                <div className="metric-item">
                  <small>Rain / Snow</small>
                  <strong>
                    {activeMetrics.rain_in} in / {activeMetrics.snow_in} in
                  </strong>
                </div>
              </div>

              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Hour</th>
                      <th>Time (UTC)</th>
                      <th>Wind (mph)</th>
                      <th>Rain (in/hr)</th>
                      <th>Snow (in/hr)</th>
                      <th>Risk</th>
                    </tr>
                  </thead>
                  <tbody>
                    {forecastRows.map((row, rIdx) => {
                      const hr =
                        row?.hour_offset ?? row?.offset_hours ?? rIdx * 3;
                      const hrTime =
                        row?.time ||
                        (selectedCheckpoint.eta
                          ? new Date(
                              new Date(selectedCheckpoint.eta).getTime() +
                                hr * 3600 * 1000
                            )
                              .toISOString()
                              .slice(0, 16)
                          : `+${hr}h`);
                      return (
                        <tr key={hr}>
                          <td>+{hr}h</td>
                          <td>{String(hrTime).replace("T", " ")}</td>
                          <td>{row?.wind_mph ?? 0}</td>
                          <td>{row?.rain_in ?? 0}</td>
                          <td>{row?.snow_in ?? 0}</td>
                          <td>{row?.risk || row?.risk_level || "Low"}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}