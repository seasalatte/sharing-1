// Interactive globe for the home page (needs d3 from static/vendor/d3.min.js).
//   yellow = the user's country (Taiwan when logged out)
//   red    = countries where we have hospital data (popup open by default)
//   blue   = other countries (popup only when clicked)
// The globe can be dragged to spin but never zoomed. Colours are fixed (not theme-based):
// the glow around the globe lets it blend into both the light and the dark page.
(function () {
    const root = document.getElementById('globe');
    if (!root || !window.d3) return;

    const cfg = JSON.parse(root.dataset.config || '{}');
    const user = cfg.user;
    if (!user) return;

    const SIZE = 600, CX = 300, CY = 300, R = 258;
    const COLORS = { user: '#F5A524', available: '#E5484D', planned: '#4DA3FF' };
    const PIN = 'M0,0 C-3,-7 -10,-12 -10,-20 A10,10 0 1,1 10,-20 C10,-12 3,-7 0,0 Z'; // tip at (0,0)

    // ----- SVG skeleton -----------------------------------------------------
    const svg = d3.select(root).append('svg')
        .attr('class', 'globe-svg')
        .attr('viewBox', `0 0 ${SIZE} ${SIZE}`)
        .attr('tabindex', 0)
        .attr('role', 'img')
        .attr('aria-label', 'Globe. Drag to rotate. Markers show your country and destination countries.');

    const defs = svg.append('defs');
    function radial(id, cx, cy, r, stops) {
        const g = defs.append('radialGradient').attr('id', id).attr('gradientUnits', 'userSpaceOnUse')
            .attr('cx', cx).attr('cy', cy).attr('r', r);
        stops.forEach(([offset, color, opacity]) =>
            g.append('stop').attr('offset', offset).attr('stop-color', color).attr('stop-opacity', opacity));
    }
    radial('g-halo', CX, CY, 300, [[0.84, '#7dd3fc', 0.8], [0.9, '#38bdf8', 0.38], [0.96, '#2563eb', 0.12], [1, '#1d4ed8', 0]]);
    radial('g-ocean', CX - 70, CY - 90, R * 1.55, [[0, '#1b5cb8', 1], [0.55, '#0d3b84', 1], [1, '#06193f', 1]]);
    radial('g-shade', CX - 70, CY - 90, R * 1.55, [[0, '#ffffff', 0.16], [0.45, '#ffffff', 0], [1, '#00091f', 0.5]]);
    radial('g-atmos', CX, CY, R, [[0.78, '#7dd3fc', 0], [0.95, '#7dd3fc', 0.35], [1, '#e0f7ff', 0.85]]);
    defs.append('filter').attr('id', 'f-glow').attr('x', '-20%').attr('y', '-20%').attr('width', '140%').attr('height', '140%')
        .append('feGaussianBlur').attr('stdDeviation', 5);

    svg.append('circle').attr('cx', CX).attr('cy', CY).attr('r', 300).attr('fill', 'url(#g-halo)');
    svg.append('circle').attr('cx', CX).attr('cy', CY).attr('r', R).attr('fill', 'none')
        .attr('stroke', '#5ec8ff').attr('stroke-width', 12).attr('opacity', 0.75).attr('filter', 'url(#f-glow)');
    svg.append('circle').attr('cx', CX).attr('cy', CY).attr('r', R).attr('fill', 'url(#g-ocean)');

    const gratSel = svg.append('path').attr('fill', 'none').attr('stroke', 'rgba(150,200,255,0.12)').attr('stroke-width', 0.6);
    const landSel = svg.append('path').attr('fill', '#2f7fcf').attr('fill-opacity', 0.9)
        .attr('stroke', 'rgba(185,225,255,0.45)').attr('stroke-width', 0.5);
    const arcLayer = svg.append('g').attr('fill', 'none').attr('stroke', 'rgba(255,255,255,0.92)')
        .attr('stroke-width', 2).attr('stroke-linecap', 'round').style('pointer-events', 'none');

    svg.append('circle').attr('cx', CX).attr('cy', CY).attr('r', R).attr('fill', 'url(#g-shade)').style('pointer-events', 'none');
    svg.append('circle').attr('cx', CX).attr('cy', CY).attr('r', R).attr('fill', 'url(#g-atmos)').style('pointer-events', 'none');
    svg.append('circle').attr('cx', CX).attr('cy', CY).attr('r', R).attr('fill', 'none')
        .attr('stroke', 'rgba(170,230,255,0.9)').attr('stroke-width', 1.5).style('pointer-events', 'none');

    const markerLayer = svg.append('g');
    const popupLayer = document.createElement('div');
    popupLayer.className = 'globe-popups';
    root.appendChild(popupLayer);

    // ----- projection & data --------------------------------------------------
    const projection = d3.geoOrthographic().scale(R).translate([CX, CY]).clipAngle(90).precision(0.4);
    const path = d3.geoPath(projection);
    const graticule = d3.geoGraticule10();
    let land = null;

    const markers = [
        ...(cfg.planned || []).map(m => ({ ...m, kind: 'planned', open: false })),
        ...(cfg.available || []).map(m => ({ ...m, kind: 'available', open: true })),
        { ...user, kind: 'user', open: false }
    ];
    const destinations = (cfg.available || []).filter(m => m.code !== user.code);

    // Start turned towards the middle of the user -> first destination route
    let rotation = [-user.lon, -user.lat * 0.7];
    if (destinations.length) {
        const mid = d3.geoInterpolate([user.lon, user.lat], [destinations[0].lon, destinations[0].lat])(0.5);
        rotation = [-mid[0], -mid[1] * 0.7];
    }

    const arcSel = arcLayer.selectAll('path').data(destinations).enter().append('path');

    // ----- markers + popups ---------------------------------------------------
    const markerSel = markerLayer.selectAll('g').data(markers).enter().append('g')
        .attr('class', d => `globe-marker kind-${d.kind}`)
        .attr('tabindex', 0)
        .attr('role', 'button')
        .attr('aria-label', d => d.kind === 'user' ? `Your country: ${d.name}` : d.name);

    markerSel.each(function (d) {
        const g = d3.select(this);
        if (d.kind !== 'planned') {
            g.append('circle').attr('class', 'pulse').attr('r', 12).attr('fill', COLORS[d.kind]).attr('opacity', 0.6);
        }
        g.append('circle').attr('cx', 0).attr('cy', -16).attr('r', 20).attr('fill', 'transparent'); // easier to click
        g.append('path').attr('class', 'pin-body').attr('d', PIN).attr('fill', COLORS[d.kind])
            .attr('stroke', '#fff').attr('stroke-width', 1.5);
        g.append('circle').attr('cx', 0).attr('cy', -20).attr('r', 3.6).attr('fill', '#fff');

        const popup = document.createElement('div');
        popup.className = 'globe-popup';
        const label = document.createElement('span');
        label.textContent = d.name;
        const close = document.createElement('button');
        close.type = 'button';
        close.setAttribute('aria-label', `Close ${d.name}`);
        close.textContent = '×';
        close.addEventListener('click', () => { d.open = false; scheduleDraw(); });
        popup.append(label, close);
        popupLayer.appendChild(popup);
        d.popup = popup;
    });

    function toggle(d) { d.open = !d.open; scheduleDraw(); }
    markerSel.on('click', (event, d) => { event.stopPropagation(); toggle(d); });
    markerSel.on('keydown', (event, d) => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); toggle(d); }
    });

    // ----- drawing --------------------------------------------------------------
    let frame = null;
    function scheduleDraw() {
        if (frame) return;
        frame = requestAnimationFrame(() => { frame = null; draw(); });
    }

    function draw() {
        projection.rotate([rotation[0], rotation[1]]);
        const center = [-rotation[0], -rotation[1]];

        gratSel.attr('d', path(graticule));
        landSel.attr('d', land ? path(land) : null);
        arcSel.attr('d', d => path({ type: 'LineString', coordinates: [[user.lon, user.lat], [d.lon, d.lat]] }));

        const k = (root.getBoundingClientRect().width || SIZE) / SIZE;
        markerSel.each(function (d) {
            const p = projection([d.lon, d.lat]);
            const visible = !!p && d3.geoDistance([d.lon, d.lat], center) < Math.PI / 2 - 0.02;
            d3.select(this).style('display', visible ? null : 'none');
            if (visible) d3.select(this).attr('transform', `translate(${p[0]},${p[1]})`);

            if (d.open && visible) {
                d.popup.style.display = 'flex';
                d.popup.style.transform = `translate(${p[0] * k}px, ${(p[1] - 34) * k}px) translate(-50%, -100%)`;
            } else {
                d.popup.style.display = 'none';
            }
        });
    }

    // ----- dragging (rotate only; the wheel is left alone so the page still scrolls) -------
    const node = svg.node();
    const reduceMotion = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    let dragging = false, last = null, velocity = [0, 0], momentum = null;

    function degreesPerPixel() {
        const px = R * ((root.getBoundingClientRect().width || SIZE) / SIZE);
        return (180 / Math.PI) / px;   // 1 px of drag turns the surface by 1 px
    }
    function rotateBy(dLon, dLat) {
        rotation[0] += dLon;
        rotation[1] = Math.max(-70, Math.min(70, rotation[1] + dLat));
        scheduleDraw();
    }
    function stopMomentum() { if (momentum) { cancelAnimationFrame(momentum); momentum = null; } }

    node.addEventListener('pointerdown', e => {
        if (e.target.closest && e.target.closest('.globe-marker')) return;
        dragging = true;
        last = [e.clientX, e.clientY];
        velocity = [0, 0];
        stopMomentum();
        node.classList.add('dragging');
        if (node.setPointerCapture && e.pointerId !== undefined) {
            try { node.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
        }
    });
    node.addEventListener('pointermove', e => {
        if (!dragging) return;
        const k = degreesPerPixel();
        const dx = (e.clientX - last[0]) * k;
        const dy = (e.clientY - last[1]) * k;
        last = [e.clientX, e.clientY];
        velocity = [dx, -dy];
        rotateBy(dx, -dy);
    });
    function endDrag() {
        if (!dragging) return;
        dragging = false;
        node.classList.remove('dragging');
        if (reduceMotion) return;
        const glide = () => {   // a short glide after letting go
            velocity = [velocity[0] * 0.94, velocity[1] * 0.94];
            if (Math.abs(velocity[0]) < 0.02 && Math.abs(velocity[1]) < 0.02) { momentum = null; return; }
            rotateBy(velocity[0], velocity[1]);
            momentum = requestAnimationFrame(glide);
        };
        momentum = requestAnimationFrame(glide);
    }
    node.addEventListener('pointerup', endDrag);
    node.addEventListener('pointercancel', endDrag);
    node.addEventListener('keydown', e => {
        const step = 10;
        if (e.key === 'ArrowLeft') { rotateBy(step, 0); e.preventDefault(); }
        if (e.key === 'ArrowRight') { rotateBy(-step, 0); e.preventDefault(); }
        if (e.key === 'ArrowUp') { rotateBy(0, -step); e.preventDefault(); }
        if (e.key === 'ArrowDown') { rotateBy(0, step); e.preventDefault(); }
    });
    window.addEventListener('resize', scheduleDraw);

    // ----- go -------------------------------------------------------------------
    draw();
    fetch(root.dataset.landUrl)
        .then(res => res.json())
        .then(data => { land = data; scheduleDraw(); })
        .catch(err => console.error('Could not load the globe outlines:', err));

    // handy for testing
    root.__globe = { markers, get rotation() { return rotation; }, draw, rotateBy };
})();
