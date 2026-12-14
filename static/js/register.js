// Sign-up form: the pin button fills the address from the browser's location.
(function () {
    const form = document.getElementById('register-form');
    if (!form) return;

    const address = form.querySelector('#address');
    const lat = form.querySelector('#latitude');
    const lon = form.querySelector('#longitude');
    const country = form.querySelector('#country');
    const pin = document.getElementById('btn-pin');
    const msg = document.getElementById('pin-msg');

    function say(text, isError) {
        msg.textContent = text;
        msg.style.color = isError ? 'var(--danger)' : 'var(--muted)';
    }

    // If the address is typed by hand, the saved pin location no longer applies
    address.addEventListener('input', () => { lat.value = ''; lon.value = ''; });

    pin.addEventListener('click', () => {
        if (!navigator.geolocation) {
            say('Your browser does not support location.', true);
            return;
        }
        say('Getting your location...');
        navigator.geolocation.getCurrentPosition(
            async pos => {
                try {
                    const params = new URLSearchParams({ lat: pos.coords.latitude, lon: pos.coords.longitude });
                    const res = await fetch('/api/reverse-geocode?' + params);
                    const data = await res.json();
                    if (!res.ok || data.error) {
                        say(data.error || 'Could not find an address.', true);
                        return;
                    }
                    address.value = data.address;
                    lat.value = data.lat;
                    lon.value = data.lon;
                    if (data.country_code && country.querySelector(`option[value="${data.country_code}"]`)) {
                        country.value = data.country_code;
                    }
                    say('Address filled in from your location. You can edit it.');
                } catch (err) {
                    console.error(err);
                    say('Could not look up your address.', true);
                }
            },
            () => say('Location permission was denied. You can type your address instead.', true)
        );
    });
})();
