// Refresh the default network from MANULAŞ's public route pages.
// Run: node scripts/import_manulas.js
const fs = require('node:fs');
const path = require('node:path');

const base = 'https://www.manulas.com.tr';
const root = path.resolve(__dirname, '..');
const decode = s => s.replace(/&#(?:x([0-9a-f]+)|(\d+));|&(?:amp|quot|apos|lt|gt|nbsp);/gi, (m, hex, dec) => {
  if (hex || dec) return String.fromCodePoint(parseInt(hex || dec, hex ? 16 : 10));
  return { '&amp;': '&', '&quot;': '"', '&apos;': "'", '&lt;': '<', '&gt;': '>', '&nbsp;': ' ' }[m.toLowerCase()] || m;
}).replace(/<[^>]*>/g, '').trim();

async function get(url) {
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const res = await fetch(base + url, { headers: { 'User-Agent': 'ManulasSimulator/1.0 (public route data import)' } });
      if (!res.ok) throw Error(`${url}: HTTP ${res.status}`);
      return await res.text();
    } catch (e) {
      if (attempt === 2) throw e;
      await new Promise(r => setTimeout(r, 500 * (attempt + 1)));
    }
  }
}

async function pool(items, worker, count = 6) {
  let cursor = 0;
  const out = new Array(items.length);
  await Promise.all(Array.from({ length: count }, async () => {
    while (cursor < items.length) {
      const i = cursor++;
      out[i] = await worker(items[i], i);
    }
  }));
  return out;
}

async function main() {
  const pages = await pool([1, 2, 3, 4, 5, 6, 7], n => get(`/RouteList?pageSize=50&page=${n}`), 3);
  const routes = [];
  for (const html of pages) {
    for (const [, card] of html.matchAll(/<article class="route-card">([\s\S]*?)<\/article>/g)) {
      const id = card.match(/RouteList\/Detail\/([^"']+)/)?.[1];
      const number = decode(card.match(/<span class="route-badge"[^>]*>([\s\S]*?)<\/span>/)?.[1] || '').replace(/^Hat\s+/i, '');
      const name = decode(card.match(/<h3 class="route-name">([\s\S]*?)<\/h3>/)?.[1] || '');
      if (id && number && name) routes.push({ id, number, name });
    }
  }
  if (routes.length < 300 || new Set(routes.map(r => r.id)).size !== routes.length) throw Error(`Route list incomplete: ${routes.length}`);
  console.log(`Listed ${routes.length} routes`);
  const existingLines = JSON.parse(fs.readFileSync(path.join(root, 'data/lines.json'), 'utf8'));
  const existingById = new Map(existingLines.map(l => [l.id, l]));
  const existingStops = JSON.parse(fs.readFileSync(path.join(root, 'data/stops.json'), 'utf8'));
  const stops = new Map();
  const failures = [];
  const lines = await pool(routes, async (route, i) => {
    try {
      const html = await get(`/RouteList/Detail/${route.id}`);
      const list = [...html.matchAll(/<div class="stop-item" onclick="flyToStop\(([-\d.]+),\s*([-\d.]+)\)"[\s\S]*?<h4>([\s\S]*?)<\/h4>/g)]
        .map(m => ({ lat: +m[1], lon: +m[2], name: decode(m[3]) }));
      const shapeText = html.match(/var shapePoints\s*=\s*(\[[\s\S]*?\]);/);
      const shape = shapeText ? JSON.parse(shapeText[1].replace(/,\s*]/g, ']')) : [];
      const ids = list.map(s => {
        const key = `M_${s.lat.toFixed(6)}_${s.lon.toFixed(6)}`;
        if (!stops.has(key)) {
          const prior = existingStops.find(p => Math.abs(p.lat - s.lat) < 0.00008 && Math.abs(p.lon - s.lon) < 0.0001);
          stops.set(key, {
            id: key, name: s.name, lat: s.lat, lon: s.lon, source: 'manulas',
            source_url: `${base}/RouteList/Detail/${route.id}`,
            shelter: prior?.shelter || false, shelter_date: prior?.shelter_date || null,
            shelter_type: prior?.shelter_type || null, weight_gen: prior?.weight_gen || 1,
            weight_att: prior?.weight_att || 1, tags: prior?.tags || []
          });
        }
        return key;
      });
      const prior = existingById.get(route.number);
      if (i % 50 === 0) console.log(`Imported ${i + 1}/${routes.length}`);
      return {
        id: route.number, name: route.name, color: prior?.color || '#1677b8',
        fleet: prior?.fleet || 8, capacity: prior?.capacity || 90,
        layover_min: prior?.layover_min ?? 5,
        service_start: prior?.service_start || '06:00', service_end: prior?.service_end || '23:30',
        headways: prior?.headways || [20, 15, 20, 15, 30],
        directions: { G: ids, D: [] }, geometry: { G: shape, D: [] },
        active: list.length >= 2, custom: false, source: 'manulas',
        source_url: `${base}/RouteList/Detail/${route.id}`,
        assumptions: ['fleet', 'capacity', 'service_start', 'service_end', 'headways', 'layover_min']
      };
    } catch (e) {
      failures.push({ route: route.number, error: String(e) });
      return null;
    }
  });
  if (failures.length) throw Error(`Import incomplete: ${JSON.stringify(failures.slice(0, 10))}`);
  const finalLines = lines.filter(Boolean);
  const finalStops = [...stops.values()];
  if (finalLines.length !== routes.length || finalStops.length < 1000) throw Error('Import count validation failed');
  fs.writeFileSync(path.join(root, 'data/lines.json'), JSON.stringify(finalLines, null, 1) + '\n');
  fs.writeFileSync(path.join(root, 'data/stops.json'), JSON.stringify(finalStops, null, 1) + '\n');
  const importReport = {
    source: `${base}/RouteList?pageSize=50&page=1`, imported_at: new Date().toISOString(),
    route_count: finalLines.length, stop_count: finalStops.length,
    routes_without_shape: finalLines.filter(l => !l.geometry.G.length).map(l => l.id),
    routes_without_enough_stops: finalLines.filter(l => l.directions.G.length < 2).map(l => l.id),
    note: 'Route and stop data are from MANULAŞ. Fleet, capacity, service hours and headways are simulation assumptions.'
  };
  fs.writeFileSync(path.join(root, 'data/manulas_import.json'), JSON.stringify(importReport, null, 2) + '\n');
  const reportPath = path.join(root, 'data/data_report.json');
  const report = JSON.parse(fs.readFileSync(reportPath, 'utf8'));
  report.manulas = importReport;
  fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + '\n');
  console.log(`Saved ${finalLines.length} routes, ${finalStops.length} stops`);
  console.log('Next: python scripts/fix_directions.py && python scripts/check_directions.py (return directions and stop-sequence fixes)');
}

main().catch(e => { console.error(e); process.exitCode = 1; });
