# ADR-0004: İsteğe bağlı PostgreSQL ve çok kopya çalışma

Durum: kabul edildi (ADR-0002'nin "PostgreSQL ikinci gerçekleme" notunu uygular; yol haritası madde 14).

Bağlam: SQLite tek yazarlıdır; Deployment tek kopya ve Recreate stratejisiyle çalışır. Kesinti süresini ve tek PVC bağımlılığını azaltmak için birden fazla kopya gerekir.

Karar
- `DATABASE_URL` (`postgresql://...`) tanımlıysa PostgreSQL, değilse `DATA_DIR/certrotate.db` (SQLite) kullanılır. Varsayılan SQLite'tır. `psycopg` (v3) yalnızca PostgreSQL seçilince içe aktarılır.
- `repo.py` arayüzü değişmedi. Lehçe farkları `infra/db.py` içindedir: `?` yer tutucusu PostgreSQL'de `%s` olur, `AUTOINCREMENT` yerine `BIGSERIAL`, `LIKE` yerine `ILIKE` (SQLite ile aynı büyük/küçük harf duyarsızlığı), WAL pragması yalnızca SQLite'ta. `ON CONFLICT` söz dizimi iki tarafta ortaktır; `INSERT OR IGNORE` yerine `ON CONFLICT DO NOTHING` kullanılır.
- Şema `schema_migrations` tablosuyla sürümlenir (`MIGRATIONS` listesi). PostgreSQL'de kopyalar aynı anda açılırsa göçler bir advisory lock ile sıraya girer.
- İşlemler: SQLite'ta `BEGIN IMMEDIATE`. PostgreSQL'de `BEGIN` ve isimli `pg_advisory_xact_lock` (denetim zinciri için `audit`, durum ve istek güncellemeleri için kayıt başına anahtar). Böylece iki kopya aynı anda denetim kaydı yazsa da hash zinciri bozulmaz ve oku-değiştir-yaz güncellemeleri kaybolmaz.
- Koordinasyon (yalnızca PostgreSQL'de etkin): `leases` tablosu.
  - Zamanlayıcı lideri: `scheduler-leader` kiralaması 30 sn TTL ile, TTL/3 aralıkla yenilenir. Yalnızca lider arka plan işlerini (engine tick, bildirim taraması, denetim aktarımı, aylık rapor) çalıştırır. Lider ölürse TTL sonunda başka kopya devralır.
  - `discovery` işi her kopyada çalışır: envanter ve küme istemcileri kopyanın belleğindedir; bu kopyada küme ayarları da yeniden yüklenir.
  - İstek başına kiralama: `engine.advance` aynı isteği iki kopyanın birlikte sürmesini engeller (TTL 600 sn; çöken kopyanın isteği en geç bu sürede devralınır).
  - `create_request` ve `decide` için `pg_advisory_lock` ile kopyalar arası kilit.
- SQLite modunda hiçbiri devreye girmez: süreç içi kilitler yeterlidir ve davranış önceki sürümle aynıdır.

Sonuçlar ve kalan varsayımlar
- Kiralamalar duvar saatine dayanır; kopyalar arasında saniyeler mertebesinde sapma tolere edilir, TTL'lerden büyük sapma çift liderliğe yol açabilir (NTP varsayılır).
- Giriş denemesi sınırlaması (`Throttle`) PostgreSQL'de `login_failures` tablosundadır ve kopyalar arasında geçerlidir (0.5.0). Kopya başına bellek durumu: metrik sayaçları kopya başınadır (Prometheus her kopyayı ayrı kazır, `sum` alın). Manuel "şimdi çalıştır" isteği isteği alan kopyada çalışır.
- Kopya başına keşif sonucu zamanla ayrışabilir (her kopya kendi döngüsünde okur).
- Uygulama bağlantısı tek, kilitli bir bağlantıdır (havuz yok); PostgreSQL bağlantı kopması sırasındaki işlem başarısız olur, sonraki çağrı yeniden bağlanır.
- `CERTROTATE_SECRET_KEY` tüm kopyalarda aynı olmalıdır (Helm bunu Secret'tan verir).
- SQLite'tan PostgreSQL'e veri aktarımı `python -m app.tools.migrate` ile yapılır (bkz. docs/operations.md).
- PostgreSQL'in kendi yüksek erişilebilirliği (replikasyon, yedek) bu projenin kapsamı dışındadır.

Ek (0.5.0): ağ bölünmesi ve kiralama kuralları

İki kopya ve gerçek PostgreSQL 16 ile `docker pause` (sunucu donar, bağlantılar asılı kalır) ve `docker network disconnect` (bağlantı reddedilir) denendi; veritabanı 45 sn erişilemez kaldı (zamanlayıcı kiralaması 30 sn, istek kiralaması denemede 15 ve 120 sn). Betik: `test/e2e/failover/partition.py`. Bulgular ve değişiklikler:
- Eski davranış: istek kiralaması bir kez alınıyor, işlem sürerken yenilenmiyordu (TTL 600 sn, ama operatör beklemesi 25 dk sürebilir) ve yazmadan önce kontrol edilmiyordu. Kiralama dolunca başka kopya aynı isteği paralel sürebilirdi.
- Çözüm (fencing): `_Lease` kiralamayı işlem sürerken TTL/3 aralıkla yeniler; `held()` yalnızca yerel saate dayanır, yani son başarılı yenilemeden TTL sonra düşer (veritabanına ulaşılamasa bile). `Engine._fence()` her faz adımından önce, CA'ya göndermeden, sertifika yazmadan ve geri almadan önce çağrılır; kiralama kaybedilmişse `LeaseLost` ile yan etkisiz durur ve isteği yeni sahibine bırakır. Zamanlayıcı liderliği de aynı ilkeyle kiralama süresi dolunca yerelde düşer (kalp atışı iş parçacığı asılı bir sorguda beklerken eski lider işi çalıştırmaz).
- Kontrol-sonra-yaz penceresi tamamen kapanmaz (kontrol ile yazma arasında milisaniyeler); bu yüzden adımlar idempotent kalır: sertifika yazımı önce sunulan seriyi karşılaştırır.
- CA'ya gönderme tek geri alınamaz yan etkidir. İlk denemede `disconnect` senaryosunda CA'ya iki kez istek gitti: CA yanıt verdi, sonuç veritabanına yazılamadı, kiralama dolunca diğer kopya yeniden gönderdi. Düzeltme: göndermeden önce yazılan `submit_started` işareti; CA yanıtından sonraki durum yazımı kiralama sürdükçe yeniden denenir (`_persist`); işaret kalmış ve yanıt kaydedilmemişse talep yeniden gönderilmez, `issuer.submit_unknown` ile `Failed` olur (operatör CA'da bekleyen talebe bakıp yeniden dener). Yani CA çağrısı sırasında veritabanını kaybetmek en kötü durumda yinelenen CA isteği yerine açık bir hata üretir.
- Sonuç (4 çalıştırma: pause ve disconnect x istek kiralaması 15 ve 120 sn): her birinde CA tek kez çağrıldı, Route en fazla bir kez yazıldı, denetim zinciri doğrulandı, iki kopya da veritabanına yeniden bağlandı, tek zamanlayıcı lideri vardı. `pause` senaryosunda talep `Active` oldu (sorgular çözülünce kaldığı yerden devam etti); `disconnect` senaryosunda CA çağrısı sırasında bağlantı koptuğu için talep `issuer.submit_unknown` ile `Failed` oldu (güvenli sonuç, elle yeniden deneme gerekir).
- Denenmeyenler: uzun süreli (dakikalar) kopmada Route yazımı sırasında kesinti; kopya sayısı 2'den fazla; gerçek bir CA (CA tarafı sahte); PostgreSQL'in kendi failover'ı (replikasyon). Bağlantı havuzu olmadığı için asılı bir sorgu (pause) o kopyanın bağlantısını bekletir; istemci tarafı sorgu zaman aşımı yoktur.
