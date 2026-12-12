import React, { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

const API_BASE =
  import.meta.env.VITE_API_BASE_URL ||
  "https://weather-truck-routing-jvg0.onrender.com";

const RISK_COLOR = {
  Low: "#16a34a",
  Moderate: "#eab308",
  High: "#f97316",
  Severe: "#dc2626",
  "No Travel": "#111827",
};

function defaultDepartureLocal() {
  const now = new Date();
  now.setMinutes(now.getMinutes() - now.getTimezoneOffset());
  return now.toISOString().slice(0, 16);
}

function formatDuration(hoursVal) {
  const h = Number(hoursVal || 0);
  const totalMins = Math.max(0, Math.round(h * 60));
  const hrs = Math.floor(totalMins / 60);
  const mins = totalMins % 60;
  return `${hrs}h ${mins}m`;
}

function getCheckpointAtOffset(cp, hourOffset) {
  const list = Array.isArray(cp?.forecast_48h) ? cp.forecast_48h : [];
  if (list.length > 0) {
    const idx = Math.max(0, Math.min(Number(hourOffset || 0), list.length - 1));
    const slot = list[idx];
    return {
      time: slot.time || cp.eta || "",
      risk: slot.risk || cp.risk || "Low",
      riskScore:
        typeof slot.risk_score === "number" ? slot.risk_score : cp.risk_score ?? 0.2,
      wind: slot.wind_mph ?? cp.weather?.wind_mph ?? cp.wind_mph ?? 0,
      gust: slot.gust_mph ?? cp.weather?.gust_mph ?? cp.gust_mph ?? 0,
      rain: slot.rain_in ?? cp.weather?.rain_in ?? cp.rain_in ?? 0,
      snow: slot.snow_in ?? cp.weather?.snow_in ?? cp.snow_in ?? 0,
    };
  }
  return {
    time: cp?.eta || "",
    risk: cp?.risk || cp?.risk_level || "Low",
    riskScore: typeof cp?.risk_score === "number" ? cp.risk_score : 0.2,
    wind: cp?.weather?.wind_mph ?? cp?.wind_mph ?? 0,
    gust: cp?.weather?.gust_mph ?? cp?.gust_mph ?? 0,
    rain: cp?.weather?.rain_in ?? cp?.rain_in ?? 0,
    snow: cp?.weather?.snow_in ?? cp?.snow_in ?? 0,
  };
}

export default function App() {
  const [origin, setOrigin] = useState("Denver, CO");
  const [destination, setDestination] = useState("Salt Lake City, UT");
  const [departureTime, setDepartureTime] = useState(defaultDepartureLocal);
  const [loadWeight, setLoadWeight] = useState(45000);
  const [intervalMiles, setIntervalMiles] = useState(25);
  const [hourOffset, setHourOffset] = useState(0);

  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [result, setResult] = useState(null);
  const [selectedRouteId, setSelectedRouteId] = useState("");
  const [selectedCheckpointIdx, setSelectedCheckpointIdx] = useState(0);

  const mapContainerRef = useRef(null);
  const mapInstanceRef = useRef(null);
  const overlayGroupRef = useRef(null);

  const routes = useMemo(() => {
    const raw = Array.isArray(result?.routes) ? result.routes : [];
    // Sort recommended route first for immediate clarity
    return [...raw].sort((a, b) => {
      if (a?.recommended && !b?.recommended) return -1;
      if (!a?.recommended && b?.recommended) return 1;
      return (a?.route_index ?? 0) - (b?.route_index ?? 0);
    });
  }, [result]);

  const activeRoute = useMemo(() => {
    if (!routes.length) return null;
    return (
      routes.find((r) => r.id === selectedRouteId) ||
      routes.find((r) => r.recommended) ||
      routes[0]
    );
  }, [routes, selectedRouteId]);

  const recommendedRoute = useMemo(
    () => routes.find((r) => r.recommended) || routes[0] || null,
    [routes]
  );

  const checkpoints = useMemo(
    () => (Array.isArray(activeRoute?.checkpoints) ? activeRoute.checkpoints : []),
    [activeRoute]
  );

  const activeCheckpoint =
    checkpoints[selectedCheckpointIdx] || checkpoints[0] || null;

  const activeMetrics = useMemo(
    () => getCheckpointAtOffset(activeCheckpoint, hourOffset),
    [activeCheckpoint, hourOffset]
  );

  const dynamicRouteSummary = useMemo(() => {
    if (!activeRoute) return null;
    if (!checkpoints.length) {
      return activeRoute.summary || {
        avg_risk_score: activeRoute.avg_risk_score ?? 0,
        severe_miles: 0,
        high_miles: 0,
        no_travel_miles: 0,
      };
    }
    let severeMi = 0;
    let highMi = 0;
    let noTravelMi = 0;
    let sumScore = 0;
    let prevMi = 0;

    checkpoints.forEach((cp, i) => {
      const m = getCheckpointAtOffset(cp, hourOffset);
      sumScore += Number(m.riskScore ?? 0);
      const curMi = Number(cp.mile ?? cp.mile_marker ?? i * intervalMiles);
      const seg = Math.max(0, curMi - prevMi);
      if (m.risk === "Severe") severeMi += seg;
      else if (m.risk === "High") highMi += seg;
      else if (m.risk === "No Travel") noTravelMi += seg;
      prevMi = curMi;
    });

    return {
      avg_risk_score: Number((sumScore / checkpoints.length).toFixed(2)),
      severe_miles: Number(severeMi.toFixed(1)),
      high_miles: Number(highMi.toFixed(1)),
      no_travel_miles: Number(noTravelMi.toFixed(1)),
    };
  }, [activeRoute, checkpoints, hourOffset, intervalMiles]);

  async function handleAnalyze(e) {
    if (e) e.preventDefault();
    setLoading(true);
    setError("");
    try {
      const isoDeparture = departureTime
        ? new Date(departureTime).toISOString()
        : new Date().toISOString();

      const resp = await fetch(`${API_BASE}/api/routes/analyze/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          origin: origin.trim(),
          destination: destination.trim(),
          departure_time: isoDeparture,
          load_weight: Number(loadWeight),
          interval_miles: Number(intervalMiles),
          slider_offset_hours: Number(hourOffset),
        }),
      });

      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data?.error || "Failed to analyze routes.");
      }

      setResult(data);
      const rec =
        (data.routes || []).find((r) => r.recommended) ||
        (data.routes && data.routes[0]);
      setSelectedRouteId(rec?.id || "");
      setSelectedCheckpointIdx(0);
    } catch (err) {
      setError(err.message || "Network error while analyzing routes.");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    handleAnalyze();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!mapContainerRef.current || mapInstanceRef.current) return;
    const map = L.map(mapContainerRef.current).setView([39.7392, -104.9903], 6);
    L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: "&copy; OpenStreetMap contributors",
    }).addTo(map);
    overlayGroupRef.current = L.layerGroup().addTo(map);
    mapInstanceRef.current = map;
  }, []);

  useEffect(() => {
    const map = mapInstanceRef.current;
    const group = overlayGroupRef.current;
    if (!map || !group) return;

    group.clearLayers();
    const bounds = [];

    // Draw all 3 routes (non-active routes subdued, active route highlighted)
    routes.forEach((rt) => {
      const coords = Array.isArray(rt.geometry)
        ? rt.geometry
        : Array.isArray(rt.coordinates)
        ? rt.coordinates
        : [];
      if (!coords.length) return;
      coords.forEach((pt) => bounds.push(pt));

      const isActive = activeRoute && rt.id === activeRoute.id;
      L.polyline(coords, {
        color: isActive ? "#1d4ed8" : "#94a3b8",
        weight: isActive ? 5 : 3,
        opacity: isActive ? 0.9 : 0.45,
        dashArray: isActive ? null : "6 6",
      })
        .bindPopup(
          `<strong>${rt.name || rt.label}</strong><br/>` +
            `${rt.distance_miles} mi · ${formatDuration(rt.duration_hours)}<br/>` +
            `Avg Risk: ${rt.summary?.avg_risk_score ?? rt.avg_risk_score} / 4.0` +
            (rt.recommended ? "<br/><em>Recommended Route</em>" : "")
        )
        .addTo(group);
    });

    if (activeRoute) {
      const cps = Array.isArray(activeRoute.checkpoints)
        ? activeRoute.checkpoints
        : [];

      // Weather heatmap corridor band along checkpoints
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
        const heatColor = RISK_COLOR[mA.risk] || "#16a34a";

        L.polyline(
          [
            [a.lat, a.lon],
            [b.lat, b.lon],
          ],
          {
            color: heatColor,
            weight: 26,
            opacity: 0.25,
            lineCap: "round",
          }
        ).addTo(group);

        L.polyline(
          [
            [a.lat, a.lon],
            [b.lat, b.lon],
          ],
          {
            color: heatColor,
            weight: 6,
            opacity: 0.92,
          }
        ).addTo(group);
      }

      // Checkpoint markers
      cps.forEach((cp, idx) => {
        if (typeof cp?.lat !== "number" || typeof cp?.lon !== "number") return;
        const m = getCheckpointAtOffset(cp, hourOffset);
        const color = RISK_COLOR[m.risk] || "#16a34a";
        const isSelected = idx === selectedCheckpointIdx;

        const marker = L.circleMarker([cp.lat, cp.lon], {
          radius: isSelected ? 9 : 6.5,
          fillColor: color,
          color: isSelected ? "#0f172a" : "#ffffff",
          weight: isSelected ? 3 : 1.5,
          opacity: 1,
          fillOpacity: 0.95,
        })
          .bindPopup(
            `<strong>Mile ${cp.mile ?? cp.mile_marker ?? idx * intervalMiles}</strong><br/>` +
              `ETA: ${m.time || "—"}<br/>` +
              `Risk: <strong>${m.risk}</strong> (${m.riskScore}/4.0)<br/>` +
              `Wind: ${m.wind} mph (Gust ${m.gust})<br/>` +
              `Rain: ${m.rain} in/hr · Snow: ${m.snow} in/hr`
          )
          .on("click", () => setSelectedCheckpointIdx(idx))
          .addTo(group);

        if (isSelected) {
          marker.bringToFront();
        }
      });
    }

    if (bounds.length > 1) {
      map.fitBounds(bounds, { padding: [30, 30] });
    }
  }, [routes, activeRoute, hourOffset, selectedCheckpointIdx, intervalMiles]);

  const hourlyRows = useMemo(() => {
    if (!activeCheckpoint) return [];
    const list = Array.isArray(activeCheckpoint.forecast_48h)
      ? activeCheckpoint.forecast_48h
      : [];
    const baseHour = Number(hourOffset || 0);
    return [0, 3, 6, 9, 12].map((step) => {
      const idx = Math.max(0, Math.min(baseHour + step, list.length - 1));
      return { step: baseHour + step, data: list[idx] || null };
    });
  }, [activeCheckpoint, hourOffset]);

  return (
    <div style={{ fontFamily: "system-ui, sans-serif", minHeight: "100vh", background: "#f8fafc", color: "#0f172a" }}>
      <header style={{ background: "#0f172a", color: "#fff", padding: "14px 24px", display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h1 style={{ margin: 0, fontSize: "1.15rem" }}>Corridor Weather &amp; Load Route Planner</h1>
        <span style={{ fontSize: "0.85rem", color: "#cbd5e1" }}>0–4 Risk Scale · 3 Corridor Options · 48h Heatmap</span>
      </header>

      <div style={{ display: "grid", gridTemplateColumns: "330px 1fr", gap: "16px", padding: "16px" }}>
        {/* Left Sidebar: Inputs & 3 Route Options */}
        <aside style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
          <form onSubmit={handleAnalyze} style={{ background: "#fff", padding: "14px", borderRadius: "10px", border: "1px solid #e2e8f0", display: "flex", flexDirection: "column", gap: "10px" }}>
            <label style={{ fontSize: "0.85rem", fontWeight: 600 }}>
              Origin
              <input value={origin} onChange={(e) => setOrigin(e.target.value)} required style={{ width: "100%", padding: "7px 9px", marginTop: "4px", borderRadius: "6px", border: "1px solid #cbd5e1" }} />
            </label>

            <label style={{ fontSize: "0.85rem", fontWeight: 600 }}>
              Destination
              <input value={destination} onChange={(e) => setDestination(e.target.value)} required style={{ width: "100%", padding: "7px 9px", marginTop: "4px", borderRadius: "6px", border: "1px solid #cbd5e1" }} />
            </label>

            <label style={{ fontSize: "0.85rem", fontWeight: 600 }}>
              Departure Time
              <input type="datetime-local" value={departureTime} onChange={(e) => setDepartureTime(e.target.value)} style={{ width: "100%", padding: "7px 9px", marginTop: "4px", borderRadius: "6px", border: "1px solid #cbd5e1" }} />
            </label>

            <label style={{ fontSize: "0.85rem", fontWeight: 600 }}>
              Load Weight (lbs)
              <input type="number" min={0} max={120000} step={500} value={loadWeight} onChange={(e) => setLoadWeight(e.target.value)} style={{ width: "100%", padding: "7px 9px", marginTop: "4px", borderRadius: "6px", border: "1px solid #cbd5e1" }} />
            </label>

            <label style={{ fontSize: "0.85rem", fontWeight: 600 }}>
              Checkpoint Interval (miles)
              <select value={intervalMiles} onChange={(e) => setIntervalMiles(Number(e.target.value))} style={{ width: "100%", padding: "7px 9px", marginTop: "4px", borderRadius: "6px", border: "1px solid #cbd5e1" }}>
                <option value={10}>Every 10 miles</option>
                <option value={25}>Every 25 miles</option>
                <option value={50}>Every 50 miles</option>
              </select>
            </label>

            <button type="submit" disabled={loading} style={{ background: "#0f172a", color: "#fff", padding: "10px", border: "none", borderRadius: "7px", fontWeight: 600, cursor: "pointer" }}>
              {loading ? "Analyzing Corridor..." : "Analyze Routes"}
            </button>

            {error && (
              <div style={{ background: "#fef2f2", color: "#b91c1c", padding: "8px 10px", borderRadius: "6px", fontSize: "0.82rem" }}>
                {error}
              </div>
            )}
          </form>

          {recommendedRoute && (
            <div style={{ background: "#ecfdf5", border: "1px solid #6ee7b7", borderRadius: "10px", padding: "10px 12px", fontSize: "0.82rem" }}>
              <strong>Recommended: {recommendedRoute.name || recommendedRoute.label}</strong>
              <div style={{ marginTop: "3px", color: "#065f46" }}>
                Severe: {recommendedRoute.summary?.severe_miles ?? 0} mi · High:{" "}
                {recommendedRoute.summary?.high_miles ?? 0} mi · Avg Risk:{" "}
                {recommendedRoute.summary?.avg_risk_score ?? recommendedRoute.avg_risk_score}/4.0 ·{" "}
                {formatDuration(recommendedRoute.duration_hours)}
              </div>
            </div>
          )}

          <div style={{ display: "flex", flexDirection: "column", gap: "8px" }}>
            {routes.map((rt) => {
              const isSelected = activeRoute && rt.id === activeRoute.id;
              const avgVal = rt.summary?.avg_risk_score ?? rt.avg_risk_score ?? 0;
              return (
                <div
                  key={rt.id}
                  onClick={() => {
                    setSelectedRouteId(rt.id);
                    setSelectedCheckpointIdx(0);
                  }}
                  style={{
                    background: isSelected ? "#eff6ff" : "#fff",
                    border: isSelected ? "2px solid #2563eb" : "1px solid #e2e8f0",
                    borderRadius: "10px",
                    padding: "11px 12px",
                    cursor: "pointer",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "6px" }}>
                    <strong style={{ fontSize: "0.95rem" }}>{rt.name || rt.label}</strong>
                    {rt.recommended && (
                      <span style={{ background: "#16a34a", color: "#fff", fontSize: "0.72rem", fontWeight: 700, padding: "2px 8px", borderRadius: "999px" }}>
                        Recommended
                      </span>
                    )}
                  </div>
                  <div style={{ fontSize: "0.82rem", color: "#334155", marginTop: "4px" }}>
                    {rt.distance_miles} mi · {formatDuration(rt.duration_hours)} · Avg Score:{" "}
                    <strong>{avgVal}</strong> / 4.0
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "#64748b", marginTop: "3px" }}>
                    Severe: {rt.summary?.severe_miles ?? 0} mi · High:{" "}
                    {rt.summary?.high_miles ?? 0} mi · No Travel:{" "}
                    {rt.summary?.no_travel_miles ?? 0} mi
                  </div>
                </div>
              );
            })}
          </div>
        </aside>

        {/* Right Main Area: Slider, Heatmap Map, Checkpoint ETA & Forecast Table */}
        <main style={{ display: "flex", flexDirection: "column", gap: "14px" }}>
          <div style={{ background: "#fff", padding: "12px 16px", borderRadius: "10px", border: "1px solid #e2e8f0" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "10px" }}>
              <div>
                <strong>0–48 Hour Corridor Forecast Slider: +{hourOffset}h</strong>
                <div style={{ display: "flex", gap: "12px", fontSize: "0.78rem", marginTop: "4px" }}>
                  {Object.entries(RISK_COLOR).map(([lvl, hex]) => (
                    <span key={lvl} style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                      <span style={{ width: "9px", height: "9px", borderRadius: "50%", background: hex, display: "inline-block" }} />
                      {lvl}
                    </span>
                  ))}
                </div>
              </div>
              <input
                type="range"
                min={0}
                max={48}
                step={1}
                value={hourOffset}
                onChange={(e) => setHourOffset(Number(e.target.value))}
                style={{ width: "260px" }}
              />
            </div>

            {activeRoute && dynamicRouteSummary && (
              <div style={{ marginTop: "10px", paddingTop: "8px", borderTop: "1px solid #f1f5f9", fontSize: "0.82rem", color: "#334155", display: "flex", gap: "18px", flexWrap: "wrap" }}>
                <span><strong>Selected:</strong> {activeRoute.name || activeRoute.label}</span>
                <span><strong>Avg Risk (@ +{hourOffset}h):</strong> {dynamicRouteSummary.avg_risk_score} / 4.0</span>
                <span><strong>Severe Miles:</strong> {dynamicRouteSummary.severe_miles} mi</span>
                <span><strong>High Miles:</strong> {dynamicRouteSummary.high_miles} mi</span>
                <span><strong>No Travel Miles:</strong> {dynamicRouteSummary.no_travel_miles} mi</span>
              </div>
            )}
          </div>

          <div
            ref={mapContainerRef}
            style={{ width: "100%", height: "390px", borderRadius: "10px", border: "1px solid #cbd5e1", overflow: "hidden" }}
          />

          {activeCheckpoint && (
            <div style={{ background: "#fff", padding: "14px 16px", borderRadius: "10px", border: "1px solid #e2e8f0" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "8px", marginBottom: "10px" }}>
                <h2 style={{ margin: 0, fontSize: "1rem" }}>
                  Checkpoint at Mile {activeCheckpoint.mile ?? activeCheckpoint.mile_marker ?? 0} ({activeRoute?.name || activeRoute?.label})
                </h2>
                <div style={{ display: "flex", gap: "6px", flexWrap: "wrap" }}>
                  {checkpoints.map((cp, idx) => (
                    <button
                      key={idx}
                      type="button"
                      onClick={() => setSelectedCheckpointIdx(idx)}
                      style={{
                        padding: "4px 8px",
                        fontSize: "0.75rem",
                        borderRadius: "6px",
                        border: idx === selectedCheckpointIdx ? "1.5px solid #0f172a" : "1px solid #cbd5e1",
                        background: idx === selectedCheckpointIdx ? "#0f172a" : "#f8fafc",
                        color: idx === selectedCheckpointIdx ? "#fff" : "#0f172a",
                        cursor: "pointer",
                      }}
                    >
                      Mi {cp.mile ?? cp.mile_marker ?? idx * intervalMiles}
                    </button>
                  ))}
                </div>
              </div>

              <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "10px", marginBottom: "14px" }}>
                <div style={{ background: "#f8fafc", padding: "10px", borderRadius: "8px" }}>
                  <div style={{ fontSize: "0.75rem", color: "#64748b" }}>ETA / Forecast Time</div>
                  <strong style={{ fontSize: "0.88rem" }}>{activeMetrics.time || "—"}</strong>
                </div>
                <div style={{ background: "#f8fafc", padding: "10px", borderRadius: "8px" }}>
                  <div style={{ fontSize: "0.75rem", color: "#64748b" }}>Risk Level &amp; Score</div>
                  <strong style={{ fontSize: "0.92rem", color: RISK_COLOR[activeMetrics.risk] || "#0f172a" }}>
                    {activeMetrics.risk} ({activeMetrics.riskScore}/4.0)
                  </strong>
                </div>
                <div style={{ background: "#f8fafc", padding: "10px", borderRadius: "8px" }}>
                  <div style={{ fontSize: "0.75rem", color: "#64748b" }}>Wind / Gust</div>
                  <strong style={{ fontSize: "0.92rem" }}>
                    {activeMetrics.wind} / {activeMetrics.gust} mph
                  </strong>
                </div>
                <div style={{ background: "#f8fafc", padding: "10px", borderRadius: "8px" }}>
                  <div style={{ fontSize: "0.75rem", color: "#64748b" }}>Rain / Snow</div>
                  <strong style={{ fontSize: "0.92rem" }}>
                    {activeMetrics.rain} in/hr / {activeMetrics.snow} in/hr
                  </strong>
                </div>
              </div>

              <table style={{ width: "100%", borderCollapse: "collapse", fontSize: "0.84rem" }}>
                <thead>
                  <tr style={{ textAlign: "left", borderBottom: "1px solid #e2e8f0", color: "#475569" }}>
                    <th style={{ padding: "8px 6px" }}>Offset</th>
                    <th style={{ padding: "8px 6px" }}>ETA / Date-Time</th>
                    <th style={{ padding: "8px 6px" }}>Wind (mph)</th>
                    <th style={{ padding: "8px 6px" }}>Rain (in/hr)</th>
                    <th style={{ padding: "8px 6px" }}>Snow (in/hr)</th>
                    <th style={{ padding: "8px 6px" }}>Risk (0–4)</th>
                  </tr>
                </thead>
                <tbody>
                  {hourlyRows.map(({ step, data }) => (
                    <tr key={step} style={{ borderBottom: "1px solid #f1f5f9" }}>
                      <td style={{ padding: "7px 6px" }}>+{step}h</td>
                      <td style={{ padding: "7px 6px" }}>{data?.time || "—"}</td>
                      <td style={{ padding: "7px 6px" }}>{data?.wind_mph ?? "—"}</td>
                      <td style={{ padding: "7px 6px" }}>{data?.rain_in ?? "—"}</td>
                      <td style={{ padding: "7px 6px" }}>{data?.snow_in ?? "—"}</td>
                      <td style={{ padding: "7px 6px", fontWeight: 600, color: RISK_COLOR[data?.risk] || "#0f172a" }}>
                        {data?.risk ?? "Low"} ({data?.risk_score ?? 0.2})
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </main>
      </div>
    </div>
  );
}