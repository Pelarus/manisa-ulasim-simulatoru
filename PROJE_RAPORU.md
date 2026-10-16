# Manisa Toplu Taşıma Simülatörü — Proje Raporu

**İnceleme tarihi:** 13 Ekim 2026  
**İncelenen sürüm:** çalışma alanındaki mevcut dosyalar

## Yönetici özeti

Proje, Manisa merkez ilçelerindeki otobüs hatlarını harita üzerinde incelemek, senaryo düzenlemek, yolcu hizmetini simüle etmek ve filo/sefer aralıkları için öneri üretmek üzere geliştirilmiş yerel bir web uygulamasıdır. Flask tabanlı API; durak, hat ve senaryo verilerini sağlar, Python simülasyon motoru talep ve otobüs hareketlerini hesaplar, tarayıcı arayüzü Leaflet haritası ve grafiklerle sonuçları gösterir.

Proje işlevsel bir prototip ve senaryo karşılaştırma aracı olarak anlamlı bir temel sunuyor. Ancak yolcu talebi, çekim ağırlıkları, filo büyüklükleri, sefer aralıkları ve seyahat hızları varsayımsal. Bu nedenle üretilen bekleme, kuyruk ve filo sonuçları gerçek işletme performansının tahmini olarak kullanılmamalı; gerçek talep ve sefer verisiyle kalibre edilmeden yatırım veya hizmet planı kararı vermek için yeterli değildir.

## Projenin kapsamı

- Hat ve durakları haritada gösterme; durak kaynak ve kapalı durak bilgilerini inceleme.
- Hat ekleme/düzenleme ve hatları etkinleştirme veya devre dışı bırakma.
- Günün beş döneminde yolculuk talebi, bekleme, kuyruk, kapasite, sefer ve otobüs hareketi simülasyonu.
- Global, sınırlı veya hat bazında filo/sefer aralığı optimizasyonu.
- Hat senaryolarını JSON olarak kaydetme ve yükleme.
- Veri kaynaklarının eşleştirme ve kapsam özetini arayüzde sunma.

## Mimari ve dosya yapısı

| Bileşen | Sorumluluk |
|---|---|
| `app.py` | Flask sayfaları ve `/api/*` uçları; parametre varsayılanları, senaryo dosyaları |
| `sim/network.py`, `sim/geo.py` | Hat çevrim süresi, mesafe, erişim, aktarma ve coğrafi arama |
| `sim/demand.py` | Saatlik profile ve durak ağırlıklarına göre sentetik yolculuk üretimi |
| `sim/engine.py` | Sefer planı, otobüs ve yolcu kuyruklarının olay tabanlı simülasyonu; KPI üretimi |
| `sim/optimizer.py` | Filo tahsisi ve dönemsel sefer aralığı adaylarının değerlendirilmesi |
| `static/index.html`, `static/app.js`, `static/style.css` | Tek sayfalı Türkçe kullanıcı arayüzü, harita, grafikler ve düzenleyiciler |
| `scripts/build_data.py` | Ham Excel/KML/KMZ kaynaklarından uygulama JSON’larını üretme |
| `scripts/smoke_test.py` | Elle/komut satırından çalıştırılabilen duman kontrolü betiği |
| `data/raw/` | Kaynak Excel, KML ve KMZ dosyaları |
| `API_CONTRACT.md` | API veri şekilleri, uçlar ve birimler |

Çalıştırma: kök dizinde `python app.py` veya Windows’ta `baslat.bat`; varsayılan adres `http://127.0.0.1:5000`. Bağımlılıklar `requirements.txt` içinde Flask ve openpyxl ile sınırlı. Harita katmanları ve grafik kütüphaneleri HTML’den CDN üzerinden yükleniyor.

## Veri envanteri

Mevcut JSON dosyalarının yapısal sayımı:

- **1.722 durak:** 1.540 ana liste, 77 montaj listesi, 63 güzergâh verisi ve 42 hat geometrisinden üretilen nokta.
- **310 kapalı durak** kaydı.
- **15 hat:** 1–14 ve 112 numaralı hatlar.
- Hat güzergâhlarındaki durak kimliklerinin tamamı `stops.json` içinde bulundu; bu kontrol sırasında eksik referans görülmedi.
- `data/data_report.json`, ana listedeki 3.707 durağın 1.540’ını çalışma kapsamına aldığını bildiriyor.

Kaynak listesi Manisa Büyükşehir Belediyesi açık veri setlerine ve yerel ham dosyalara işaret ediyor. Eşleştirme koordinat yakınlığıyla yapılıyor; hat noktaları için 60 m, montaj ve güzergâh noktaları için 40 m eşik kullanılmış. Hat verisinde 537 noktanın 495’i mevcut durağa oturtulmuş, 42 yeni hat noktası oluşturulmuş; raporda bir hat/direction anahtarı atlanmış olarak kayıtlı.

Veri raporundaki bazı montaj sayımları aritmetik olarak tam uyuşmuyor: Şehzadeler için 106 eşleşme + 28 yeni kayıt, 135 ayrıştırılmış satırdan bir eksik; Yunusemre için 140 + 49, 190 satırdan bir fazla. Kaynakta tekrar satır veya sayım tanımı farkı olabilir; uygulamada kullanılan eşleştirme sonuçları ham dosyadan yeniden doğrulanmalı. Ayrıca `master_in_scope` sayısı ile `stops.json` içindeki `master` kaynaklı kayıt sayısı aynı olduğundan, kapsam dışında kalan 2.167 ana liste durağı uygulama veri setinde yok.

### Yön verisi düzeltmesi (2026-10-16)

Not: Yukarıdaki sayımlar KML tabanlı eski veri setine aittir. Güncel ağ MANULAŞ'tan alınan 309 hattır (299 aktif). MANULAŞ her hat için tek durak listesi yayımlıyor ve dönüş yönü vermiyor. `scripts/fix_directions.py` şunları yaptı (sayılar `data/direction_fixes.json` dosyasından):

- 12 hatta (1, 2, 3, 4, 5, 6, 7, 8, 11, 12, 14, 21) dönüş yönü OSM `route=bus` ilişkilerinden doğrulandı ve `directions.D` alanına yazıldı; 62 OSM durağı eklendi. Hat 1–12'de `merkez_2025.kml` noktaları bu D'yi bağımsız olarak destekliyor (KML'nin g/d etiketi ters kullanılıyor).
- 23 hatta durak dizisi temizlendi: 14 hatta ardışık tekrar eden durak birleştirildi, 9 hatta güzergâhtan 8 km+ sapan 12 "spike" durak çıkarıldı (kural tabanlı varsayım; özgün liste korunuyor).
- 2 ters ikiz çift (163↔176, 195↔197) ve 240 hattın G'sinin ters sırası yalnızca `directions_inferred` alanında aday olarak tutuluyor; simülasyona girmiyor.

Kullanıcı kararları (2026-10-16, `APPLY_DECISIONS` in `scripts/fix_directions.py`): doğrulanmış D'si olmayan tüm hatlarda dönüş = G'nin ters sırası (`inferred_reverse`, halka hatlar dahil); ikiz çiftler tek hat (163+176 → 163, 195+197 → 195); çalışma kapsamı Şehzadeler, Yunusemre ve Turgutlu (duraklarının en az yarısı bu ilçe merkezlerine en yakın olan 81 hat aktif, 216 hat kapsam dışı; özgün değer `active_original` alanında).

Ek kararlar (2026-10-16): 216 TEST HATTI kapsam dışı (80 aktif hat). Talep `demand_model.scope_districts = ["merkez", "turgutlu"]` ile yalnızca kapsam ilçelerindeki duraklarda üretiliyor. 51 hatta hizmet saatleri, sefer aralıkları ve filo MANULAŞ hafta içi kalkışlarından türetildi (`scripts/import_schedules.py`); 29 hatta (Turgutlu 155–160 dahil) kaynakta gerçek saat yok, varsayımlar sürüyor.

Günlük yolculuk varsayılanı 40 000'den 73 000'e çıkarıldı (aralık 57 000–105 000): 155 No'lu kooperatifin 2022'de açıkladığı 14,5 milyon yıllık yolcu, MANULAŞ kalkış sayılarıyla kapsam hatlarına ölçeklendi; kişi başı 0,12 yolculuk (`daily_trips_estimate`). Motor artık yayımlanan kalkış saatlerini kullanabiliyor (`network.timetable_times`); Turgutlu hatları için güvenilir saat kaynağı bulunamadı, saatleri tahmini.

## Simülasyon yaklaşımı ve varsayımlar

Varsayılan senaryoda günlük talep 40.000 yolculuk, yürüme/aktarma yarıçapları 400 m, en uzun bekleme 60 dk, rastgelelik tohumu 42 ve örnekleme aralığı 5 dk. Yolculuk üretimi 06:00–23:30 saatlik dağılımına, durak üretim/çekim ağırlıklarına ve mesafeyle azalan bir varış çekim modeline dayanıyor. Hat seyahat süreleri kuş uçuşu durak mesafesinden, dönemsel sabit hız ve 1,35 çarpanından türetiliyor; canlı trafik, gerçek yol ağı, kavşak gecikmesi veya gerçek zamanlı araç konumu kullanılmıyor.

`data_report.json` talep profili ve çekim modeli, filo sayıları, sefer aralıkları, hat adları ve seyahat hızlarını açıkça sentetik/varsayımsal olarak işaretliyor. Simülasyon rastgeleliği sabit tohumla tekrar üretilebilir; bu, varsayımların doğruluğunu sağlamaz. Optimizasyon da bu modelin KPI’larına ve modelin ürettiği yolcu dağılımına göre aday karşılaştırır.

## Bulgular ve öncelikli iyileştirmeler

### Yüksek öncelik

1. **Modeli işletme verisiyle kalibre edin.** Gerçek saatlik biniş/iniş, sefer gerçekleşme, araç kapasitesi ve hat seyahat süreleri sağlanmadan raporlanan hizmet KPI’ları senaryo göstergesi olarak etiketlenmeli. Kalibrasyon için gözlem tarihi, kapsanan hatlar, veri eksikleri ve hata ölçüleri tanımlanmalı.
2. **API girdilerini doğrulayın.** `/api/simulate`, `/api/optimize` ve `/api/cycle` istemciden gelen iç içe hat nesnelerini doğrudan motora aktarıyor. Kimlik, koordinat, yön dizileri, hat aralıkları, filo/kapasite ve parametre aralıkları için şema doğrulaması eklenmeli. Şu an beklenmeyen girdiler yakalanıp 500 hata yanıtına dönüşebiliyor.
3. **Montaj veri sayımlarını uzlaştırın.** Kaynak satırı, ayrıştırılan kayıt, ana listeyle eşleşme, yeni kayıt ve yinelenen kayıt tanımları açıkça ayrılmalı; rapor üretiminde toplamların tutarlılığı doğrulanmalı.

### Orta öncelik

4. **Optimizasyon çıktısını iş kısıtlarıyla sınırlandırın.** Mevcut yöntem, hat talebi ve çevrim süresi ağırlıklarıyla toplam başlangıç filosunu hatlara yeniden dağıtıyor; kapasite alt sınırı başlangıç filosunu aşarsa toplam filo korunamayabilir. Filo bütçesi, depo/araç tipi, minimum hizmet ve sürücü/araç uygunluğu açık kısıtlar olarak modellenmeli veya ihlal durumları sonuçta belirtilmeli.
5. **Veri güncelliği ve köken bilgisini kaydedin.** Her ham dosya için alınma tarihi, sürüm/URL, koordinat sistemi, eşleştirme toleransı ve dönüştürme zamanı rapora eklenmeli. JSON verisinin yeniden üretim adımları belgelenmeli.
6. **Dış kaynak bağımlılıklarını yönetin.** Leaflet, Chart.js ve OpenStreetMap döşemeleri harici ağ erişimine bağlı; sürüm sabitleme, lisans/atıf, çevrimdışı çalışma ve istek sınırı davranışı belgelenmeli.

### Düşük öncelik

7. **Tekrarlanabilir kalite kontrolleri ekleyin.** JSON şema/kimlik kontrolleri, API mutlu yol ve hatalı girdi kontrolleri, örnek senaryo regresyon ölçümleri `smoke_test.py` üzerinden veya ayrı test komutlarıyla otomatikleştirilebilir.
8. **Kullanım ve kurulum belgelerini tamamlayın.** README; Python sürümü, sanal ortam, kurulum, çalıştırma, veri üretimi, senaryo yedeği ve sınırlamaları açıklamalı. `requirements.txt` bağımlılık sürümlerini sabitlemeli.

## İnceleme sınırları

Bu rapor kaynak kodu, API sözleşmesini ve mevcut veri dosyalarının envanterini okuyarak hazırlanmıştır. Simülasyon veya optimizasyon çalıştırılmadı; otomatik test ve görsel arayüz testi yapılmadı. Ham kaynakların belediye tarafındaki güncelliği ve sahadaki doğruluğu bağımsız olarak teyit edilmedi.

## Sonuç

Proje, veri kaynaklarını haritalı bir senaryo aracıyla birleştiren iyi ayrıştırılmış bir prototip. En büyük açık algoritmik karmaşıklıktan çok, sonuçların dayandığı sentetik talep ve işletme parametreleri ile API veri doğrulaması. Önce montaj sayımları uzlaştırılıp hat verisi için doğruluk kontrolleri eklenmeli; ardından gerçek işletme ölçümleriyle kalibrasyon ve kısıtlı filo optimizasyonu yapılmalı. Bu çalışmalar tamamlanana kadar çıktılar keşif ve karşılaştırma amaçlı değerlendirilmelidir.
