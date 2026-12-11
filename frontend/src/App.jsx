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

  const routes = analysis?.routes || [];
  const activeRoute =
    routes.find((r) => r.id === selectedRouteId) || routes[0] || null;

  useEffect(() => {
    if (!activeRoute) {
      setSelectedCheckpoint(null);
      return;
    }
    const stillExists = activeRoute.checkpoints.find(
      (cp) => cp.mile === selectedCheckpoint?.mile
    );
    setSelectedCheckpoint(stillExists || activeRoute.checkpoints[0] || null);
  }, [activeRoute]);

  function getCheckpointAtOffset(cp, offset) {
    if (!cp) return null;
    if (offset === 0) {
      return {
        risk: cp.risk,
        wind_mph: cp.weather.wind_mph,
        gust_mph: cp.weather.gust_mph,
        rain_in: cp.weather.rain_in,
        snow_in: cp.weather.snow_in,
        time: cp.eta,
      };
    }
    const slot = (cp.forecast_48h || [])[offset];
    if (!slot) {
      return {
        risk: cp.risk,
        wind_mph: cp.weather.wind_mph,
        gust_mph: cp.weather.gust_mph,
        rain_in: cp.weather.rain_in,
        snow_in: cp.weather.snow_in,
        time: cp.eta,
      };
    }
    return {
      risk: slot.risk,
      wind_mph: slot.wind_mph,
      gust_mph: slot.gust_mph ?? slot.wind_mph,
      rain_in: slot.rain_in,
      snow_in: slot.snow_in,
      time: slot.time,
    };
  }

  useEffect(() => {
    const map = mapInstanceRef.current;
    const group = layerGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();
    if (!analysis || !routes.length) return;

    const bounds = [];

    routes.forEach((rt) => {
      const isSelected = activeRoute && rt.id === activeRoute.id;
      const line = L.polyline(rt.geometry, {
        color: isSelected ? "#1d4ed8" : "#94a3b8",
        weight: isSelected ? 4 : 3,
        opacity: isSelected ? 0.55 : 0.35,
        dashArray: isSelected ? undefined : "6 6",
      });
      line.on("click", () => setSelectedRouteId(rt.id));
      line.addTo(group);
      rt.geometry.forEach(([lat, lon]) => bounds.push([lat, lon]));
    });

    if (activeRoute) {
      const cps = activeRoute.checkpoints || [];
      for (let i = 0; i < cps.length - 1; i += 1) {
        const a = cps[i];
        const b = cps[i + 1];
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
        const m = getCheckpointAtOffset(cp, hourOffset);
        const color = RISK_COLOR[m?.risk] || "#2563eb";
        const isPicked =
          selectedCheckpoint && selectedCheckpoint.mile === cp.mile;

        // Soft heatmap halo around checkpoint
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
        marker.bindTooltip(`Mile ${cp.mile} | +${hourOffset}h: ${m?.risk}`);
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
      setSelectedRouteId(data.recommended_route_id || data.routes?.[0]?.id || "");
    } catch (err) {
      setError(err.message || "Unable to connect to backend.");
    } finally {
      setLoading(false);
    }
  }

  const activeMetrics = getCheckpointAtOffset(selectedCheckpoint, hourOffset);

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
              {routes.map((rt) => {
                const isActive = activeRoute && rt.id === activeRoute.id;
                return (
                  <div
                    key={rt.id}
                    className={`route-card ${isActive ? "active" : ""}`}
                    onClick={() => setSelectedRouteId(rt.id)}
                  >
                    <div className="route-head">
                      <span>{rt.name}</span>
                      {rt.recommended && (
                        <span className="badge-rec">Recommended</span>
                      )}
                    </div>
                    <div className="route-meta">
                      {rt.distance_miles} mi ·{" "}
                      {Math.round(rt.duration_minutes / 60)}h{" "}
                      {rt.duration_minutes % 60}m · Avg Score:{" "}
                      {rt.summary.avg_risk_score}
                    </div>
                    <div className="route-meta">
                      Severe: {rt.summary.severe_miles} mi · High:{" "}
                      {rt.summary.high_miles} mi · No Travel:{" "}
                      {rt.summary.no_travel_miles} mi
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
                Checkpoint at Mile {selectedCheckpoint.mile} ({activeRoute?.name})
              </h2>

              <div className="metrics-grid">
                <div className="metric-item">
                  <small>ETA / Forecast Time</small>
                  <strong>
                    {hourOffset === 0
                      ? new Date(selectedCheckpoint.eta).toLocaleString()
                      : activeMetrics.time.replace("T", " ") + " UTC"}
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
                    {(selectedCheckpoint.forecast_48h || [])
                      .filter((_, i) => i % 3 === 0)
                      .map((row) => (
                        <tr key={row.hour_offset}>
                          <td>+{row.hour_offset}h</td>
                          <td>{row.time.replace("T", " ")}</td>
                          <td>{row.wind_mph}</td>
                          <td>{row.rain_in}</td>
                          <td>{row.snow_in}</td>
                          <td>{row.risk}</td>
                        </tr>
                      ))}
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
