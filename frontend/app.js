const API_URL = "";
const stationSource = "stations";
const routeSource = "route";
const walkSource = "walk";
const map = new maplibregl.Map({
  container: "map",
  center: [26.729, 58.3776],
  zoom: 13,
  style: {
    version: 8,
    sources: {
      osm: {
        type: "raster",
        tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
        tileSize: 256,
        attribution: "&copy; OpenStreetMap contributors",
      },
    },
    layers: [{ id: "osm", type: "raster", source: "osm" }],
  },
});

const fromSelect = document.querySelector("#from");
const toSelect = document.querySelector("#to");
const status = document.querySelector("#status");
const directions = document.querySelector("#directions");
let mode = "stations";
let backend = "networkx";
let style = "quiet";
let hasRoute = false;
// Ride options (best first) and, for a Smart Bike trip, the walking legs.
let routes = [];
let trip = null;
// Address mode: suggestion label -> "lat, lon", map markers, next point a click sets.
const knownPlaces = new Map();
const markers = {};
let nextPoint = "from";

function addressInput(which) {
  return document.querySelector(`#${which}-address`);
}

function placeMarker(which, lngLat) {
  if (!markers[which]) {
    markers[which] = new maplibregl.Marker({ color: which === "from" ? "#16a34a" : "#dc2626", draggable: true })
      .setLngLat(lngLat)
      .addTo(map);
    markers[which].on("dragend", () => {
      const { lat, lng } = markers[which].getLngLat();
      addressInput(which).value = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
      planIfReady();
    });
  }
  markers[which].setLngLat(lngLat);
}

function planIfReady() {
  if (addressInput("from").value.trim() && addressInput("to").value.trim()) planRoute();
}

let suggestTimer;
function suggestPlaces(input) {
  clearTimeout(suggestTimer);
  const query = input.value.trim();
  if (query.length < 3 || knownPlaces.has(query)) return;
  suggestTimer = setTimeout(async () => {
    const response = await fetch(`${API_URL}/api/suggest?${new URLSearchParams({ q: query })}`);
    if (!response.ok) return;
    input.list.replaceChildren(
      ...(await response.json()).map(({ label, lat, lon }) => {
        knownPlaces.set(label, `${lat}, ${lon}`);
        const option = document.createElement("option");
        option.value = label;
        return option;
      }),
    );
  }, 250);
}

function minutes(value) {
  return `${Math.max(1, Math.round(value))} min`;
}

function tripSummary(ride) {
  if (trip.walk_only) {
    const walk = trip.legs.walk.properties;
    return `${trip.reason} Walk ${distanceText(walk.route_length_m)}, ${minutes(walk.time_minutes)}.`;
  }
  const to = trip.legs.walk_to.properties;
  const from = trip.legs.walk_from.properties;
  const total = to.time_minutes + trip.rental_minutes + (ride.properties.time_minutes || 0) + from.time_minutes;
  const live = trip.live_availability ? "" : " Live availability is unavailable right now.";
  return (
    `Walk ${minutes(to.time_minutes)} to ${trip.pickup}, ride ${routeSummary(ride)}, ` +
    `return at ${trip.drop_off} and walk ${minutes(from.time_minutes)}. ` +
    `About ${minutes(total)} door to door.${live}`
  );
}

function routeSummary(feature) {
  const { route_length_m, time_minutes, traffic_lights } = feature.properties;
  const time = time_minutes ? `, ${Math.round(time_minutes)} min` : "";
  const lights = traffic_lights ? `, ${traffic_lights} traffic lights` : "";
  return `${(route_length_m / 1000).toFixed(2)} km${time}${lights}`;
}

function distanceText(metres) {
  return metres >= 1000 ? `${(metres / 1000).toFixed(1)} km` : `${Math.round(metres)} m`;
}

// BRouter returns no instructions, so the list can be empty.
function showDirections(steps = []) {
  directions.hidden = !steps.length;
  directions.replaceChildren(
    ...steps.map(({ instruction, length_m }) => {
      const item = document.createElement("li");
      item.textContent = instruction;
      if (length_m) {
        const distance = document.createElement("span");
        distance.textContent = ` ${distanceText(length_m)}`;
        item.append(distance);
      }
      return item;
    }),
  );
}

function showRoute(selected) {
  // A walk-only trip is drawn by the walking layer alone.
  const rides = trip?.walk_only ? [] : routes;
  map.getSource(routeSource).setData({
    type: "FeatureCollection",
    features: rides.map((feature, index) => ({
      ...feature,
      properties: { ...feature.properties, index, selected: index === selected },
    })),
  });
  const ride = routes[selected];
  if (trip?.walk_only) {
    status.textContent = tripSummary(ride);
    showDirections(ride.properties.directions);
    return;
  }
  const { backend, fallback, requested_backend } = ride.properties;
  const via = fallback ? `${backend} (${requested_backend} unavailable)` : backend;
  const others = routes.filter((_, index) => index !== selected).map(routeSummary);
  const alternative = others.length ? ` Alternative ride (grey, click to switch): ${others.join(", ")}.` : "";
  if (trip) {
    status.textContent = `${tripSummary(ride)} Ride routed with ${via}.${alternative}`;
    showDirections([
      ...trip.legs.walk_to.properties.directions,
      ...(ride.properties.directions || []),
      ...trip.legs.walk_from.properties.directions,
    ]);
    return;
  }
  status.textContent = `${routeSummary(ride)}, routed with ${via}.${alternative}`;
  showDirections(ride.properties.directions);
}

function setBackend(nextBackend) {
  backend = nextBackend;
  for (const button of document.querySelectorAll(".backend")) {
    button.classList.toggle("active", button.dataset.backend === backend);
  }
  // Valhalla and BRouter use their own profiles.
  document.querySelector("#style-inputs").hidden = backend !== "networkx";
  if (hasRoute) planRoute();
}

function setStyle(nextStyle) {
  style = nextStyle;
  for (const button of document.querySelectorAll(".style")) {
    button.classList.toggle("active", button.dataset.style === style);
  }
  if (hasRoute) planRoute();
}

function smartBikeTrip() {
  return mode === "addresses" && document.querySelector("#smart-bike").checked;
}

function setMode(nextMode) {
  mode = nextMode;
  document.querySelector("#station-inputs").hidden = mode !== "stations";
  document.querySelector("#address-inputs").hidden = mode !== "addresses";
  document.querySelector("#stations-mode").classList.toggle("active", mode === "stations");
  document.querySelector("#addresses-mode").classList.toggle("active", mode === "addresses");
  for (const marker of Object.values(markers)) marker.getElement().hidden = mode !== "addresses";
}

function stationFeatureCollection(stations) {
  return {
    type: "FeatureCollection",
    features: stations.map((station) => ({
      type: "Feature",
      properties: station,
      geometry: {
        type: "Point",
        coordinates: [station.longitude, station.latitude],
      },
    })),
  };
}

function addStationOptions(stations) {
  for (const select of [fromSelect, toSelect]) {
    for (const station of stations) {
      const option = document.createElement("option");
      option.value = station.id;
      option.textContent = `${station.name} (${station.capacity} bikes)`;
      select.append(option);
    }
  }
  if (stations.length > 1) toSelect.selectedIndex = 1;
  map.addSource(stationSource, {
    type: "geojson",
    data: stationFeatureCollection(stations),
  });
  map.addLayer({
    id: "station-points",
    type: "circle",
    source: stationSource,
    paint: {
      "circle-color": "#1683d8",
      "circle-radius": 6,
      "circle-stroke-color": "#ffffff",
      "circle-stroke-width": 2,
    },
  });
}

async function loadStations() {
  status.textContent = "Loading stations...";
  const response = await fetch(`${API_URL}/api/stations`);
  if (!response.ok) throw new Error("Could not load stations.");
  addStationOptions(await response.json());
  status.textContent = "Choose two stations.";
}

async function planRoute() {
  if (mode === "stations" && fromSelect.value === toSelect.value) {
    status.textContent = "Choose two different stations.";
    return;
  }
  status.textContent = "Calculating route...";
  showDirections();
  const query = new URLSearchParams({ mode, backend, style });
  if (mode === "stations") {
    query.set("from", fromSelect.value);
    query.set("to", toSelect.value);
  } else {
    for (const which of ["from", "to"]) {
      const value = addressInput(which).value.trim();
      query.set(`${which}_address`, knownPlaces.get(value) ?? value);
    }
  }
  const endpoint = smartBikeTrip() ? "trip" : "route";
  try {
    const response = await fetch(`${API_URL}/api/${endpoint}?${query}`);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Route calculation failed (${response.status}).`);
    const features = body.features;
    if (body.trip) {
      const legs = Object.fromEntries(
        features
          .filter((feature) => feature.properties.leg !== "ride")
          .map((feature) => [feature.properties.leg, feature]),
      );
      trip = { ...body.trip, legs };
      routes = trip.walk_only ? [legs.walk] : features.filter((feature) => feature.properties.leg === "ride");
    } else {
      trip = null;
      routes = features;
    }
    const walks = !trip ? [] : trip.walk_only ? [trip.legs.walk] : [trip.legs.walk_to, trip.legs.walk_from];
    map.getSource(walkSource).setData({ type: "FeatureCollection", features: walks });
    const bounds = new maplibregl.LngLatBounds();
    for (const feature of features) {
      for (const coordinate of feature.geometry.coordinates) bounds.extend(coordinate);
    }
    map.fitBounds(bounds, { padding: 60 });
    hasRoute = true;
    if (mode === "addresses") {
      const first = features[0].geometry.coordinates;
      const last = features[features.length - 1].geometry.coordinates;
      placeMarker("from", first[0]);
      placeMarker("to", last[last.length - 1]);
    }
    showRoute(0);
  } catch (error) {
    status.textContent = error.message;
  }
}

map.on("load", () => {
  map.addSource(routeSource, {
    type: "geojson",
    data: { type: "FeatureCollection", features: [] },
  });
  map.addSource(walkSource, {
    type: "geojson",
    data: { type: "FeatureCollection", features: [] },
  });
  map.addLayer({
    id: "walk-line",
    type: "line",
    source: walkSource,
    layout: { "line-cap": "round" },
    paint: { "line-color": "#0f766e", "line-width": 4, "line-dasharray": [0.5, 2] },
  });
  map.addLayer({
    id: "route-alternative",
    type: "line",
    source: routeSource,
    filter: ["!", ["get", "selected"]],
    paint: { "line-color": "#64748b", "line-width": 5, "line-opacity": 0.7 },
  });
  map.addLayer({
    id: "route-line",
    type: "line",
    source: routeSource,
    filter: ["get", "selected"],
    paint: { "line-color": "#1d70f7", "line-width": 5, "line-opacity": 0.9 },
  });
  map.on("click", "route-alternative", (event) => showRoute(event.features[0].properties.index));
  map.on("mouseenter", "route-alternative", () => (map.getCanvas().style.cursor = "pointer"));
  map.on("mouseleave", "route-alternative", () => (map.getCanvas().style.cursor = ""));
  // Clicking the map sets start and destination in turn (not when switching routes).
  map.on("click", (event) => {
    if (map.queryRenderedFeatures(event.point, { layers: ["route-alternative"] }).length) return;
    setMode("addresses");
    const { lat, lng } = event.lngLat;
    addressInput(nextPoint).value = `${lat.toFixed(5)}, ${lng.toFixed(5)}`;
    placeMarker(nextPoint, event.lngLat);
    nextPoint = nextPoint === "from" ? "to" : "from";
    planIfReady();
  });
  loadStations().catch((error) => {
    status.textContent = error.message;
  });
});

document.querySelector("#route").addEventListener("click", planRoute);
document.querySelector("#stations-mode").addEventListener("click", () => setMode("stations"));
document.querySelector("#addresses-mode").addEventListener("click", () => setMode("addresses"));
for (const button of document.querySelectorAll(".backend")) {
  button.addEventListener("click", () => setBackend(button.dataset.backend));
}
for (const button of document.querySelectorAll(".style")) {
  button.addEventListener("click", () => setStyle(button.dataset.style));
}
document.querySelector("#smart-bike").addEventListener("change", () => {
  if (hasRoute && mode === "addresses") planRoute();
});
for (const which of ["from", "to"]) {
  addressInput(which).addEventListener("input", (event) => suggestPlaces(event.target));
}
