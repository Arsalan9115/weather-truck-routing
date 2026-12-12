# Corridor Weather & Load Route Planner

A full-stack **React + Django** web application that evaluates commercial truck routes against corridor weather forecasts, gross vehicle load weight, and estimated checkpoint arrival times (ETAs)[cite: 4].

## Live Links
- **Frontend (Vercel):** https://weather-truck-routing-ten.vercel.app
- **Backend API (Render):** https://weather-truck-routing-jvg0.onrender.com/api/routes/analyze/

## Features
- **3 Route Options:** Generates primary and alternate routes via OSRM and ensures a third corridor option is available when fewer than three alternatives are returned[cite: 4].
- **ETA-Aligned Weather Sampling:** Samples hourly weather every **10, 25, or 50 miles** using the truck's estimated arrival time at each checkpoint[cite: 4].
- **0–4 Risk Scale & Load Weight Rules:** Evaluates wind, rain, snow, and truck load weight (`lbs`) into `Low`, `Moderate`, `High`, `Severe`, and `No Travel` classifications[cite: 4, 5].
- **4-Level Route Recommendation:** Selects the recommended route using:
  1. Fewest **Severe** miles[cite: 5]
  2. Fewest **High** miles[cite: 5]
  3. Lowest **Average Risk Score** (0–4 scale)[cite: 5]
  4. Shortest **Travel Time**[cite: 5]
- **Corridor Heatmap & 0–48h Forecast Slider:** Interactive Leaflet map with a translucent weather risk heatmap corridor, checkpoint markers, ETA/risk details, and a `0–48` hour forecast offset slider[cite: 4].

## Weather Risk & Load Thresholds

| Condition | Low | Moderate | High | Severe | No Travel |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Wind** | `< 25 mph` | `25–34 mph` | `35–44 mph` | `45–54 mph` | `≥ 55 mph` |
| **Rain** | `< 0.10 in/hr` | `0.10–0.25 in/hr` | `0.25–0.50 in/hr` | `0.50–1.00 in/hr` | `> 1.00 in/hr` |
| **Snow** | `< 0.5 in/hr` | `0.5–1.0 in/hr` | `1.0–2.0 in/hr` | `2.0–3.0 in/hr` | `> 3.0 in/hr` |[cite: 5]

### Load Weight Rules
- `≥ 55 mph` → **No Travel** for any load[cite: 5]
- `45–54 mph` + `> 30,000 lb` → **No Travel**[cite: 5]
- `35–44 mph` + `> 40,000 lb` → **Severe**[cite: 5]

### Average Risk Score (0–4 Scale)
Each checkpoint is scored on a **0.0 – 4.0** scale mapped to severity bands (`Low`: `0.05–0.95`, `Moderate`: `1.05–1.95`, `High`: `2.05–2.95`, `Severe`: `3.05–3.45`, `No Travel`: `3.55–4.00`).
$$\text{Average Risk Score} = \frac{1}{N}\sum_{i=1}^{N} \text{CheckpointScore}_i$$

## Third-Party APIs
- **Routing:** OSRM (`router.project-osrm.org`)[cite: 4]
- **Geocoding:** Open-Meteo Geocoding API & OpenStreetMap Nominatim[cite: 4]
- **Weather Forecast:** Open-Meteo Forecast API (`api.open-meteo.com`)[cite: 4]
- **Map Tiles:** OpenStreetMap via Leaflet[cite: 4]

## Running Locally

### Backend (Django)
```bash
cd backend
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
python manage.py runserver