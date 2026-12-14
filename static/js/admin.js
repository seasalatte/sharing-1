// Helpers for the hospital edit form (templates/admin/hospital_edit.html)
(function () {
    const form = document.getElementById('hospital-form');
    if (!form) return;

    const $ = id => document.getElementById(id);
    const latEl = $('latitude');
    const lonEl = $('longitude');
    const geoMsg = $('geo-msg');
    const airportMsg = $('airport-msg');
    const mapLink = $('map-link');
    const picInput = $('picurl');
    const picPreview = $('pic-preview');

    function say(node, text, isError) {
        node.textContent = text;
        node.classList.toggle('admin-error', !!isError);
    }

    function updateMapLink() {
        const lat = parseFloat(latEl.value);
        const lon = parseFloat(lonEl.value);
        if (Number.isFinite(lat) && Number.isFinite(lon)) {
            mapLink.href = `https://www.google.com/maps?q=${lat},${lon}`;
            mapLink.hidden = false;
        } else {
            mapLink.hidden = true;
        }
    }
    latEl.addEventListener('input', updateMapLink);
    lonEl.addEventListener('input', updateMapLink);
    updateMapLink();

    // Picture preview
    picInput.addEventListener('input', () => {
        const url = picInput.value.trim();
        if (url.startsWith('https://') || url.startsWith('http://')) {
            picPreview.src = url;
            picPreview.hidden = false;
        } else {
            picPreview.hidden = true;
        }
    });

    // Address -> coordinates
    $('btn-geocode').addEventListener('click', async () => {
        const address = $('address').value.trim();
        say(geoMsg, 'Looking up the address...');
        try {
            const res = await fetch(`${form.dataset.geocodeUrl}?q=${encodeURIComponent(address)}`);
            const data = await res.json();
            if (!res.ok || data.error) {
                say(geoMsg, data.error || 'Lookup failed.', true);
                return;
            }
            latEl.value = data.lat;
            lonEl.value = data.lon;
            updateMapLink();
            say(geoMsg, `Found: ${data.label}. Please check it on the map before saving.`);
        } catch (err) {
            console.error(err);
            say(geoMsg, 'Lookup failed. Please try again.', true);
        }
    });

    // Coordinates -> nearest airports
    $('btn-airports').addEventListener('click', async () => {
        say(airportMsg, 'Finding airports...');
        try {
            const params = new URLSearchParams({ lat: latEl.value.trim(), lon: lonEl.value.trim() });
            const res = await fetch(`${form.dataset.airportsUrl}?${params}`);
            const data = await res.json();
            if (!res.ok || data.error) {
                say(airportMsg, data.error || 'Could not find airports.', true);
                return;
            }
            const fields = {
                nearest: 'nearest_airport_id',
                domestic: 'nearest_domestic_airport_id',
                international: 'nearest_international_airport_id'
            };
            const parts = [];
            Object.entries(fields).forEach(([key, inputId]) => {
                const a = data[key];
                if (a) {
                    $(inputId).value = a.id;
                    parts.push(`${key}: ${a.id} (${a.name}, ${a.km} km)`);
                }
            });
            say(airportMsg, 'Filled in → ' + parts.join(' · '));
        } catch (err) {
            console.error(err);
            say(airportMsg, 'Could not find airports.', true);
        }
    });
})();
