// Flight panel for hospital_detail.html. Talks to /api/airports, /api/nearest-airports,
// /api/flights/search and /api/flights/booking (see app.py and flights.py).
(function () {
    const PAGE_SIZE = 5;

    const panel = document.getElementById('flight-panel');
    if (!panel) return;

    // ----- elements & state -------------------------------------------------
    const $ = id => document.getElementById(id);
    const form = $('flight-form');
    const departEl = $('fl-depart');
    const returnEl = $('fl-return');
    const sortEl = $('fl-sort');
    const directEl = $('fl-direct');
    const adultsEl = $('fl-adults');
    const searchBtn = $('fl-search');
    const statusEl = $('fl-status');
    const resultsEl = $('fl-results');
    const pagerEl = $('fl-pager');

    const csrfMeta = document.querySelector('meta[name="csrf-token"]');
    const jsonHeaders = { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfMeta ? csrfMeta.content : '' };

    const destOptions = JSON.parse(panel.dataset.destOptions || '[]');
    const originDefault = JSON.parse(panel.dataset.originDefault || 'null');
    const originOptions = JSON.parse(panel.dataset.originOptions || '[]');
    const recentFlights = JSON.parse(panel.dataset.recentFlights || '[]');
    const mapElement = document.getElementById('map');
    const currentHospital = mapElement ? (mapElement.dataset.name || '') : '';

    const state = {
        origin: null,        // chosen departure airport {id, name, city, lat, lon}
        dest: null,          // chosen arrival airport
        flights: [],
        meta: {},            // currency, round_trip, mock, google_flights_url
        search: null,        // parameters of the last search
        page: 1,
        bookingCache: {}
    };

    // Tell the map (hospital_map.js) which airports are selected
    function notifyAirports() {
        window.dispatchEvent(new CustomEvent('airports-changed', {
            detail: { origin: state.origin, dest: state.dest }
        }));
    }

    // The map's "Get Route" button reads the current selection (defaults are set silently)
    window.getSelectedAirports = () => ({ origin: state.origin, dest: state.dest });

    // ----- small helpers ----------------------------------------------------
    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined) node.textContent = text;
        return node;
    }

    function setStatus(message, isError) {
        statusEl.textContent = message || '';
        statusEl.classList.toggle('error', !!isError);
    }

    function airportLabel(a) {
        return `${a.id} — ${a.name}${a.city ? ' (' + a.city + ')' : ''}`;
    }

    function safeUrl(url) {
        return typeof url === 'string' && url.startsWith('https://');
    }

    function openLink(url) {
        if (safeUrl(url)) window.open(url, '_blank', 'noopener');
    }

    // Google's booking redirect is a POST form, so we submit one in a new tab
    function openPost(url, postData) {
        if (!safeUrl(url)) return;
        const f = document.createElement('form');
        f.method = 'POST';
        f.action = url;
        f.target = '_blank';
        new URLSearchParams(postData).forEach((value, key) => {
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = key;
            input.value = value;
            f.appendChild(input);
        });
        document.body.appendChild(f);
        f.submit();
        f.remove();
    }

    function formatPrice(amount) {
        try {
            return new Intl.NumberFormat('en', {
                style: 'currency',
                currency: state.meta.currency || 'TWD',
                maximumFractionDigits: 0
            }).format(amount);
        } catch (e) {
            return `${state.meta.currency || ''} ${amount}`;
        }
    }

    function formatDuration(minutes) {
        const h = Math.floor(minutes / 60);
        const m = minutes % 60;
        return h ? `${h}h ${m}m` : `${m}m`;
    }

    const clock = s => (s || '').slice(11, 16);
    const utc = s => Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10));
    const dayDiff = (a, b) => Math.round((utc(b) - utc(a)) / 86400000);
    function formatDay(s) {
        return new Date(utc(s)).toLocaleDateString('en', {
            weekday: 'short', day: 'numeric', month: 'short', timeZone: 'UTC'
        });
    }

    // ----- airport pickers --------------------------------------------------
    const pickers = {
        origin: { input: $('fl-origin'), list: $('fl-origin-list'), chips: $('fl-origin-chips'), countries: '' },
        dest: { input: $('fl-dest'), list: $('fl-dest-list'), chips: $('fl-dest-chips'), countries: 'MY,SG,BN' }
    };

    // silent = true for the initial defaults (the map keeps its close-up of the hospital)
    function setAirport(side, airport, silent) {
        state[side] = airport;
        pickers[side].input.value = airportLabel(airport);
        pickers[side].list.style.display = 'none';
        if (!silent) notifyAirports();
    }

    function renderChips(side, airportList) {
        const box = pickers[side].chips;
        box.innerHTML = '';
        airportList.forEach(a => {
            const chip = el('button', 'chip', `${a.id} · ${a.city || a.name}`);
            chip.type = 'button';
            chip.title = a.name;
            chip.addEventListener('click', () => setAirport(side, a));
            box.appendChild(chip);
        });
    }

    function attachPicker(side) {
        const { input, list, countries } = pickers[side];
        let timer = null;

        input.addEventListener('input', () => {
            state[side] = null; // the user must pick from the list again
            clearTimeout(timer);
            const q = input.value.trim();
            if (q.length < 2) {
                list.style.display = 'none';
                return;
            }
            timer = setTimeout(async () => {
                try {
                    const params = new URLSearchParams({ q });
                    if (countries) params.set('countries', countries);
                    const res = await fetch('/api/airports?' + params);
                    const items = await res.json();

                    list.innerHTML = '';
                    if (!items.length) {
                        list.appendChild(el('div', 'airport-item', 'No airports found'));
                    }
                    items.forEach(a => {
                        const row = el('div', 'airport-item');
                        row.appendChild(el('strong', '', `${a.id} `));
                        row.appendChild(document.createTextNode(a.name));
                        if (a.city) row.appendChild(el('small', '', ` · ${a.city}`));
                        row.addEventListener('click', () => setAirport(side, a));
                        list.appendChild(row);
                    });
                    list.style.display = 'block';
                } catch (err) {
                    console.error('Airport search error:', err);
                }
            }, 250);
        });

        document.addEventListener('click', e => {
            if (!input.contains(e.target) && !list.contains(e.target)) list.style.display = 'none';
        });
    }

    attachPicker('origin');
    attachPicker('dest');

    // "Use my location" -> nearest international airports (also puts you on the map)
    $('fl-locate').addEventListener('click', () => {
        if (!navigator.geolocation) {
            setStatus('Geolocation is not supported by your browser.', true);
            return;
        }
        setStatus('Finding airports near you...');
        navigator.geolocation.getCurrentPosition(
            async pos => {
                try {
                    const lat = pos.coords.latitude;
                    const lon = pos.coords.longitude;
                    const res = await fetch('/api/nearest-airports?' + new URLSearchParams({ lat, lon }));
                    const items = await res.json();
                    if (items.length) {
                        renderChips('origin', items);
                        window.dispatchEvent(new CustomEvent('user-located', { detail: { lat, lon } }));
                        setAirport('origin', items[0]);
                        setStatus('');
                    } else {
                        setStatus('No airports found near you. Please type one.', true);
                    }
                } catch (err) {
                    console.error(err);
                    setStatus('Could not look up nearby airports.', true);
                }
            },
            () => setStatus('Unable to get your location. Please type a city or airport.', true)
        );
    });

    // ----- defaults ---------------------------------------------------------
    if (originDefault) {
        setAirport('origin', originDefault, true);
        renderChips('origin', originOptions.length ? originOptions : [originDefault]);
    }
    if (destOptions.length) {
        setAirport('dest', destOptions[0], true);
        renderChips('dest', destOptions);
    }

    // ----- dates ------------------------------------------------------------
    const today = panel.dataset.today;
    departEl.min = today;
    returnEl.min = today;
    departEl.value = panel.dataset.prefillDepart || '';
    returnEl.value = panel.dataset.prefillReturn || '';
    if (departEl.value) returnEl.min = departEl.value;

    departEl.addEventListener('change', () => {
        returnEl.min = departEl.value || today;
        if (returnEl.value && returnEl.value < departEl.value) returnEl.value = '';
    });

    // ----- recent flight searches (from the user's history) ------------------
    const recentBox = $('fl-recent');
    if (recentBox && recentFlights.length) {
        recentBox.hidden = false;
        recentBox.appendChild(el('span', 'muted', 'Recent searches:'));
        recentFlights.forEach(r => {
            const stillValid = r.depart && r.depart >= today;
            const chip = el('button', 'chip', `${r.origin.id} → ${r.dest.id}` + (stillValid ? ` · ${r.depart.slice(5)}` : ''));
            chip.type = 'button';
            chip.title = 'Fill in this search again';
            chip.addEventListener('click', () => {
                setAirport('origin', r.origin);
                setAirport('dest', r.dest);
                if (stillValid) {
                    departEl.value = r.depart;
                    returnEl.min = r.depart;
                    returnEl.value = (r.ret && r.ret >= r.depart) ? r.ret : '';
                }
                adultsEl.value = String(r.adults || 1);
                setStatus('Filled in from your history. Press "Search flights" to see prices.');
            });
            recentBox.appendChild(chip);
        });
    }

    // ----- searching --------------------------------------------------------
    async function runSearch() {
        if (!state.origin || !state.dest) {
            setStatus('Please choose both airports from the suggestions.', true);
            return;
        }
        if (state.origin.id === state.dest.id) {
            setStatus('The departure and arrival airports must be different.', true);
            return;
        }
        if (!departEl.value) {
            setStatus('Please choose a departure date.', true);
            return;
        }
        if (returnEl.value && returnEl.value < departEl.value) {
            setStatus("The return date can't be before the departure date.", true);
            return;
        }

        const adults = parseInt(adultsEl.value, 10) || 1;
        searchBtn.disabled = true;
        setStatus('Searching flights...');
        resultsEl.innerHTML = '';
        pagerEl.innerHTML = '';

        try {
            const res = await fetch('/api/flights/search', {
                method: 'POST',
                headers: jsonHeaders,
                body: JSON.stringify({
                    origin: state.origin.id,
                    destination: state.dest.id,
                    depart_date: departEl.value,
                    return_date: returnEl.value || null,
                    adults,
                    hospital: currentHospital
                })
            });
            const data = await res.json();
            if (!res.ok || data.error) {
                setStatus(data.error || 'Flight search failed.', true);
                return;
            }

            state.flights = data.flights;
            state.meta = data;
            state.page = 1;
            state.search = {
                origin: state.origin.id,
                dest: state.dest.id,
                depart: departEl.value,
                ret: returnEl.value,
                adults
            };
            setStatus('');
            render();
        } catch (err) {
            console.error('Flight search error:', err);
            setStatus('Flight search failed. Please try again.', true);
        } finally {
            searchBtn.disabled = false;
        }
    }

    form.addEventListener('submit', e => {
        e.preventDefault();
        runSearch();
    });

    // ----- sorting, filtering, paging --------------------------------------
    const sorters = {
        cheapest: (a, b) => a.price - b.price || a.total_duration - b.total_duration,
        fastest: (a, b) => a.total_duration - b.total_duration || a.price - b.price,
        fewest: (a, b) => a.stops - b.stops || a.price - b.price,
        earliest: (a, b) => a.departure.time.localeCompare(b.departure.time)
    };

    sortEl.addEventListener('change', () => { if (state.search) { state.page = 1; render(); } });
    directEl.addEventListener('change', () => { if (state.search) { state.page = 1; render(); } });
    // Passengers change the price, so they trigger a new search
    adultsEl.addEventListener('change', () => state.search && runSearch());

    function render() {
        resultsEl.innerHTML = '';
        pagerEl.innerHTML = '';
        const s = state.search;

        const all = state.flights
            .filter(f => !directEl.checked || f.stops === 0)
            .sort(sorters[sortEl.value] || sorters.cheapest);

        const trip = state.meta.round_trip ? `${s.depart} → ${s.ret} (round trip)` : `${s.depart} (one way)`;
        const pages = Math.max(1, Math.ceil(all.length / PAGE_SIZE));
        state.page = Math.min(state.page, pages);
        const from = (state.page - 1) * PAGE_SIZE;
        const slice = all.slice(from, from + PAGE_SIZE);

        const shown = all.length ? ` · showing ${from + 1}–${from + slice.length}` : '';
        resultsEl.appendChild(el('p', 'flight-summary',
            `${all.length} flight${all.length === 1 ? '' : 's'} · ${s.origin} → ${s.dest} · ${trip} · ` +
            `${s.adults} passenger${s.adults > 1 ? 's' : ''}${shown}`));

        if (state.meta.mock) {
            resultsEl.appendChild(el('p', 'flight-mock', 'Demo mode: these are sample flights, not real prices.'));
        }

        if (!all.length) {
            const msg = directEl.checked && state.flights.length
                ? 'No direct flights found. Untick "Direct flights only" to see flights with stops.'
                : 'No flights found for these airports and dates. Try other dates or another airport.';
            resultsEl.appendChild(el('p', 'flight-empty', msg));
            return;
        }

        // Tags compare against ALL results, not only the current page
        const minPrice = Math.min(...all.map(f => f.price));
        const minDuration = Math.min(...all.map(f => f.total_duration));
        slice.forEach(f => resultsEl.appendChild(buildCard(f, minPrice, minDuration)));

        renderPager(pages);
    }

    function goToPage(n) {
        state.page = n;
        render();
        if (resultsEl.scrollIntoView) resultsEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }

    function renderPager(pages) {
        if (pages <= 1) return;

        if (state.page > 1) {
            const prev = el('button', 'btn-secondary-pill pager-btn', '← Prev');
            prev.type = 'button';
            prev.addEventListener('click', () => goToPage(state.page - 1));
            pagerEl.appendChild(prev);
        }

        if (pages <= 7) {
            for (let n = 1; n <= pages; n++) {
                if (n === state.page) {
                    pagerEl.appendChild(el('span', 'pager-current', String(n)));
                } else {
                    const b = el('button', 'btn-secondary-pill pager-btn', String(n));
                    b.type = 'button';
                    b.addEventListener('click', () => goToPage(n));
                    pagerEl.appendChild(b);
                }
            }
        } else {
            pagerEl.appendChild(el('span', 'pager-current', `Page ${state.page} of ${pages}`));
        }

        if (state.page < pages) {
            const next = el('button', 'btn-secondary-pill pager-btn', 'Next →');
            next.type = 'button';
            next.addEventListener('click', () => goToPage(state.page + 1));
            pagerEl.appendChild(next);
        }
    }

    // ----- one flight card --------------------------------------------------
    function buildCard(f, minPrice, minDuration) {
        const card = el('div', 'flight-card');

        // Airline
        const airline = el('div', 'flight-airline');
        if (safeUrl(f.airline_logo)) {
            const img = el('img');
            img.src = f.airline_logo;
            img.alt = '';
            img.referrerPolicy = 'no-referrer';
            airline.appendChild(img);
        }
        const names = el('div');
        names.appendChild(el('strong', '', f.airlines.join(', ') || 'Airline'));
        const numbers = f.segments.map(seg => seg.flight_number).filter(Boolean).join(' · ');
        if (numbers) names.appendChild(el('div', 'flight-sub', numbers));
        airline.appendChild(names);
        card.appendChild(airline);

        // Times, duration, stops
        const info = el('div');
        const plusDays = dayDiff(f.departure.time, f.arrival.time);
        const times = `${clock(f.departure.time)} ${f.departure.airport} → ` +
            `${clock(f.arrival.time)}${plusDays > 0 ? ' +' + plusDays : ''} ${f.arrival.airport}`;
        info.appendChild(el('div', 'flight-times', times));

        let stopsText = f.stops === 0 ? 'Nonstop' : `${f.stops} stop${f.stops > 1 ? 's' : ''}`;
        if (f.layovers.length) {
            stopsText += ' (' + f.layovers.map(l => `${l.id} ${formatDuration(l.duration)}`).join(', ') + ')';
        }
        info.appendChild(el('div', 'flight-sub', `${formatDuration(f.total_duration)} · ${stopsText}`));

        const tags = el('div');
        if (f.price === minPrice) tags.appendChild(el('span', 'flight-tag', 'Cheapest'));
        if (f.total_duration === minDuration) tags.appendChild(el('span', 'flight-tag', 'Fastest'));
        if (f.is_best) tags.appendChild(el('span', 'flight-tag', 'Top pick'));
        if (tags.children.length) info.appendChild(tags);

        const detailsBtn = el('button', 'link-btn', 'Flight details ▾');
        detailsBtn.type = 'button';
        detailsBtn.setAttribute('aria-expanded', 'false');
        info.appendChild(detailsBtn);
        card.appendChild(info);

        // Price + book
        const side = el('div', 'flight-side');
        side.appendChild(el('div', 'flight-price', formatPrice(f.price)));
        if (state.meta.round_trip) side.appendChild(el('div', 'flight-sub', 'round trip'));

        const book = el('button', 'btn-pill flight-book', f.booking_token ? 'Book' : 'Choose on Google Flights ↗');
        book.type = 'button';
        side.appendChild(book);
        card.appendChild(side);

        // Expandable areas (full width under the card)
        const extra = el('div', 'flight-extra');
        const detailsBox = el('div');
        const sellersBox = el('div', 'seller-list');
        sellersBox.hidden = true;
        extra.append(detailsBox, sellersBox);
        card.appendChild(extra);

        detailsBtn.addEventListener('click', () => {
            const open = detailsBox.childElementCount > 0;
            detailsBox.innerHTML = '';
            if (!open) detailsBox.appendChild(buildDetails(f));
            detailsBtn.textContent = open ? 'Flight details ▾' : 'Hide details ▴';
            detailsBtn.setAttribute('aria-expanded', String(!open));
        });

        book.addEventListener('click', () => {
            if (f.booking_token) toggleSellers(f, sellersBox, book);
            else openLink(state.meta.google_flights_url); // round trip: pick the return flight there
        });

        return card;
    }

    // ----- flight details dropdown -----------------------------------------
    function buildDetails(f) {
        const box = el('div', 'flight-details');

        f.segments.forEach((seg, i) => {
            const block = el('div', 'seg');

            const title = `${seg.airline} ${seg.flight_number}`.trim();
            block.appendChild(el('div', 'seg-title', title + (seg.airplane ? ` · ${seg.airplane}` : '')));

            const place = (name, id) => (name && name !== id ? `${name} (${id})` : id);
            block.appendChild(el('div', 'seg-line',
                `${formatDay(seg.departs)} · ${clock(seg.departs)}  ${place(seg.from_name, seg.from)}`));
            block.appendChild(el('div', 'seg-line seg-duration', `↓ ${formatDuration(seg.duration)} in the air`));
            block.appendChild(el('div', 'seg-line',
                `${formatDay(seg.arrives)} · ${clock(seg.arrives)}  ${place(seg.to_name, seg.to)}`));

            const extras = [seg.travel_class, seg.legroom ? `Legroom ${seg.legroom}` : '', ...(seg.extensions || [])]
                .filter(Boolean);
            if (extras.length) block.appendChild(el('div', 'flight-sub', extras.join(' · ')));
            if (seg.often_delayed) block.appendChild(el('div', 'seg-warning', '⚠ Often delayed by more than 30 minutes'));
            box.appendChild(block);

            const layover = f.layovers[i];
            if (layover && i < f.segments.length - 1) {
                const name = layover.name ? `${layover.name} (${layover.id})` : layover.id;
                box.appendChild(el('div', 'layover',
                    `Layover in ${name} · ${formatDuration(layover.duration)}${layover.overnight ? ' · overnight' : ''}`));
            }
        });

        const foot = [`Total travel time ${formatDuration(f.total_duration)}`];
        if (f.carbon_kg) foot.push(`Estimated CO₂ ${f.carbon_kg} kg`);
        box.appendChild(el('div', 'flight-sub', foot.join(' · ') + '. Times are local to each airport.'));
        return box;
    }

    // ----- booking options (one-way flights) -------------------------------
    async function toggleSellers(flight, box, button) {
        if (!box.hidden) {
            box.hidden = true;
            box.innerHTML = '';
            return;
        }

        box.hidden = false;
        box.innerHTML = '';
        box.appendChild(el('div', 'flight-sub', 'Loading booking options...'));
        button.disabled = true;

        try {
            let options = state.bookingCache[flight.booking_token];
            if (!options) {
                const s = state.search;
                const res = await fetch('/api/flights/booking', {
                    method: 'POST',
                    headers: jsonHeaders,
                    body: JSON.stringify({
                        booking_token: flight.booking_token,
                        origin: s.origin,
                        destination: s.dest,
                        depart_date: s.depart,
                        adults: s.adults
                    })
                });
                const data = await res.json();
                if (!res.ok || data.error) throw new Error(data.error || 'Could not load booking options.');
                options = data.options;
                state.bookingCache[flight.booking_token] = options;
            }
            renderSellers(box, flight, options);
        } catch (err) {
            box.innerHTML = '';
            box.appendChild(el('div', 'flight-sub error', err.message));
            addGoogleFallback(box);
        } finally {
            button.disabled = false;
        }
    }

    function addGoogleFallback(box) {
        const fallback = el('button', 'chip', 'Open on Google Flights ↗');
        fallback.type = 'button';
        fallback.addEventListener('click', () => openLink(state.meta.google_flights_url));
        box.appendChild(fallback);
    }

    function renderSellers(box, flight, options) {
        box.innerHTML = '';
        if (!options.length) {
            box.appendChild(el('div', 'flight-sub', 'No booking options were returned for this flight.'));
            addGoogleFallback(box);
            return;
        }

        options.forEach(opt => {
            const row = el('div', 'seller-row');
            const left = el('div');
            left.appendChild(el('strong', '', opt.seller));

            // Mark the airline's own site
            const sellerName = opt.seller.toLowerCase();
            const isAirline = flight.airlines.some(a => {
                const name = a.toLowerCase();
                return sellerName.includes(name) || name.includes(sellerName);
            });
            if (isAirline) left.appendChild(el('span', 'flight-tag', 'Airline site'));
            if (opt.title) left.appendChild(el('div', 'flight-sub', opt.title));
            row.appendChild(left);

            const right = el('div', 'seller-right');
            if (opt.price) right.appendChild(el('span', 'flight-price-small', formatPrice(opt.price)));
            const go = el('button', 'btn-secondary-pill', 'Go to site ↗');
            go.type = 'button';
            go.addEventListener('click', () => {
                if (opt.post_data) openPost(opt.url, opt.post_data);
                else openLink(opt.url);
            });
            right.appendChild(go);
            row.appendChild(right);
            box.appendChild(row);
        });
    }
})();
