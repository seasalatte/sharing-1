// Hospital data comes from data-* attributes on <div id="map"> in hospital_detail.html
const mapEl = document.getElementById('map');
const hospitalName = mapEl.dataset.name;
const hospitalAddress = mapEl.dataset.address;
const hospitalLat = mapEl.dataset.lat ? parseFloat(mapEl.dataset.lat) : null;
const hospitalLon = mapEl.dataset.lon ? parseFloat(mapEl.dataset.lon) : null;
// The user's location saved at sign-up (no browser permission prompt needed)
const savedUserPt = (mapEl.dataset.userLat && mapEl.dataset.userLon)
    ? [parseFloat(mapEl.dataset.userLon), parseFloat(mapEl.dataset.userLat)] : null;

let map = null;
let mapReady = false;
const pendingDraws = [];

let hospitalCoords = null;
let userPt = null;                          // set after the user shares their location
let airports = { origin: null, dest: null }; // chosen in the flight panel (flights.js)
let routeActive = false;                     // the route is drawn only after the user interacts

let userMarker = null;
let originAptMarker = null;
let destAptMarker = null;

const userPopup = new maplibregl.Popup({ closeButton: false });
const originAptPopup = new maplibregl.Popup({ closeButton: false, offset: 20 });
const destAptPopup = new maplibregl.Popup({ closeButton: false, offset: 20 });
const hospitalMarker = new maplibregl.Marker({ color: '#1750b5' });
const hospitalPopup = new maplibregl.Popup({ offset: 25 });

// Prevents text from being read as HTML
function escapeHtml(s) {
    return String(s).replace(/[&<>"']/g, c =>
        ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

// Great-circle arc between two [lng, lat] points (shortest path on the globe)
function generateArc(start, end, numPoints = 64) {
    const rad = d => d * Math.PI / 180;
    const deg = r => r * 180 / Math.PI;
    const lon1 = rad(start[0]), lat1 = rad(start[1]);
    const lon2 = rad(end[0]), lat2 = rad(end[1]);

    const d = 2 * Math.asin(Math.sqrt(
        Math.sin((lat2 - lat1) / 2) ** 2 +
        Math.cos(lat1) * Math.cos(lat2) * Math.sin((lon2 - lon1) / 2) ** 2
    ));

    const coords = [];
    if (d === 0) {
        coords.push(start, end);
    } else {
        let prevLon = null;
        for (let i = 0; i <= numPoints; i++) {
            const f = i / numPoints;
            const A = Math.sin((1 - f) * d) / Math.sin(d);
            const B = Math.sin(f * d) / Math.sin(d);
            const x = A * Math.cos(lat1) * Math.cos(lon1) + B * Math.cos(lat2) * Math.cos(lon2);
            const y = A * Math.cos(lat1) * Math.sin(lon1) + B * Math.cos(lat2) * Math.sin(lon2);
            const z = A * Math.sin(lat1) + B * Math.sin(lat2);
            let lon = deg(Math.atan2(y, x));
            const lat = deg(Math.atan2(z, Math.sqrt(x * x + y * y)));
            if (prevLon !== null) { // avoid jumps across the date line
                while (lon - prevLon > 180) lon -= 360;
                while (lon - prevLon < -180) lon += 360;
            }
            prevLon = lon;
            coords.push([lon, lat]);
        }
    }
    return { type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: coords } };
}

async function geocode(query) {
    const url = `https://nominatim.openstreetmap.org/search?q=${encodeURIComponent(query)}&format=json&limit=1`;
    const res = await fetch(url);
    const data = await res.json();
    return data.length ? [parseFloat(data[0].lon), parseFloat(data[0].lat)] : null;
}

function upsertMarker(marker, color, lngLat) {
    if (!marker) return new maplibregl.Marker({ color }).setLngLat(lngLat).addTo(map);
    return marker.setLngLat(lngLat);
}

function whenMapReady(fn) {
    if (mapReady) fn();
    else pendingDraws.push(fn);
}

const hasCoords = a => a && typeof a.lon === 'number' && typeof a.lat === 'number';

// Pull the airports currently chosen in the flight panel (keeps the last known ones if a field is mid-edit)
function syncAirports() {
    if (!window.getSelectedAirports) return;
    const sel = window.getSelectedAirports();
    airports = { origin: sel.origin || airports.origin, dest: sel.dest || airports.dest };
}

// Draws the user, both airports and the 3 route legs for the CURRENT selection
function drawRoute() {
    if (!map || !mapReady || !routeActive) return;

    const points = [];
    const features = [];
    const originPt = hasCoords(airports.origin) ? [airports.origin.lon, airports.origin.lat] : null;
    const destPt = hasCoords(airports.dest) ? [airports.dest.lon, airports.dest.lat] : null;

    if (hospitalCoords) points.push(hospitalCoords);

    if (userPt) {
        userMarker = upsertMarker(userMarker, '#2d7c49', userPt);
        userPopup.setLngLat(userPt)
            .setHTML(`<strong>${savedUserPt ? 'Your saved location' : 'Your location'}</strong>`).addTo(map);
        points.push(userPt);
    }

    if (originPt) {
        originAptMarker = upsertMarker(originAptMarker, '#f0ad4e', originPt);
        originAptPopup.setLngLat(originPt)
            .setHTML(`✈️ <strong>${escapeHtml(airports.origin.name)} (${escapeHtml(airports.origin.id)})</strong>`)
            .addTo(map);
        points.push(originPt);
    }

    if (destPt) {
        destAptMarker = upsertMarker(destAptMarker, '#f0ad4e', destPt);
        destAptPopup.setLngLat(destPt)
            .setHTML(`🛬 <strong>${escapeHtml(airports.dest.name)} (${escapeHtml(airports.dest.id)})</strong>`)
            .addTo(map);
        points.push(destPt);
    }

    // Leg 1: you -> departure airport, leg 2: flight, leg 3: arrival airport -> hospital
    if (userPt && originPt) {
        features.push({ type: 'Feature', properties: { leg: 1 }, geometry: { type: 'LineString', coordinates: [userPt, originPt] } });
    }
    if (originPt && destPt) {
        features.push({ ...generateArc(originPt, destPt), properties: { leg: 2 } });
    }
    if (destPt && hospitalCoords) {
        features.push({ type: 'Feature', properties: { leg: 3 }, geometry: { type: 'LineString', coordinates: [destPt, hospitalCoords] } });
    }

    const geojson = { type: 'FeatureCollection', features };
    if (map.getSource('three-leg-route')) {
        map.getSource('three-leg-route').setData(geojson);
    } else {
        map.addSource('three-leg-route', { type: 'geojson', data: geojson });
        map.addLayer({
            id: 'route-legs',
            type: 'line',
            source: 'three-leg-route',
            layout: { 'line-join': 'round', 'line-cap': 'round' },
            paint: { 'line-color': '#1750b5', 'line-width': 4, 'line-dasharray': [2, 2] }
        });
    }

    if (points.length > 1) {
        const bounds = new maplibregl.LngLatBounds();
        points.forEach(pt => bounds.extend(pt));
        map.fitBounds(bounds, { padding: 60, maxZoom: 11 });
    }
}

// flights.js tells us when the user picks another airport or shares their location
window.addEventListener('airports-changed', e => {
    airports = e.detail;
    routeActive = true;
    whenMapReady(drawRoute);
});

window.addEventListener('user-located', e => {
    userPt = [e.detail.lon, e.detail.lat];
    routeActive = true;
    whenMapReady(drawRoute);
});

async function locateHospital() {
    try {
        // Prefer coordinates saved in the database; geocode only if missing
        if (hospitalLat !== null && hospitalLon !== null) {
            hospitalCoords = [hospitalLon, hospitalLat];
        } else {
            hospitalCoords = (await geocode(hospitalAddress)) || (await geocode(hospitalName + ', Malaysia'));
        }

        if (hospitalCoords) {
            map.setCenter(hospitalCoords);
            hospitalMarker.setLngLat(hospitalCoords).addTo(map);
            hospitalPopup
                .setLngLat(hospitalCoords)
                .setHTML(`<strong>${escapeHtml(hospitalName)}</strong><br>${escapeHtml(hospitalAddress)}`)
                .addTo(map);
        }
    } catch (err) {
        console.error('Error locating hospital:', err);
    }
}

async function initHospitalMap() {
    map = new maplibregl.Map({
        container: 'map',
        style: 'https://tiles.openfreemap.org/styles/bright',
        center: [101.6869, 3.1390],
        zoom: 13
    });

    map.on('load', () => {
        map.resize();
        mapReady = true;
        pendingDraws.splice(0).forEach(fn => fn());
    });

    await locateHospital();
    whenMapReady(drawRoute); // in case the airports were chosen while the hospital was loading

    const btn = document.getElementById('btn-get-route');
    const statusEl = document.getElementById('route-status');
    const setStatus = msg => { if (statusEl) statusEl.innerText = msg; };
    if (!btn) return;

    const routeMessage = () => (hasCoords(airports.origin) && hasCoords(airports.dest)
        ? 'Route mapped! The lines are approximate. Change the airports below to update the map.'
        : 'Choose your departure and arrival airports below to see the full route.');

    // "Show my route": uses the saved location straight away, otherwise asks the browser
    btn.addEventListener('click', () => {
        if (!hospitalCoords) {
            alert("This hospital's location could not be determined yet.");
            return;
        }

        if (savedUserPt) {
            userPt = savedUserPt;
            routeActive = true;
            syncAirports();
            whenMapReady(drawRoute);
            setStatus(routeMessage());
            return;
        }

        if (!navigator.geolocation) {
            alert('Geolocation is not supported by your browser.');
            return;
        }

        setStatus('Locating your position...');
        btn.disabled = true;

        navigator.geolocation.getCurrentPosition(
            position => {
                userPt = [position.coords.longitude, position.coords.latitude];
                routeActive = true;
                syncAirports();
                whenMapReady(drawRoute);
                setStatus(routeMessage());
                btn.disabled = false;
            },
            error => {
                console.warn('Geolocation error:', error);
                alert('Unable to retrieve your location.');
                setStatus('Geolocation failed.');
                btn.disabled = false;
            },
            { enableHighAccuracy: true }
        );
    });
}

document.addEventListener('DOMContentLoaded', initHospitalMap);
