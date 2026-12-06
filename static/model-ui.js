function modelFormFields(dp) {
  const select = (id, label, choices, value) => `<div class="fld"><label for="${id}">${label}</label><select id="${id}">${choices.map(([key,text]) => `<option value="${key}" ${key === value ? 'selected' : ''}>${text}</option>`).join('')}</select></div>`;
  const input = (id, label, value, type='number') => `<div class="fld"><label for="${id}">${label}</label><input type="${type}" step="any" id="${id}" value="${esc(value)}"></div>`;
  const levels = [['low','Düşük'],['medium','Orta'],['high','Yüksek']];
  const model = dp.demand_model || state.meta.model.demand_model;
  return `<div class="notice"><b>Senaryo modeli</b><br>Gerçek işletme verisiyle kalibre edilmedi. Düşük/yüksek düzeyler düzenlenebilir varsayımlardır.</div>
    <div class="fld-row">${input('sim-date','Simülasyon / gözlem tarihi',dp.simulation_date,'date')}
    ${select('sim-day','Gün türü',[['weekday','Hafta içi'],['weekend','Hafta sonu']],dp.day_type)}
    ${select('sim-season','Takvim',[['school','Okul dönemi'],['holiday','Tatil']],dp.season)}</div>
    <div class="fld-row">${select('sim-demand-level','Talep düzeyi (×0,7 / 1 / 1,3)',levels,dp.demand_level)}
    ${select('sim-speed-level','Hız düzeyi (×0,8 / 1 / 1,2)',levels,dp.speed_level)}
    ${select('sim-headway-level','Sefer aralığı (×0,8 / 1 / 1,25)',levels,dp.headway_level)}</div>
    <label class="check"><input type="checkbox" id="sim-range"> Düşük / orta / yüksek baskıyı karşılaştır — senaryo aralığı (ek çalıştırmalar)</label>
    <details><summary>Hız, durak beklemesi ve mesafe varsayımları</summary>
    <div class="fld-row">${(dp.speeds_kph || [24,16,20,15,26]).map((v,i) => input('sim-speed-'+i,SHORT_PERIODS[i]+' km/sa',v)).join('')}</div>
    <div class="fld-row">${input('sim-dwell','Durak taban beklemesi (dk)',dp.dwell_base_min)}${input('sim-passenger-sec','Biniş/iniş başına (sn)',dp.dwell_per_passenger_sec)}
    ${input('sim-detour','Yedek mesafe çarpanı',dp.fallback_detour)}${input('sim-tolerance','Yol eşleme toleransı (m)',dp.geometry_tolerance_m)}</div>
    <p class="hint">Geometrisi eşleşen yönlerde yol boyunca mesafe; diğerlerinde kuş uçuşu × yedek çarpan. Doğrulanmamış dönüş yönü eklenmez. Tek yön sonundan başına boş araç konumlandırma süresi varsayılır.</p></details>
    <details><summary>Bölgesel talep, çevre ağırlıkları ve saatlik profiller</summary>
    <p class="hint">Merkez / ilçe / ilçeler arası paylar, 06–23 saat profilleri ve çevre katsayıları JSON olarak düzenlenebilir. stop_overrides ile durak bazında district, features, population ve population_source belirtilebilir. Nüfus bilinmiyorsa null kalmalı; varsayımsal nüfusa population_source: "varsayım" yazın. Değişiklikler senaryoyla kaydedilir.</p>
    <label for="sim-model-json">Düzenlenebilir talep varsayımları</label><textarea id="sim-model-json" rows="14" spellcheck="false">${esc(JSON.stringify(model,null,2))}</textarea></details>`;
}

function readModelParams() {
  let demandModel;
  try { demandModel = JSON.parse($('#sim-model-json').value); }
  catch (error) { throw new Error('Talep varsayımları geçerli JSON olmalı: ' + error.message); }
  return {
    ...(state.params || state.meta.default_params),
    simulation_date: $('#sim-date').value, day_type: $('#sim-day').value, season: $('#sim-season').value,
    demand_level: $('#sim-demand-level').value, speed_level: $('#sim-speed-level').value,
    headway_level: $('#sim-headway-level').value,
    speeds_kph: [0,1,2,3,4].map(i => Number($('#sim-speed-'+i).value)),
    dwell_base_min: Number($('#sim-dwell').value), dwell_per_passenger_sec: Number($('#sim-passenger-sec').value),
    fallback_detour: Number($('#sim-detour').value), geometry_tolerance_m: Number($('#sim-tolerance').value),
    demand_model: demandModel,
  };
}

function scenarioResultHTML() {
  const result = state.result;
  const range = result.scenario_range;
  const summary = result.params.demand_summary || {};
  const geometries = result.lines.flatMap(l => Object.values(l.distance_methods || {})).filter(m => m.method !== 'unavailable');
  const exact = geometries.filter(m => m.method === 'source_geometry').length;
  let html = `<div class="notice"><b>Varsayımsal simülasyon sonucu</b><br>${esc(result.params.simulation_date)} · Tohum ${esc(result.params.seed)} · ${fmt(result.elapsed_s,1)} sn.
    Yolcu, kuyruk ve araç doluluğu korunum kontrolleri geçti. Bitiş: ertesi gün 01:00; araçta ve bekleyen yolcular tamamlanmış sayılmaz.
    Bekleme ortalaması ve P90 yalnızca binenleri kapsar; vazgeçenler ayrı gösterilir.</div>
    <div class="card"><h3>Model kapsamı</h3><p>Yol çizgisi: ${exact} yön. Yedek mesafe: ${geometries.length-exact} yön.</p>
    <p>Üretilen talep — merkez: ${fmt0((summary.generated_by_market || {}).center)}, ilçe: ${fmt0((summary.generated_by_market || {}).district)}, ilçeler arası: ${fmt0((summary.generated_by_market || {}).interdistrict)}.</p>
    <p class="hint">${esc(summary.district_method)} Nüfus verisi olmayan durak: ${fmt0(summary.population_missing_stops)}. Filo, talep ve hızlar varsayım.</p>
    <details><summary>Hat bazında mesafe yöntemleri</summary><table class="small"><thead><tr><th>Hat / yön</th><th>Yöntem ve gerekçe</th></tr></thead><tbody>${result.lines.map(l => Object.entries(l.distance_methods || {}).filter(([,m]) => m.method !== 'unavailable').map(([di,m]) => `<tr><td>${esc(l.id)} / ${di}</td><td>${m.method === 'source_geometry' ? 'Yol çizgisi' : 'Yedek mesafe'}: ${esc(m.reason)}${m.max_offset_m == null ? '' : ' · en büyük sapma '+fmt(m.max_offset_m,1)+' m'}</td></tr>`).join('')).join('')}</tbody></table></details></div>`;
  if (range) {
    html += `<div class="card"><h3>Senaryo aralığı</h3><p>${esc(range.note)}</p><p class="hint">Düşük baskı: düşük talep, yüksek hız, kısa aralık. Yüksek baskı: yüksek talep, düşük hız, uzun aralık. Aynı tohum kullanılır; yeni talep büyüklüğü yolcu kümesini değiştirir.</p><table class="small"><thead><tr><th>Gösterge</th><th>En düşük</th><th>En yüksek</th></tr></thead><tbody>`;
    for (const [metric, values] of Object.entries(range.metrics)) {
      const def = KPI_DEFS.find(d => d.key === metric || (metric === 'denied_events' && d.key === 'left_behind'));
      html += `<tr><td>${esc(def ? def.label : metric)}</td><td>${fmt(values.min,2)}</td><td>${fmt(values.max,2)}</td></tr>`;
    }
    html += '</tbody></table></div>';
  }
  return html;
}

function renderModelData() {
  const report = state.report, m = report.manulas, model = report.model_v2, context = report.context;
  $('#dataPanel').innerHTML = `<div class="notice"><b>Gerçek veri, türetilmiş veri ve varsayım</b><p>Bu model işletme doğruluğu yüzdesi vermez. Sonuçlar saha ölçümleriyle henüz doğrulanmadı.</p></div>
    <div class="card"><h3>Korunan MANULAŞ ağı</h3><p>${m.route_count} hat · ${m.stop_count} durak · ${m.routes_without_enough_stops.length} hat yetersiz durak nedeniyle pasif.</p><p>Hat adları, sıralı duraklar, kimlikler, kaynak bağlantıları ve mevcut yol çizgileri korundu. Dönüş yönü uydurulmadı.</p></div>
    ${Object.entries(model.classification).map(([key,value]) => `<div class="card"><h3>${{real:'Kaynak verisi',derived:'Türetilmiş veri',assumption:'Varsayım'}[key] || esc(key)}</h3><p>${esc(value)}</p></div>`).join('')}
    <div class="card"><h3>Çevre verisi kapsamı</h3><p>${context.stops_with_features} / ${m.stop_count} durağa özellik eşleşti. Nüfus verisi aktarılmadı.</p><p>${esc(context.note)}</p><p class="hint">Yeniden üretim: scripts/build_context.py. Düzenlenebilir katsayılar: Simülasyon sekmesi; kalıcı temel ayarlar data/model_assumptions.json.</p></div>
    ${model.sources.map(source => `<div class="card"><h3><a href="${esc(source.url)}" target="_blank" rel="noopener noreferrer">${esc(source.name)}</a></h3><p>${esc(source.date)}</p><p><b>Kapsam:</b> ${esc(source.scope)}</p><p><b>Kullanım:</b> ${esc(source.use)}</p><p><b>Eksikler:</b> ${esc(source.gaps)}</p></div>`).join('')}
    <div class="card"><h3>Sınırlar</h3><ul>${model.limitations.map(note => `<li>${esc(note)}</li>`).join('')}</ul></div>`;
}

async function compareObservations() {
  const box = $('#observation-result');
  try {
    if (!state.result || !state.result.run_id) throw new Error('Önce gözlem tarihini seçip simülasyon çalıştırın.');
    const file = $('#observation-file').files[0];
    const csv = file ? await file.text() : $('#observation-text').value;
    if (!csv.trim()) throw new Error('CSV dosyasını seçin veya içeriğini yapıştırın.');
    box.textContent = 'Durak ve tarih aralıkları karşılaştırılıyor...';
    const comparison = await apiPost('/api/observations/compare', {run_id: state.result.run_id, csv});
    const labels = {bekleyen:'Bekleyen',binen:'Binen',inen:'İnen',binemeyen:'Binememe olayları',bekleme_dk:'Bekleme'};
    box.innerHTML = `<div class="notice">${esc(comparison.note)}<p>Eşleşen satır: ${comparison.rows.length}; farklı tarih nedeniyle atlanan: ${comparison.skipped.length}.</p></div>` +
      Object.entries(comparison.summary).map(([use,metrics]) => `<div class="card"><h3>${use === 'dogrulama' ? 'Doğrulama' : 'Kalibrasyon'} — ortalama mutlak hata</h3><table class="small"><thead><tr><th>Ölçüm</th><th>Hata</th><th>Örnek</th></tr></thead><tbody>${Object.entries(metrics).map(([key,v]) => `<tr><td>${labels[key]}</td><td>${v.mae == null ? 'Ölçüm yok' : fmt(v.mae,2)+' '+esc(v.unit)}</td><td>${v.n}</td></tr>`).join('')}</tbody></table></div>`).join('') +
      `<div class="card"><h3>Satır karşılaştırmaları</h3>${comparison.rows.map(row => `<details><summary>${esc(row.stop_id)} · ${esc(row.date)} · ${Math.floor(row.start/60)}:${String(row.start%60).padStart(2,'0')}</summary><table class="small"><thead><tr><th>Ölçüm</th><th>Gözlem</th><th>Model</th><th>Mutlak hata</th></tr></thead><tbody>${Object.keys(labels).map(key => `<tr><td>${labels[key]}</td><td>${row.observed[key] == null ? '—' : fmt(row.observed[key],2)}</td><td>${row.simulated[key] == null ? '—' : fmt(row.simulated[key],2)}</td><td>${row.absolute_errors[key] == null ? '—' : fmt(row.absolute_errors[key],2)}</td></tr>`).join('')}</tbody></table></details>`).join('')}</div>`;
  } catch (error) { box.textContent = error.message; toast(error.message); }
}
