# Manisa Toplu Taşıma Simülatörü

Uygulama MANULAŞ'ın [otobüs hatları listesindeki](https://www.manulas.com.tr/RouteList?pageSize=50&page=1) hat adlarını, sıralı duraklarını ve yayımlandığında yol çizgilerini varsayılan ağ olarak kullanır. Veriler `data/lines.json` ve `data/stops.json` içinde yerel olarak saklanır; uygulamanın açılması için MANULAŞ sitesine canlı bağlantı gerekmez. Harita döşemeleri ve Leaflet/Chart.js dosyaları için internet gerekir.

## Çalıştırma

Python ortamında `flask` ve `openpyxl` paketlerini kurup `python app.py` çalıştırın. Windows için `baslat.bat` da kullanılabilir. Adres: <http://127.0.0.1:5000>.

## MANULAŞ verisini yenileme

Node.js 18 veya üzeriyle `node scripts/import_manulas.js` çalıştırın. Betik 7 liste sayfasını ve her hattın detay sayfasını okuyarak hat/durak dosyalarını, `data/manulas_import.json` ve `data/data_report.json` içindeki aktarım özetini yeniler. Hata veya eksik liste durumunda varsayılan dosyaların üzerine yazmaz.
Aktarımdan sonra açık tarayıcı sayfasını yenileyin. Eski sürümde başlatılmış bir Flask sunucusu varsa sunucuyu da yeniden başlatın; eski süreç belleğindeki durakları kullanıyor olabilir.

Kaynak sayfada yalnızca bir yönün sıralı durakları yayımlanıyor; dönüş yönü varsayılmıyor. Yeterli durak bilgisi olmayan hatlar listede tutulur ama simülasyonda pasiftir. Yol çizgisi olmayan hatlar haritada duraklar arasına düz çizgiyle bağlanır. Filo, kapasite, hizmet saatleri, sefer aralıkları ve yolcu talebi gerçek MANULAŞ işletme verisi olarak doğrulanmamıştır; simülasyon varsayımlarıdır.
