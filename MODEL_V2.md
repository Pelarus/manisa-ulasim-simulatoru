# Manisa Toplu Taşıma Simülatörü — model 2

## Çalıştırma

Python ve mevcut Flask bağımlılığıyla `python app.py` çalışır. Yeni bağımlılık eklenmedi. Bu geliştirmede önceki çalışan örneğe müdahale etmemek için güncel uygulama ayrıca **http://127.0.0.1:5001** üzerinde başlatıldı. Yeniden başlatma için `python -c "from app import app; app.run(host='127.0.0.1', port=5001)"` kullanılabilir. Sadece yerel bilgisayara dinler.

## Veri koruma ve geçiş

Değişiklik öncesi `backups/before-model-v2-20261013-023009/` içine tüm `data`, `sim`, `static` ve `app.py` kopyalandı. `sha256.json` veri dosyalarının özetlerini içerir. Geri almak için sunucu kapalıyken bu klasördeki `data`, `sim`, `static` içeriği ve `app.py` aynı konumlara kopyalanabilir. Önce mevcut çalışmanın ayrıca yedeği alınmalıdır. Yeni eklenen model dosyalarını silmek gerekmez; eski kod bunları kullanmaz.

`lines.json`, `stops.json`, `manulas_import.json`, `data_report.json` değiştirilmedi. 309 hat, 2.357 durak, adlar, yön dizileri, tekrar ziyaretler ve kaynak URL'leri korunur. 10 hat iki duraktan az olduğu için simülasyona girmez. Kaydedilmiş eski `{name, lines}` senaryoları açılır; eksik parametreler model 2 varsayılanlarıyla tamamlanır. Yeniden kaydetme `{schema_version:2, name, lines, params}` biçimindedir. Otomatik durak kimliği dönüştürme yapılmaz; eski ve mevcut ağla uyuşmayan kimlikler açık hatayla reddedilir. Geometrisi olmayan eski senaryolar yedek mesafeyle çalışır. **Aynı senaryo dosyasının eski motorla aynı sonuç vermesi beklenmez; model değişti.**

Hat düzenleyici ve optimizasyon kaynak/geometri alanlarını korur. Otomatik ters durak dizisi oluşturma kapatıldı. Kullanıcı doğrulanmış dönüş durağı sırasını elle ekleyebilir.

## Hesaplama tanımları

- İniş → araçtaki yolcu listesi ve doluluk güncelleme → biniş sırası uygulanır. Her durak olayında `0 ≤ doluluk = araçtaki kişi sayısı ≤ kapasite` denetlenir. Yalnızca hedef durağın bulunduğu sonraki ziyaret için biniş yapılır.
- `denied_events`: dolu uygun araçta her binememe bir olaydır. `denied_unique_passengers`: en az bir olay yaşayan farklı yolcu kimliği sayısıdır. Aynı kişi iki aracı kaçırırsa 2 olay / 1 kişi. Eski `left_behind` alanı olay sayısının uyumluluk takma adıdır. Duraklardaki benzersiz sayılar toplanarak ağ benzersizi elde edilmez.
- Kuyruk zirvesi örnekleme anlarından değil, her varış/transfer/biniş/vazgeçme olayından hesaplanır. Bitiş kuyruğu ayrıca verilir. Aktarma yürüyüşü için kuş uçuşu mesafe / 80 m/dk varsayılır. Aynı adlı uzak duraklar ücretsiz aktarma sayılmaz.
- Toplam yolculuk = tamamlanan + erişim/rota bulunamayan + vazgeçen + bitişte araçta + bitişte bekleyen + aktarma yürüyüşünde. Biniş − iniş = bitişte araçtaki kişi. Her durakta kuyruğa giriş = biniş + vazgeçme + bitiş kuyruğu. Araç sayısı ve planlanan/gerçekleşen kalkış sayıları da denetlenir.
- Bekleme ortalaması/P90 **biniş başına** ve yalnızca binenler içindir. Toplam bekleme, tamamlanan bekleme bacaklarını, vazgeçenlerin bekleme sınırını ve bitişte bekleyenlerin o ana kadarki beklemesini içerir. Yürüme dahil değildir. Yolculuklar 06:00–23:30 üretilir; motor ertesi gün 01:00'da kesilir. Hâlâ araçtakiler tamamlanmış sayılmaz.
- Sefer araç-km, yolculu seferde yapılan mesafedir; seferde boş koltukla yapılan kısımlar dahildir. Boş dönüş/depo konumlandırması hariçtir; kesim anında segmentin yalnızca yapılan kısmı sayılır. Ortalama doluluk, seferlerin duraklar arası segmentlerine eşit ağırlık verir; zaman/mesafe ağırlıklı saha doluluk ölçümü değildir.

## Talep modeli

`data/model_assumptions.json` tüm varsayımları, `data/demand_context.json` OSM'den türetilen çevre özelliklerini, `data/model_sources.json` kaynak ve kapsam bilgisini tutar. Arayüzün Simülasyon sekmesindeki gelişmiş talep alanı bu varsayımları senaryoya özel düzenler; senaryo kaydıyla saklar. Eski `weight_gen`, `weight_att`, isimden türetilmiş etiketler kaynak dosyasında korunur, yeni modelde talep kanıtı olarak kullanılmaz.

Önce merkez / ilçe içi / ilçeler arası pazar, sonra pazara özgü saat, üretim durağı ve mesafeyle azalan çekim durağı seçilir. Varsayılan paylar %55 / %30 / %15 **kalibre edilmemiş senaryo paylarıdır**. Merkez, Şehzadeler ve Yunusemreyi birleştirir. İlçeler yaklaşık ilçe merkezine en yakın noktayla sınıflanır; bu yöntem idari sınır eşlemesi değildir. `district_centers` veya `stop_overrides[id].district` değiştirilebilir.

Her pazar için hafta içi/hafta sonu × okul/tatil olmak üzere 18 saatlik dört ayrı profil vardır. Sabah konut/nüfus üretimi, akşam tesislerden konuta dönüş, diğer saatlerde karışım kullanılır. Varış ağırlığı `çekim × exp(-mesafe / pazarın mesafe ölçeği)` biçimindedir. Ulaşılamayan varışları yeniden çekerek talebi gizlemek yerine erişim/rota bulunamayan olarak raporlar. Günlük talep toplamı korunur.

Çevre özellikleri, yedi mevcut OSM XML kesitindeki `amenity`, `building`, `landuse`, `shop` etiketlerinden üretilir; aynı OSM kimliği kesitler arasında tekilleştirilir. Noktalar ve yol/poligon köşe ortalamaları 600 m yarıçapla eşlenir. Poligon alanı, tesis kapasitesi ve öğrenci/çalışan/yatak sayısı yoktur. Farklı OSM kimlikleri aynı tesisi temsil edebilir. Yeniden üretim: `python scripts/build_context.py`. Kaynak XML'leri veya durakları değiştirmez.

Nüfus alanları şu anda `null`; 1 sayısı kişi sayısı değil, açıkça tanımlı eksik-veri ağırlığıdır. Nüfus girildiğinde `population / population_per_weight` üretim ağırlığına katılır; `population_source` zorunludur. Varsayımsal nüfus girilirse kaynak alanına `varsayım` yazılmalıdır. Konut nesne sayısı ve diğer tesis sayıları ayrı düzenlenebilir katsayılarla ağırlıklandırılır; bu ağırlıklar ölçülmüş yolcu değildir.

## Mesafe ve seyahat süresi

Duraklar kaynak yol çizgisinin segmentlerine izdüşürülür. Dinamik programlama, bütün durak dizisinde ilerleyen ve toplam izdüşüm hatasını azaltan eşlemeyi seçer. Tekrarlanan durağa tekrar gidildiğinde çizgi üzerinde ilerleme zorunludur; döngü uzunluğu korunur. 150 m varsayılan tolerans içinde sıralı eşleme yapılamazsa tüm yön yedek yönteme geçer ve gerekçe sonuçta gösterilir. Kaynak çizgi ters çevrilerek yeni dönüş hattı üretilmez.

Yol çizgisine eşleşen mesafeye 1,35 çarpanı **tekrar uygulanmaz**. Yedek yöntem kuş uçuşu × 1,35'tir. Beş dönem hızı, taban durak beklemesi, biniş/iniş başına saniye, tolerans ve yedek çarpan düzenlenebilir. Hız ve bekleme gerçek trafik ölçümü değildir. Çevrim hesabı taban durak beklemesi ve boş konumlandırmayı içerir; yolcuya bağlı bekleme simülasyonda hesaplanır. Araç harita animasyonu duraklar arasında doğrusal gösterimdir.

## Belirsizlik ve tekrarlanabilirlik

Talep çarpanı düşük/orta/yüksek = 0,7 / 1 / 1,3; hız = 0,8 / 1 / 1,2; sefer aralığı = 0,8 / 1 / 1,25. Bunlar düzenlenebilir stres varsayımlarıdır. Birleşik düşük baskı düşük talep/yüksek hız/kısa aralık; yüksek baskı yüksek talep/düşük hız/uzun aralıktır. Orta ve kullanıcının seçtiği kombinasyon da aralığa dahildir. Aynı kombinasyonun gereksiz ikinci çalıştırması atlanır.

Sabit `seed` ile tekrar üretilebilir; farklı talep büyüklüğü yolcu kümesini değiştirir. Min–maksimum **senaryo aralığıdır**, olasılık kapsamı veya istatistiksel güven aralığı değildir. Bilinen doğruluk yüzdesi yoktur. Çalıştırma kimliği ve çalışma süresi doğal olarak değişir; hesaplama sonuçları tekrarlanır.

## Saha gözlemi

`data/observation_template.csv` veya arayüzün Saha sekmesindeki indirme bağlantısı kullanılabilir. UTF-8 ve virgül ayırıcı. Sütunlar: `durak_id,tarih,saat,aralik_dk,bekleyen,binen,inen,binemeyen,bekleme_dk,kullanim`.

Gözlemler kişisel veri içermez. CSV'de sayımlar tüm hatlar için durak toplamıdır. Bekleyen, aralık başlangıcındaki olaylardan hemen önceki kuyruk; diğer sayımlar başlangıç dahil/bitiş hariç aralıkta toplamdır. Binemeyen benzersiz kişi değil olay sayısıdır. Bekleme, o aralıkta binenlerin ortalama bekleme dakikasıdır. Boş ölçüm eksik kabul edilir, sıfıra dönüştürülmez. Modelde biniş yoksa bekleme hatası hesaplanmaz.

Simülasyon tarihi ve gün türü seçilip çalıştırılır, ardından CSV içe alınır. Yalnız aynı durak/tarih/zaman aralığı karşılaştırılır; farklı tarihler atlanır ve sayısı bildirilir. Çok günlük dosya için ilgili günün simülasyonu ayrı çalıştırılmalıdır. Mutlak hata ve ortalama mutlak hata, kişi/olay sayıları ve dakika olarak verilir. Yüzde doğruluk üretilmez.

`kullanim` = `kalibrasyon` veya `dogrulama`. Aynı tarihin iki grupta kullanımı hem tek CSV içinde hem farklı içe aktarımlar arasında engellenir (`data/observation_days.json`). Gün grupları, modeli ayarlamadan önce ayrılmalı; doğrulama günlerine bakarak ayar yapmak test sızıntısıdır. Yazılım dışarıda yapılan manuel ayarlamaları denetleyemez. Yanlış kayıt düzeltmesi için bu dosya yedeklenip incelenebilir; doğrulama sonuçları artık bağımsız değilse yeni doğrulama günü seçilmelidir. Gözlem yükleme **otomatik parametre kalibrasyonu yapmaz**. Sonuçlar bellekte son üç çalıştırma boyunca tutulur; sunucu yeniden başladığında yeniden simülasyon gerekir.

## Kontroller

`python -m unittest discover -s tests -v` hesap, geometri, talep, veri koruma, API ve gözlem testlerini çalıştırır. `python scripts/verify_api.py` 309 hatla 100 ve 40.000 yolculuk testini API üzerinden yürütüp `data/verification_*.json` dosyalarına süre, sonuç özeti, tutarlılık ve SHA-256 kaydeder. `--small-only --label repeat` ayrı süreçte tekrar kontrolü içindir. SHA-256 sayımların, olayların, araçların ve durak sonuçlarının kararlılığını kontrol eder; gerçek dünya doğruluğunu göstermez.

Kaynak ayrıntıları ve erişim eksikleri: `data/model_sources.json`; son çalışma özeti: `VERIFICATION_REPORT.md`. Önceki `PROJE_RAPORU.md` tarihi inceleme olarak korunmuştur.
