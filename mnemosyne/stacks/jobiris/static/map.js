// Map view of the board: points closer than MERGE_PX on screen merge into
// one circle, regrouped on every zoom; the number in it counts the jobs.
// Leaflet needs a visible container, so the map is built the first time the
// map view shows (static/view.js sends jobiris:view).
(function () {
  const dataEl = document.getElementById('map-data');
  if (!dataEl) return;

  // order: statuses from most to least advanced (tojson sorts the keys of colours)
  const { points, colours, order } = JSON.parse(dataEl.textContent);
  const GREY = '#8a8a96';
  const MERGE_PX = 40;
  const rank = status => { const i = order.indexOf(status); return i < 0 ? order.length : i; };

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }

  // Jobs of a group by place name, the place with the most jobs first
  function byPlace(group) {
    const places = new Map();
    for (const point of group.points) {
      if (!places.has(point.place)) places.set(point.place, []);
      places.get(point.place).push(...point.jobs);
    }
    return [...places.entries()].sort((a, b) => b[1].length - a[1].length);
  }

  // Titles and employers come from the job APIs: built as text nodes, never as HTML.
  // A title opens the job's detail drawer (data-job, handled by the board).
  function popupFor(group) {
    const box = el('div', 'popup-box');
    for (const [place, jobs] of byPlace(group)) {
      box.appendChild(el('div', 'popup-place', `${place} · ${jobs.length} ${jobs.length === 1 ? 'Job' : 'Jobs'}`));
      const list = el('ul', 'popup-list');
      for (const job of jobs) {
        const item = el('li');
        const title = el('button', 'popup-job', job.title);
        title.type = 'button';
        title.dataset.job = job.refnr;
        title.style.color = colours[job.status] || GREY;
        item.appendChild(title);
        item.appendChild(el('div', 'popup-sub', `${job.company} · ${job.status}`));
        list.appendChild(item);
      }
      box.appendChild(list);
    }
    return box;
  }

  function tooltipFor(group) {
    const names = byPlace(group).map(([place]) => place);
    const more = names.length > 2 ? ` +${names.length - 2}` : '';
    return `${names.slice(0, 2).join(', ')}${more} · ${group.count}`;
  }

  let map = null;

  function build() {
    map = L.map('map');
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors',
    }).addTo(map);
    const layer = L.layerGroup().addTo(map);

    // Greedy: the biggest points seed the groups, so a group centres on the
    // dense spot; a point joins the first group whose seed is near enough
    function regroup() {
      layer.clearLayers();
      const groups = [];
      for (const point of [...points].sort((a, b) => b.jobs.length - a.jobs.length)) {
        const px = map.project([point.lat, point.lon]);
        let group = groups.find(g => g.seed.distanceTo(px) < MERGE_PX);
        if (!group) {
          group = { seed: px, points: [], count: 0, lat: 0, lon: 0, status: point.status };
          groups.push(group);
        }
        const n = point.jobs.length;
        group.points.push(point);
        group.lat += point.lat * n; group.lon += point.lon * n; group.count += n;
        if (rank(point.status) < rank(group.status)) group.status = point.status;
      }
      for (const group of groups) {
        const size = Math.round(18 + 5 * Math.log2(group.count));
        const icon = L.divIcon({
          className: 'job-group',
          html: `<div style="width:${size}px;height:${size}px;background:${colours[group.status] || GREY}">`
                + `${group.count > 1 ? group.count : ''}</div>`,
          iconSize: [size, size],
        });
        L.marker([group.lat / group.count, group.lon / group.count], { icon })
          .bindTooltip(tooltipFor(group), { direction: 'top', offset: [0, -size / 2] })
          .bindPopup(popupFor(group), { maxWidth: 360 })
          .addTo(layer);
      }
    }

    if (points.length) {
      map.fitBounds(L.latLngBounds(points.map(p => [p.lat, p.lon])), { padding: [30, 30], maxZoom: 12 });
    } else {
      map.setView([51.2, 10.4], 6);  // Germany
    }
    regroup();
    map.on('zoomend', regroup);
  }

  function show() {
    if (document.documentElement.getAttribute('data-view') !== 'map') return;
    if (map) map.invalidateSize(); else build();
  }

  // "Auf Karte zeigen" in the drawer: centre on the job (the view is map by now)
  document.addEventListener('jobiris:focus', (e) => {
    show();
    if (!map) return;
    map.setView([e.detail.lat, e.detail.lon], Math.max(map.getZoom(), 13));
    document.getElementById('map').scrollIntoView({ block: 'nearest' });
  });

  document.addEventListener('jobiris:view', show);
  show();
})();
