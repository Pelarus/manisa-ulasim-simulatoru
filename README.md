# Manisa Toplu Taşıma Simülatörü

Uygulama MANULAŞ'ın [otobüs hatları listesindeki](https://www.manulas.com.tr/RouteList?pageSize=50&page=1) hat adlarını, sıralı duraklarını ve yayımlandığında yol çizgilerini varsayılan ağ olarak kullanır. Veriler `data/lines.json` ve `data/stops.json` içinde yerel olarak saklanır; uygulamanın açılması için MANULAŞ sitesine canlı bağlantı gerekmez. Harita döşemeleri ve Leaflet/Chart.js dosyaları için internet gerekir.

## Çalıştırma

Python ortamında `flask` ve `openpyxl` paketlerini kurup `python app.py` çalıştırın. Windows için `baslat.bat` da kullanılabilir. Adres: <http://127.0.0.1:5000>.

## MANULAŞ verisini yenileme

Node.js 18 veya üzeriyle `node scripts/import_manulas.js` çalıştırın. Betik 7 liste sayfasını ve her hattın detay sayfasını okuyarak hat/durak dosyalarını, `data/manulas_import.json` ve `data/data_report.json` içindeki aktarım özetini yeniler. Hata veya eksik liste durumunda varsayılan dosyaların üzerine yazmaz.
Aktarımdan sonra açık tarayıcı sayfasını yenileyin. Eski sürümde başlatılmış bir Flask sunucusu varsa sunucuyu da yeniden başlatın; eski süreç belleğindeki durakları kullanıyor olabilir.

Aktarımdan sonra sırasıyla `python scripts/fix_directions.py`, `python scripts/import_schedules.py` (MANULAŞ "Saatler" sekmesinden hafta içi kalkışları çeker; `--offline` kayıtlı `data/manulas_schedules.json` dosyasını kullanır) ve `python scripts/check_directions.py` çalıştırın. Sefer saatleri yön ayrımsız yayımlandığından listenin iki yönü birlikte içerdiği varsayılır; filo yayımlanmadığı için model çevrim süresinden türetilir (her hattın `schedule` alanında). `fix_directions.py` ardışık tekrar eden durakları ve güzergâhtan 8 km+ sapan "spike" durakları temizler (özgün liste `directions_original` ve `data_fixes` alanlarında kalır), OSM `route=bus` ilişkileriyle doğrulanabilen hatlara dönüş yönünü (`directions.D`) ve yol çizgisini ekler. Doğrulanamayan dönüş adaylarını (ters ikiz hat, G'nin ters sırası) `directions_inferred` alanına yazar. Betikteki `APPLY_DECISIONS = True` (2026-10-16 kullanıcı kararı) bu adayları `directions.D`'ye taşır, ikiz çiftleri tek hatta birleştirir ve `SCOPE_DISTRICTS` dışındaki hatları pasifler; `False` yapılırsa yalnızca doğrulanmış veri kalır. Her yönün kaynağı `directions_source` alanındadır (`verified` / `inferred_twin` / `inferred_reverse` / `unverified` / `not_applicable`). Ayrıntı `data/direction_fixes.json`, kontrol tablosu `data/direction_check.json` dosyasındadır.

Kaynak sayfada yalnızca bir yönün sıralı durakları yayımlanıyor; dönüş yönü varsayılmıyor. Yeterli durak bilgisi olmayan hatlar listede tutulur ama simülasyonda pasiftir. Yol çizgisi olmayan hatlar haritada duraklar arasına düz çizgiyle bağlanır. Filo, kapasite, hizmet saatleri, sefer aralıkları ve yolcu talebi gerçek MANULAŞ işletme verisi olarak doğrulanmamıştır; simülasyon varsayımlarıdır.
