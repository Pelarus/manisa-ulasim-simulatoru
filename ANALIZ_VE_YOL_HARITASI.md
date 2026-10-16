# Manisa Otobüs Projesi — Analiz ve Geliştirme Yol Haritası

Tarih: 16 Ekim 2026 · Kapsam: `D:\projects\manisa_otobus_projesi` kod/veri incelemesi + belediyeden talep/yolcu verisi almadan gerçekçilik stratejisi

---

## 1. Mevcut durum (ne var, ne yok)

**Mimari.** Flask API (`app.py`) + olay tabanlı simülasyon (`sim/engine.py`) + talep üreteci (`sim/demand.py`) + yönlendirme (`sim/network.py`, doğrudan veya tek aktarmalı) + filo/sefer aralığı optimizasyonu (`sim/optimizer.py`) + Leaflet arayüzü (`static/`). Veri `scripts/build_data.py` ile ham dosyalardan üretiliyor.

**Gerçek (açık veri portalından) olanlar:** 3.707 durak kaydı (kapsamda 1.540), Şehzadeler/Yunusemre durak montaj listeleri, güzergah KMZ'leri, 2025 merkez ilçeler durak KML'i → birleşik 1.722 durak, 15 hat, 537 rota noktası.

**Uydurma olanlar** (`data_report.json › fabricated` kendisi de böyle diyor): yolcu talebi, filo büyüklükleri, sefer aralıkları, hat isimleri, seyahat hızları.

**Sonuç:** Coğrafya gerçek, davranış ve işletme parametreleri varsayım. Bu hâliyle simülasyon "mantıklı görünen" sonuç üretir ama bir karar için kullanılamaz; çünkü optimizer da uydurma başlangıç filosundan "iyileştirme" üretiyor.

## 2. Koddan çıkan başlıca zayıflıklar

| # | Bulgu | Neden önemli |
|---|-------|--------------|
| 1 | Talep **durak ağırlıklarından** üretiliyor (`weight_gen` = merkeze uzaklık + `rng.uniform`; `weight_att` = anahtar kelime etiketi). | Çok durağı olan bölge otomatik "çok talepli" oluyor (durak yoğunluğu yanlılığı). Nüfusla ilişki yok. |
| 2 | Saatlik profil (`HOURLY_PROFILE`) ve `daily_trips=40000` sabit. | Tek bir günlük profil; okul/üniversite/sanayi vardiyası, hafta sonu, dönem farkı yok. |
| 3 | Çekim modeli `exp(-d/3.5km)` sabit; 600 m altı varış yok. | Parametreler kalibre edilmemiş. |
| 4 | Mesafe = kuş uçuşu (haversine) × 1.35; hız sabit (15–26 km/s). Yürüme de haversine, 80 m/dk. | Gerçek yol/yaya ağı yok; nehir, demiryolu, yön farkı yok. KML'de rota çizgisi varsa kullanılmıyor (yalnız ilk koordinat okunuyor). |
| 5 | Yönlendirme: en çok **1 aktarma**, seçim yalnızca araç içi süreye göre; aktarma bekleme süresi sabit 5 dk. | Projenin ana fikri aktarma; sıklık (headway) ve aktarma cezası modele girmiyor. Yolcu aktarmayı eşit süreli doğrudan hatta tercih etmez. |
| 6 | Aktarma yürüme yarıçapı 400 m. | Gerçekte aktarma çoğunlukla aynı/komşu durakta; 400 m aşırı iyimser. |
| 7 | Araç süreleri ±%10 bağımsız gürültü. | Araç kümelenmesi (bunching) yok → gerçek bekleme süresi `H/2`'den büyük, model küçük çıkarır. |
| 8 | Optimizer yalnız **tüm gün sabit** filo dağıtımı ve headway değiştiriyor; güzergah değişmiyor, zaman dilimine göre araç kaydırma yok. | Projenin iki hedefinden ikisi de (araç aktarımı, güzergah değişikliği) henüz kodda yok. |
| 9 | Tek seed (42), güven aralığı yok. | Sonuç farkı gürültüden mi, iyileştirmeden mi bilinemiyor. |
| 10 | 15 hat gerçek ağın tamamı mı doğrulanmamış; `h74-48-1` atlanmış, hat adları uç duraklardan türetilmiş. | Kapsam hatası bütün sonuçları kaydırır. |
| 11 | `dest_cum` önbelleği O(n²) bellek; tek koşu süresi ölçülmemiş. | Rota arama gibi çok değerlendirme isteyen işler için hızlı bir değerlendirici gerekecek. |
| 12 | Yalnız `smoke_test.py` var; README yok. | Refactor güvenliği düşük. |

## 3. Ana sorun: belediye verisi olmadan "en gerçekçi" sonuç nasıl alınır?

**İlke:** Referans veri yokken tek bir "doğru" sayı üretmek mümkün değil. Hedef şu olmalı: (a) talebi **dışsal ve doğrulanabilir** verilerden yapısal olarak kurmak, (b) az sayıda **kendi topladığımız ölçümle** kalibre etmek, (c) sonucu **belirsizlik aralığı ve göreli iyileşme** olarak raporlamak. Mutlak değerler ("ortalama bekleme 8,4 dk") yerine "mevcut duruma göre %X azalma, tüm makul talep senaryolarında" demek savunulabilir.

### 3.1 Talep (kaç kişi, nereden nereye, ne zaman)

| Girdi | Kaynak (belediyesiz) | Ne yerine geçer |
|---|---|---|
| Nüfus yüzeyi | TÜİK ADNKS mahalle nüfusları + WorldPop / Meta HRSL 100 m ızgara | `weight_gen` (uydurma) |
| Yapı ve arazi kullanımı | OpenStreetMap: bina ayak izleri, konut/ticari/sanayi alanları | durak yoğunluğu yanlılığı |
| Çekim noktaları | OSM POI + kurum istatistikleri: üniversite öğrenci sayısı (YÖK Atlas), okul öğrenci sayısı (MEB), OSB çalışan sayısı (OSB / ilgili odalar), hastane kapasitesi (Sağlık Bak.), AVM/pazar | `weight_att` anahtar kelime puanları |
| Saatlik profil | Google Maps "popüler saatler" (POI başına manuel gözlem), okul/üniversite/vardiya saatleri | tek `HOURLY_PROFILE` |
| Yolculuk üretim oranları | Benzer orta ölçekli şehirlerin yayımlanmış Ulaşım Ana Planı raporları (kişi başı yolculuk, toplu taşıma payı) | `daily_trips=40000` |
| Mesafe azalımı (gravity) | Aynı raporlardaki yolculuk uzunluğu dağılımı | `exp(-d/3.5)` |

**Yöntem değişikliği:** Önce **bölge (mahalle veya ızgara hücresi)** düzeyinde nüfus/çekim → bölgeler arası yolculuk matrisi (gravity) → yolculuğu **yürüme erişimine göre durağa** dağıt. Böylece durak sayısı talebi şişirmez.

### 3.2 Arz (hat, sefer, filo, hız) — uydurma olan 3 kalemi gerçeğe çevirmek

1. **Canlı araç konumu:** Manisa'nın halka açık "otobüs nerede" uygulaması/web sayfası varsa, araç konumları birkaç hafta boyunca örneklenerek gerçek **sefer aralığı, aktif araç sayısı, tur süresi, durak arası hız** çıkarılır. En yüksek getirili tek adım. Dikkat: kullanım şartları ve istek sıklığı kontrol edilmeli; yalnız araç konumu, kişisel veri yok; hukuki açıdan avukat görüşü gerekir (ben hukuki tavsiye vermiyorum).
2. **Hat/zaman çizelgesi:** Uygulama veya durak tabelalarındaki ilk/son sefer ve sıklık bilgisi; Moovit/Transitland/Google'da Manisa GTFS'i var mı kontrol edilmeli (çıkarsa direkt kullanılır).
3. **Hız ve yol ağı:** OSM + OSRM/Valhalla ile gerçek yol mesafesi; saatlik tipik hız için Google/TomTom "tipik trafik" sorguları (küçük kota yeterli) veya canlı konum verisinden türetilen hızlar.
4. **Filo:** Tek tek sayılan canlı araç sayısı + kamuya açık ihale/Sayıştay/haber verileriyle çapraz kontrol. Not: MANULAŞ 2022 Sayıştay raporu yolcu/araç/hat sayısı içermiyor (yalnız mali tablo); bu yüzden orada aranmasın.

### 3.3 "Durakta bekleyen kişi sayısı" — doğrudan ölçmek

Bu değer zaten simülasyon çıktısı (`queue`). Doğrulamak için **küçük ama tasarlanmış saha sayımı** yeterli, çünkü ayarlanacak parametre sayısı az:

- **Örnekleme:** ~12–15 durak (merkez, üniversite, hastane, sanayi, mahalle içi; kapalı/açık durak karışık) × 4 zaman dilimi (sabah zirve, gün içi, akşam zirve, gece) × 2 gün (hafta içi + hafta sonu). Durak başına 30 dk; her 5 dakikada bekleyen sayısı + gelen/binen sayısı. Yaklaşık 10–15 kişi-gün (öneri; öğrenci/gönüllü ekibiyle yapılabilir).
- **Araç içi doluluk:** 6–8 hattın en yoğun kesiti için zirve saatte binen sayısı ve doluluk gözlemi.
- **Hızlı hane/yolcu anketi:** Google Forms (nereden–nereye, hangi hat, bekleme, aktarma tahammülü); gelen yanıtlar **mahalle nüfusuna göre ağırlıklandırılmalı** (yanlı örnek).
- **Şikayet madenciliği:** X/Ekşi/Şikayetvar/yerel haber/yorumlarda "dolu", "geç geliyor", "hat X" ifadeleriyle hat bazlı **göreli sıkıntı sıralaması**; model sıralamasıyla rank korelasyonu doğrulama sinyali olur (zayıf ama bedava).
- **Referans düzey kontrolü:** Karar.com'a göre Ramazan Bayramı'nda 4 gün ücretsiz toplu taşımada ~175 bin kişi kullanmış (≈44 bin/gün); bayram+ücretsiz olduğu için normal gün değeri değil, yalnızca büyüklük mertebesi çapası (modelin 40 bin varsayımıyla aynı mertebede). Bunun gibi yayımlanmış her tek sayı kalibrasyonda kısıt olarak kullanılabilir.

### 3.4 Belirsizliği yönetmek (en önemli kısım)

1. **Duyarlılık analizi ilk adım olsun:** Bugünkü sentetik talebi 3–4 makul alternatifle (düz nüfus, çekim ağırlıklı, sanayi vurgulu, uç değerler) çalıştırıp hangi çıktıların kararlı olduğuna bak. Kararlıysa o girdiye veri harcamaya gerek yok; değilse saha ölçümü oraya.
2. **Aralık raporla:** Her KPI için 20–50 tekrar (seed + parametre örneklemesi) ile %90 aralık.
3. **Robust öneri kuralı:** Bir değişiklik yalnızca makul talep senaryolarının çoğunda (ör. ≥%80) iyileştiriyorsa "öneri" olur.
4. **Veri güven etiketi:** Arayüzde her parametre için *ölçülmüş / türetilmiş / varsayım* rozeti.
5. **Holdout:** Kalibrasyonda birkaç hattı/durağı ayrı tutup modelin onları tahmin etmesini kontrol et.

## 4. Geliştirme adımları (öncelik sırasıyla)

**Faz 0 — Temel (≈1 hafta)**
- Tek koşu süresini ölç; çoklu seed çalıştırıcı + KPI güven aralığı ekle.
- Parametre envanteri: her sabit için kaynak sınıfı (ölçülmüş/türetilmiş/varsayım) `data/params_provenance.json`.
- Duyarlılık analizi (3.4/1) → hangi veriyi toplamanın değerli olduğunu belirle.
- 15 hattın gerçek ağı temsil edip etmediğini doğrula; `h74-48-1` ve eksik hatları incele; README ve birkaç birim test yaz.

**Faz 1 — Talep modelini yeniden kur (2–3 hafta)**
- TÜİK mahalle nüfusu + WorldPop/HRSL + OSM bina/POI toplama (`scripts/build_demand.py`).
- Bölge bazlı gravity modeli + durağa erişim (yürüme mesafesi azalımı); `weight_gen/att` kaldır.
- Zamana bağlı profiller (hafta içi/sonu, okul dönemi, vardiya).

**Faz 2 — Arzı gerçekleştir (2 hafta)**
- Canlı araç konumu toplayıcı (izin/ToS değerlendirmesi sonrası) → gerçek headway, filo, tur süresi, hız.
- OSM yol ağından gerçek mesafe/rota geometrisi; KML çizgilerini kullan; saatlik hız eğrisi.
- Bunching ve korelasyonlu seyahat süresi (gerçek bekleme > `H/2`).

**Faz 3 — Saha ölçümü ve kalibrasyon (2–3 hafta, Faz 1–2 ile paralel başlatılabilir)**
- Bölüm 3.3'teki sayım + anket + şikayet analizi.
- Kalibrasyon: gravity eğimi, günlük toplam, profil ölçeği için en küçük hata araması; holdout ile doğrulama; belirsizlik bantları.

**Faz 4 — Aktarma odaklı yönlendirme (1–2 hafta)**
- Beklenen bekleme = f(headway), aktarma cezası (parametre, ör. 5–15 dk eşdeğeri), en çok 2 aktarma, aynı/komşu durak aktarma (yarıçap 400 m → duyarlılıkla 100–250 m).
- Aktarma gönüllülüğü: talep elastikiyeti (aktarma çok artarsa yolculuk kaybı) — olmazsa aktarma çözümü iyimser görünür.

**Faz 5 — Projenin asıl hedefleri (3–4 hafta)**
- *Hatlar arası araç aktarımı:* zaman dilimi bazlı filo ataması (sabah A→B, akşam B→A), garaj konumu/boş sefer maliyeti ve şoför vardiya kısıtıyla.
- *Güzergah optimizasyonu:* hızlı bir yaklaşık değerlendirici (analitik atama) üzerinde yerel arama/ALNS: durak çıkar-ekle, hat kısalt/uzat/birleştir, ana hat–besleyici yapısı, aktarma merkezi seçimi. Tam olay simülasyonu yalnız en iyi adaylara.
- Amaç: toplam yolcu süresi (erişim + bekleme + binme + aktarma) ve aşırı doluluk cezası; kısıt: bus-km/filo bütçesi.

**Faz 6 — Sunum (1 hafta)**
- Senaryo karşılaştırma ekranı: aralık + güven rozetleri + "robust" işareti.
- Belediye verisi ileride gelirse takılacak adaptör (aynı şema); model yeniden kalibre edilir.

## 5. Şimdi yapılabilecek ilk üç iş
1. Duyarlılık analizi + çoklu seed (Faz 0) — veri toplamadan önce hangi belirsizliğin önemli olduğunu gösterir.
2. Canlı araç konumu/GTFS var mı araştırması (Faz 2) — uydurma 3 kalemi birden kapatabilir.
3. Saha sayım protokolünü ve çalışma formunu hazırlamak (Faz 3) — gönüllü/öğrenci ekibiyle erken başlatılabilir.

## Kaynaklar
- [Karar — Manisa Büyükşehir bayramda 175 bin kişiyi ücretsiz taşıdı](https://www.karar.com/sehir-haberleri/manisa-buyuksehir-bayramda-175-bin-kisiyi-ucretsiz-tasidi-2037954)
- [Sayıştay — MANULAŞ 2022 Düzenlilik Denetim Raporu](https://sayistay.gov.tr/reports/download/k2oe0bBYne-manisa-ulasim-hizmetleri-makine-sanayi-ve-ticaret-anonim-sirketi) (yolcu/araç/hat verisi içermiyor)
- [BirGün — Manisa'da büyük dönüşüm devam ediyor](https://www.birgun.net/haber/manisada-buyuk-donusum-devam-ediyor-614802) (sayısal ulaşım verisi içermiyor)
- Proje kaynakları: `data/data_report.json`, `API_CONTRACT.md`, `sim/*.py`, `scripts/build_data.py`
