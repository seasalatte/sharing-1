// Site-wide behaviour: theme switch, dropdown menus, navbar search suggestions.
(function () {
    // ----- theme (light / dark / auto) -------------------------------------
    const root = document.documentElement;
    const media = window.matchMedia('(prefers-color-scheme: dark)');

    function storedChoice() {
        try { return localStorage.getItem('theme') || 'auto'; } catch (e) { return 'auto'; }
    }
    function applyTheme(choice) {
        const dark = choice === 'dark' || (choice === 'auto' && media.matches);
        root.setAttribute('data-theme', dark ? 'dark' : 'light');
        document.querySelectorAll('[data-theme-choice]').forEach(btn => {
            btn.setAttribute('aria-pressed', String(btn.dataset.themeChoice === choice));
        });
    }
    applyTheme(storedChoice());

    document.querySelectorAll('[data-theme-choice]').forEach(btn => {
        btn.addEventListener('click', () => {
            try { localStorage.setItem('theme', btn.dataset.themeChoice); } catch (e) { /* private mode */ }
            applyTheme(btn.dataset.themeChoice);
        });
    });
    media.addEventListener('change', () => { if (storedChoice() === 'auto') applyTheme('auto'); });

    // ----- dropdown menus (<details class="menu">) ---------------------------
    const menus = Array.from(document.querySelectorAll('details.menu'));
    menus.forEach(menu => menu.addEventListener('toggle', () => {
        if (menu.open) menus.forEach(other => { if (other !== menu) other.open = false; });
    }));
    document.addEventListener('click', e => {
        menus.forEach(menu => { if (menu.open && !menu.contains(e.target)) menu.open = false; });
    });
    document.addEventListener('keydown', e => {
        if (e.key === 'Escape') menus.forEach(menu => { menu.open = false; });
    });

    // ----- navbar search suggestions ----------------------------------------
    const input = document.getElementById('nav-search-input');
    const box = document.getElementById('nav-suggest');
    if (!input || !box) return;

    let timer = null;
    let latest = '';
    let active = -1;

    function hide() {
        box.style.display = 'none';
        box.innerHTML = '';
        active = -1;
    }

    function group(title) {
        const g = document.createElement('div');
        g.className = 'suggest-group';
        g.textContent = title;
        box.appendChild(g);
    }

    function item(label, extra, href) {
        const a = document.createElement('a');
        a.className = 'suggest-item';
        a.href = href;
        a.textContent = label;
        if (extra) {
            const small = document.createElement('small');
            small.textContent = extra;
            a.appendChild(small);
        }
        box.appendChild(a);
    }

    function render(data) {
        box.innerHTML = '';
        active = -1;
        const total = data.hospitals.length + data.specialties.length + data.cities.length;
        if (!total) {
            const empty = document.createElement('div');
            empty.className = 'suggest-empty';
            empty.textContent = 'No matches. Press Enter to search everywhere.';
            box.appendChild(empty);
        }
        if (data.hospitals.length) {
            group('Hospitals');
            data.hospitals.forEach(h => item(h.name, h.city, `/hospital/${encodeURIComponent(h.name)}`));
        }
        if (data.specialties.length) {
            group('Specialties');
            data.specialties.forEach(s => item(s, '', `/search?category_2=${encodeURIComponent(s.toLowerCase())}`));
        }
        if (data.cities.length) {
            group('Cities');
            data.cities.forEach(c => item(c, '', `/search?city=${encodeURIComponent(c.toLowerCase())}`));
        }
        box.style.display = 'block';
    }

    input.addEventListener('input', () => {
        const q = input.value.trim();
        latest = q;
        clearTimeout(timer);
        if (q.length < 2) { hide(); return; }
        timer = setTimeout(async () => {
            try {
                const res = await fetch(`/api/suggest?q=${encodeURIComponent(q)}`);
                const data = await res.json();
                if (q === latest) render(data); // ignore answers to older keystrokes
            } catch (err) {
                console.error('Search suggestion error:', err);
            }
        }, 200);
    });

    input.addEventListener('keydown', e => {
        const items = Array.from(box.querySelectorAll('.suggest-item'));
        if (e.key === 'Escape') { hide(); return; }
        if (!items.length || (e.key !== 'ArrowDown' && e.key !== 'ArrowUp' && e.key !== 'Enter')) return;

        if (e.key === 'Enter') {
            if (active >= 0) { e.preventDefault(); window.location.href = items[active].href; }
            return; // otherwise the form submits and opens /search?q=...
        }
        e.preventDefault();
        active = e.key === 'ArrowDown' ? (active + 1) % items.length : (active - 1 + items.length) % items.length;
        items.forEach((el, i) => el.classList.toggle('active', i === active));
    });

    document.addEventListener('click', e => {
        if (!input.contains(e.target) && !box.contains(e.target)) hide();
    });
})();
