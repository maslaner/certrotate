# Değişiklik günlüğü

## 0.6.1

Rol tazeliği ve oturum iptali
- Dizin eşitlemesi: `directory-resync` zamanlayıcı işi (yalnızca lider kopya, `LDAP_RESYNC_INTERVAL` sn, varsayılan 900, 0 = kapalı) devre dışı olmayan her `ldap` kaynaklı kullanıcıyı girişteki servis hesabı, kullanıcı filtresi ve grup işleme ile dizinden yeniden okur; `users` satırı (roller, gruplar, ad, e-posta, DN) güncellenir. `sid`'li LDAP/OIDC oturumları her istekte rolü `users` satırından alır: düşürme yeniden giriş beklemeden geçerli olur. İzinli role eşlenmeyen ya da dizinden kaybolan kullanıcının rolleri boşaltılır, oturumları iptal edilir, API belirteçleri `auth.token_owner_denied` verir. Dizine ulaşılamazsa hiçbir şey değişmez (kesinti başına bir günlük satırı ve bir denetim kaydı); en az 5 bilinen kullanıcıdan hiçbiri bulunamazsa iş durur (`users.resync_aborted`). Her değişiklik denetlenir (`users.resync_changed|denied|failed|aborted`, `users.resync`). OIDC kullanıcılarının rolleri yalnızca girişte yenilenir (belgelendi). Yönetici için `POST /api/admin/users/resync` (sayıları döner). Yeni kod: `auth.roles_revoked`, `users.resync_busy`, `users.resync_aborted`. Ayrıntı: docs/security.md 4.7, docs/operations.md.
- `sid`'siz (eski) JWT'ler iptal edilebilir: kullanıcı satırında `tokens_valid_after`; "her yerden çıkış", yönetici oturum iptali, TOTP sıfırlama, devre dışı bırakma ve eşitlemede yetki kaybı damgayı ayarlar, `iat` damgadan küçük ya da eşit `sid`'siz JWT 401 `auth.session_revoked` alır. Güvenlik ayarlarına `reject_legacy_tokens` (varsayılan `false`, yalnızca API) eklendi: açıksa `sid`'siz her oturum JWT'si 401 `auth.legacy_token_rejected`. `users` tablosuna sütun eski veritabanlarında kendiliğinden eklenir.
- OIDC çıkışı (RP-initiated logout): sağlayıcı `end_session_endpoint` bildiriyorsa ID token şifreli saklanır ve `POST /api/auth/logout` yanıtında `logout_url` döner (`id_token_hint`, `client_id`, `post_logout_redirect_uri` = uygulama kökü). Bildirmiyorsa davranış aynıdır. Yalnızca sahte sağlayıcıyla sınandı.

Dayanıklılık
- Her dış HTTP çağrısı için duvar saati sınırı (bağlantı + okuma zaman aşımı): bekçi soketi kapatır, slow-loris ile bayt damlatan CA bir çalışan iş parçacığını artık sonsuza dek tutamaz. TLS doğrulama el sıkışması, SMTP diyaloğu ve OIDC sağlayıcı çağrıları da sınırlıdır. LDAP, Kubernetes istemcisi, S3 ve DNS çözümlemesi için toplam süre sınırı yoktur (belgelendi). Yerel yavaş sunucuyla sınandı.

Dışa aktarma, PostgreSQL, API
- XLSX: `openpyxl==3.1.5` bağımlılığa eklendi; metinler metin hücresi + `quotePrefix` olarak saklanır (formül yok, veriye `'` eklenmez), Excel'in taşıyamadığı denetim karakterleri atılır, uzun metin kesilir, ilk satır başlık ve dondurulmuş. `GET /api/inventory/export/options` yanıtına `xlsx_available`. Dosya `openpyxl` ile geri okunarak sınandı.
- PostgreSQL: tüm uygulama testleri `CERTROTATE_TEST_DATABASE_URL` ile postgres:16'ya karşı çalıştırılabilir. Bulunan hata: `users.is_disabled` PostgreSQL'in kabul etmediği bir NUL yer tutucusu gönderiyordu, bu yüzden PostgreSQL'de kimliği doğrulanmış her istek 500 veriyordu; düzeltildi. `users` tablosunun sütun ekleme göçü PostgreSQL'de (`ADD COLUMN IF NOT EXISTS`) de denendi.
- Liste uç noktaları: `X-Total-Count` her JSON dizisi ve `{items,total}` sayfasında bulunur (ara katman), `GET /api/audit` ve `GET /api/requests` için gerçek toplam ve `offset`. CORS bu başlığı açığa çıkarır.
- Her API hatası kararlı `code` taşır: yönlendirici düzeyindeki hatalar (`common.not_found`, `common.method_not_allowed` ...) ve beklenmeyen 500 (`common.internal_error`, ayrıntı sızdırmaz) dahil. Tam liste ve yeni kodlar: docs/api-error-codes.md (testle kaynakla eşleşmesi denetlenir).
- Helm chart, `deploy/openshift.yaml` ve OLM paketi: 0.5/0.6 ortam değişkenleri birinci sınıf değerler oldu (`config.*`, `audit.*`, `backup.*`, `tls.*`, `ldap.*`, `secret.ldapBindPassword`, ServiceMonitor TLS), `LDAP_RESYNC_INTERVAL` dahil; tablo docs/operations.md "0.6.1 ile gelen ayarlar". `helm lint` ve `helm template` yeni CI değerleriyle (`hardening-values.yaml`, `sqlite-backup-values.yaml`) geçer.
- Sürüm 0.6.1 (`backend/app/__init__.py`, chart, `deploy/openshift.yaml`, paket).
- Testler: `backend/tests/test_resync.py`, `test_oidc_logout.py`, `test_deadline.py`, `test_xlsx.py`, `test_api_contract.py`.

## Unreleased / 0.6.1 – arayüz

Arayüz (0.6.1)
- Yardım sayfası (`#/help`): yenileme aşamaları, durum eşikleri, sözlük, kısayollar. Kullanıcı menüsünden, Ctrl+K'dan ve `g y` ile açılır.
- Klavye: `/` arama, `?` kısayol listesi, `g` + `d/c/h/r/a/p/u/y` sayfa geçişi (yazı alanında ve pencere açıkken devre dışı).
- Pano'da gerçek duruma göre ilk kurulum listesi (küme, veren CA, politika).
- "Sistem dışı" süzgeci komut paletine (arama isteğine `scope` gider) ve Sağlık sayfasına (`sys` adres parametresi) eklendi; seçim hatırlanır.
- Sunucuya ulaşılamadığında "Sunucuya ulaşılamıyor" bandı ve Yeniden dene; Ayarlar'da kaydedilmemiş değişiklik uyarısı; Sertifikalar'da kaldırılabilir süzgeç çipleri.
- Düzeltmeler: 1280-1439 px genişlikte üst çubuğun taşıması (kullanıcı menüsü dışarıda kalıyordu), Sağlık tablolarında kırpılan sütunlar, telefonda süzgeç alanlarının boşluk bırakması, Pano günlük grafiğinde üst üste binen etiketler, politika içe aktarma dosya seçicisi, Sertifikalar tablosu sütun yoğunluğu. Yükleme iskeleti gradyansız.
- Testler: `tests/ui/test_polish.py`, `tests/ui/test_i18n.py` içinde metin denetimi (ünlem, emoji, pazarlama sözcükleri, gradyan/parıltı yok). UI testleri artık `timezone_id=UTC` ile çalışır (gece yarısına yakın saatlerde yerel saat dilimi takvim testlerini bozuyordu). Ayrıntı: docs/ui-review-0.6.1.md.

## 0.6.0

Sistem ve sistem dışı sertifikalar
- Her keşif kaydı `system` (true/false) ve `system_reason` (`namespace`, `platform`, `override`, `override_user`) taşır. Sistem sayılanlar: ad alanı yapılandırılabilir listeye uyanlar (varsayılan `openshift`, `openshift-*`, `kube-*`), platform kayıtları (APIServer `namedCertificates`, Ingress `componentRoutes`, registry, IngressController varsayılan sertifikası, güven paketi) ve `certrotate.io/system: "true"` etiketi/ek açıklaması taşıyanlar; `"false"` değeri nesneyi sistem dışı yapar (nesnedeki değer ad alanındakinden önceliklidir). Sınıflandırma okuma anında yapılır, liste değişince yeniden tarama gerekmez.
- `SYSTEM_NAMESPACE_PREFIXES` (ortam değişkeni, virgülle) ve Ayarlar > Sistem sertifikaları (yönetici): doğrulama (küçük harf, rakam, `-`, `*`, `?`; en çok 50 girdi), kaydetmeden önce kaç sertifikanın sistem/sistem dışı olacağını gösteren canlı önizleme (`GET/PUT /api/settings/classification`, `POST /api/settings/classification/preview`), denetim kaydı.
- API: `scope=user|system|all` (varsayılan `all`; geçersiz değer 422) `GET /api/certificates` (diğer süzgeçler ve `X-Total-Count` ile birlikte), `/api/dashboard` (yanıtta `scope_counts`), `/api/policies` (`covered_system`), `/api/policies/preview` (`scope_counts`), `/api/schedule`, `/api/reports/inventory.csv`, `/api/reports/summary.pdf`, `/api/calendar`, `/api/calendar.ics`, `/api/search` ve `/api/findings` üzerinde.
- Arayüz: tek yerden (`scopeFilter`, ui.js) gelen düğme benzeri "Sistem dışı (n)" süzgeci (`aria-pressed`, klavyeyle açılır, telefonda 44 px); Sertifikalar ve Pano'da üç durumlu (Tümü / Sistem dışı / Sistem), yenileme sihirbazı sertifika seçicisi, yenileme kuyruğu adayları, politika düzenleyici önizlemesi ve takvim/zamanlamada tek düğme. Seçim tarayıcıda hatırlanır ve adres satırında `sys=user|system` olarak bulunur (varsayılan: Tümü). Listelerde ve sertifika sayfasında "Sistem" rozeti, nedeni fare ucunda ve ekran okuyucuya okunur.
- Demo verisine `openshift-monitoring`, `kube-system` ve `certrotate.io/system: "false"` ile sistem dışına çekilmiş bir `openshift-gitops` sertifikası eklendi. Testler: `backend/tests/test_classification.py`, `tests/ui/test_scope.py`.

Kullanıcılar bölümü ve API belirteçleri
- Yeni üst menü öğesi **Kullanıcılar** (yalnızca yönetici; diğer roller menüde görmez, `/api/users*` 403 `auth.permission_required`). `users` tablosu ilk kullanımda oluşur (`CREATE TABLE IF NOT EXISTS`, sessions gibi) ve her girişte güncellenir: kaynak, roller, gruplar, e-posta (`mail`), ilk/son giriş, giriş sayısı, `disabled`. Sayfa: arama/süzgeç/sıralama/sayfalama, açık oturum sayısı, TOTP durumu, sonuçta oluşan rol, salt okunur "geçerli yetkiler" çekmecesi (rolü hangi grup verdi), telefonda kart düzeni.
- Dizin sekmesi (LDAP açıkken): `user_base` altında sayfalı gezinti ve arama (ad/uid/e-posta; metin tek parça kaçışlanır, 100 karakter sınırı, denetim karakteri reddedilir), en çok 2000 kayıt ve "daha fazla sonuç var" göstergesi, sayfa başına ≤200, her kişinin grup eşlemesinden alacağı rol, izinli grubu olmayanlar "Reddedilir", giriş yapıp yapmadığı. Henüz girmemiş kişi önceden devre dışı bırakılabilir.
- Devre dışı bırakma/etkinleştirme: giriş `403 auth.user_disabled`, açık oturumlar ve kullanıcının API belirteçleri iptal, her istekte denetim (eski `sid`'siz token dahil); küçük/büyük harf ve aynı LDAP DN'sine giden farklı yazımlar atlatamaz. Yerel kırılma camı yöneticisi (`users.break_glass`) ve etkin son yönetici (`users.last_admin`) devre dışı bırakılamaz. Tüm oturumları iptal et, TOTP sıfırla (`DELETE /api/users/{uid}/totp`), hepsi denetlenir (`users.*`). Giriş sırasında okunan `mail` ve OIDC `email` talebi kaydedilir.
- API belirteçleri: `Authorization: Bearer crt_<kimlik>_<gizli>` (oturum JWT'sinden ayrılır). Yönetici/operatör oluşturur, rol ≤ kendi rolü, son kullanma zorunlu ve ≤ 365 gün, isteğe bağlı CIDR izin listesi, kullanıcı başına ≤ 25 etkin; yalnızca tuzlu özet saklanır, düz metin bir kez gösterilir; `last_used_at`/`last_used_ip`; iptal; Profil sayfasında kendi listesi, Kullanıcılar > API belirteçleri'nde yönetici genel görünümü. Sahibin güncel rolü her istekte denetlenir, belirteç oturum/TOTP/belirteç yönetemez, hatalı denemeler adres başına sınırlanır (429), tüm olaylar ve belirteçle yapılan her değişiklik denetlenir. Ayrıntı: docs/security.md 4.5 ve 4.6, docs/kullanici-kilavuzu.md.
- Testler: `backend/tests/test_users.py`, gerçek OpenLDAP ile `backend/tests/test_users_ldap_real.py` (sayfalama, boyut sınırı, süzgeç enjeksiyonu girişimleri, izinli grubu olmayan kullanıcı), Playwright `tests/ui/test_users.py` ve `test_users_directory.py` (gerçek slapd).

Arama, takvim, kayıtlı görünümler, notlar ve etiketler
- Komut paleti: Ctrl/Cmd+K ve üst çubukta arama düğmesi. ARIA combobox/listbox, odak tuzağı, Esc, ok tuşları ve Enter; sonuçlar gruplu (sertifikalar, talepler, politikalar, vericiler, kümeler, sayfalar, eylemler) ve role göre süzülür; 180 ms bekleme, eski istekler iptal edilir; son seçimler `localStorage`'da (erişilemezse sessizce atlanır). `GET /api/search?q=&limit=` (en az 2 karakter, grup başına en çok 10, vericilerde gizli alan yok).
- Bitiş takvimi (`#/calendar`, Sertifikalar > Takvim sekmesi): ay/hafta/yıl, güne göre sayı ve aciliyet rengi, güne tıklayınca sertifika listesi; politika bakım pencereleri, dondurma aralıkları ve zamanı belli bekleyen yenilemeler üstüne bindirilir. Klavyeyle gezilen `role=grid`, telefonda gündem listesi. `GET /api/calendar` (gün/hafta/ay kovaları, saat dilimi, en çok 400 gün) ve `GET /api/calendar.ics` (RFC 5545: kaçışlama, 75 sekizlikte katlama, sabit UID; olay adlarındaki satır sonu enjeksiyonu testli). `certrotate.io/ignore` sertifikaları takvimde yoktur.
- Kayıtlı görünümler (`view` varlık türü): Sertifikalar, Yenilemeler ve Denetim sayfalarında adlandır, güncelle, yeniden adlandır, sil, varsayılan yap, bağlantı kopyala; yönetici herkesle paylaşabilir, paylaşılan görünümü yalnızca sahibi ya da yönetici değiştirir. `GET/POST /api/views`, `PUT/DELETE /api/views/{id}`, `POST /api/views-default`; süzgeç anahtarları sayfa başına beyaz listeyle doğrulanır; denetlenir.
- Sertifika notları, etiketleri ve sahip ataması (CertRotate veritabanında, kümeye yazılmaz): `GET /api/certificates/{uid}/annotations`, `PUT .../tags`, `POST/DELETE .../notes`, `PUT/DELETE .../owner-override`, `GET /api/tags`; yazma operatör ve üstü, okuma herkes. Sahip önceliği: kümedeki `certrotate.io/owner*` kazanır, atama boşlukları doldurur, `force` ile kümedekinin yerine geçer; etkin sahip envanter, Pano, süre bildirimleri ve yenileme sonucu bildirimlerine girer. Envanterde Etiketler sütunu ve `tag` süzgeci; `inventory.csv`'ye `owner_emails`, `owner_team`, `tags` sütunları. Notlar `textContent` ile gösterilir (XSS yükleri testli), denetim kaydına not metni yazılmaz.
- Testler: `backend/tests/test_annotations.py`, `backend/tests/test_search_views_calendar.py`, `tests/ui/test_features.py`.

Sertifika sağlığı, yenileme metrikleri, simülasyon, içe/dışa aktarma
- Sertifika sağlık bulguları (`domain/findings.py`, saf fonksiyonlar): zayıf RSA/EC anahtarı, SHA-1/MD5 imza, serverAuth EKU eksikliği, joker karakter, kendinden imzalı, SAN'sız (yalnızca CN), Route/Ingress ana makinesi ile SAN uyuşmazlığı, sırasız veya eksik zincir, herkese açık görünen verenlerde 398 günü aşan geçerlilik (bilgi), süre dolumu/dolmak üzere, anahtar kullanımı sorunları. Her bulgu `code`, `severity` (critical/high/medium/low/info), `params` taşır; çözüm metni arayüzde TR/EN koddan çevrilir. Keşifte hesaplanır ve kayıtta `findings` olarak durur. `GET /api/findings` (süzgeçler: severity, code, cluster, namespace, kind, q), `GET /api/certificates/{uid}/findings`, panoda `findings` özeti.
- Arayüz: Sağlık sayfası (`#/health`, önem derecesine göre gruplu, süzgeçli), Sertifikalar'da Bulgular sütunu ve süzgeci, sertifika sayfasında Genel bakış/Bulgular sekmeleri, panoda Sertifika sağlığı kartı.
- Yenileme metrikleri: `GET /api/metrics/renewals` (30 ve 90 gün; genel, verene, kümeye, politikaya göre başarı ve geri alma oranı, üretim ve etkinleşme süresi medyan/p95, başarısızlıktan sonraki ortalama düzelme süresi, elle geri almalar). Panoda "Yenileme operasyonları" bölümü. Prometheus: `certrotate_renewal_success_ratio`, `_rollback_ratio`, `certrotate_renewals_finished`, `_time_to_issue_seconds`, `_time_to_active_seconds` (quantile 0.5/0.95), `_mttr_seconds`.
- Politika simülasyonu: `POST /api/policies/simulate` (kayıtlı politika, kaydedilmemiş taslak veya tümü; 1-365 gün). Yan etkisi yoktur, kümeye bağlanmaz. Hangi sertifikanın ne zaman talep açacağı, bakım penceresi (saat dilimi) ve dondurma dönemleriyle ne zaman uygulanacağı, onay gereği, mod, kapsanmayanlar, birden çok politikaya uyanlar (öncelik gölgelemesi), eşit öncelik ve verensiz çakışmaları, uygulanamadan dolacak sertifikalar. Motor gibi yalnızca etkin Otomatik/Deneme politikaları kendiliğinden işler. Arayüz: politika düzenleyicide "Simüle et" (kaydedilmemiş form dahil), politika listesinde "Tümünü simüle et".
- Politika dışa/içe aktarma: `GET /api/policies/export?format=yaml|json&ids=` (verenler adıyla, sır ve iç kimlik yok), `POST /api/policies/import` (yalnızca yönetici; varsayılan deneme çalıştırması, politika başına create/update/unchanged/skip/invalid ve alan farkı, `on_conflict=skip|update|rename` ada göre, bir tanesi geçersizse hiçbir şey yazılmaz, `policy.imported`/`policy.import`/`policy.exported` denetim kayıtları). YAML `safe_load`, 1 MB ve 500 politika sınırı.
- Envanter dışa aktarma: `GET /api/inventory/export` (csv, json; openpyxl kuruluysa xlsx), seçilen sütunlar, q/status/namespace/kind/cluster/owner/tag/scope ve sayfanın ek süzgeçleri, akışlı CSV/JSON, `=`, `+`, `-`, `@`, sekme ve CR ile başlayan metin hücrelerinin başına `'` eklenir, isteğe bağlı UTF-8 BOM, `inventory.exported` denetimi. Sertifikalar sayfasında Dışa aktar menüsü ve sütun seçme penceresi.
- Demo verisine örnek kusurlu sertifikalar eklendi (1024 bit RSA, SAN'sız, yanlış ana makine, eksik zincir, kendinden imzalı).

## 0.5.0

Çok kopya, veri ve dayanıklılık
- Giriş sınırlaması (`Throttle`) PostgreSQL'de `login_failures` tablosunda tutulur; sınır kopyalar arasında geçerlidir (şema göçü 3). SQLite bellekte kalır. Veritabanı yanıt vermezse kopya kendi sayacına döner.
- `python -m app.tools.migrate --from-sqlite DATA_DIR --to DATABASE_URL`: SQLite'tan PostgreSQL'e tam kopya (denetim zinciri aynen, sıralar ilerletilir, hedefte zincir doğrulanır). `--dry-run`, boş olmayan hedefi reddetme, `--force`. Gerçek Postgres 16 ile denendi.
- Denetim saklama: `AUDIT_RETENTION_DAYS` (0 = süresiz) ve `AUDIT_ARCHIVE_DIR`. Süresi dolan kayıtlar imzalı (HMAC) ve hash'li JSONL arşive yazılıp silinir; `audit_checkpoint` satırı son arşivlenen hash'i taşır, zincir doğrulaması checkpoint'ten sürer (şema göçü 4). `audit-retention` zamanlayıcı işi, `GET /api/audit/retention`, Ayarlar > Sistem'de salt okunur durum.
- Dış çağrılar: ortak HTTP katmanı (`infra/http.py`) her çağrıya zaman aşımı koyar, geçici hatalarda (bağlantı hatası, 429/502/503/504) bekleme artırmalı sınırlı yeniden deneme yapar; CA'ya POST'lar yalnızca isteğin ulaşmadığı kesinse yinelenir. `ISSUER_TIMEOUT_SECONDS`. Bildirim ve denetim webhook'u yeniden denenir, S3 istemcisinin zaman aşımları sınırlandı.
- Talepler takılmaz: CA'ya ulaşılamazsa 3 turda `issuer.unreachable`, CA yanıt vermezse hemen `issuer.no_answer` (tekrar gönderilmez), gönderme yarıda kalırsa `issuer.submit_unknown`, yoklama hataları ardışık sayılır (araya giren başarı sayacı sıfırlar), `REQUEST_STUCK_MINUTES` (60) süredir ilerlemeyen `Requested/Issued/Applying/Verifying` talebi `request.stuck` ile `Failed` olur.
- Bölünme (partition) denemesi (iki kopya, gerçek Postgres, `docker pause` ve `docker network disconnect`): istek kiralaması artık işlem sürerken yenilenir ve CA çağrısından, sertifika yazmadan ve geri almadan önce kontrol edilir (fencing); CA yanıtının kaydı kısa veritabanı kesintisinde yeniden denenir; zamanlayıcı liderliği kiralama süresi dolunca yerelde de düşer. Ayrıntı: docs/operations.md, ADR-0004. Betik: `test/e2e/failover/partition.py`.

Kimlik doğrulama ve oturumlar
- LDAP sertleştirme: LDAPS ve StartTLS'te sertifika ve ana makine adı doğrulanır; StartTLS yükseltmesi başarısızsa düz metne düşülmez (önceden `start_tls()` dönüş değeri denetlenmiyordu); yönlendirmeler (referral) izlenmez; bağlantı hataları istemciye genel iletiyle (`auth.directory_unavailable`) döner, ayrıntı denetim kaydında. ldap3'ün Python 3.13'te kullandığı eski `match_hostname` kopyası IP SAN'lı sertifikaları reddediyordu, yalnızca IP karşılaştırması düzeltildi. Gerçek OpenLDAP (slapd) ve geçici CA ile denendi: güvenilir CA, yanlış CA, ana makine adı uyuşmazlığı, `verify=false` (`backend/tests/test_ldap_real.py`, `test/e2e/ldap/run.sh`).
- LDAP: kullanıcı filtresinde `{local}` ve `{domain}` (UPN `kullanici@alan` ve `ALAN\kullanici` girişi), sayfalı grup araması (RFC 2696), isteğe bağlı `nested_groups` + `group_base` (Active Directory `1.2.840.113556.1.4.1941` eşleştirme kuralı). İç içe gruplar yalnızca ldap3 MOCK ile (kural testte taklit edilir) sınandı, **gerçek AD'de çalıştırılmadı**. Test düğmesi taşıma türünü gösterir.
- OIDC tek oturum açma: yetkilendirme kodu + PKCE (S256) + `state`/`nonce`, ID token doğrulaması (JWKS, PyJWT; yalnızca asimetrik algoritmalar, `iss`/`aud`/`azp`/`exp`/`nonce`), grup/rol talebinden dört role eşleme (LDAP ile aynı sözleşme), Ayarlar > Tek oturum açma (Test düğmeli), istemci sırrı şifreli, giriş sayfasında "ile oturum aç" düğmesi, yerel yönetici (kırılma camı) kalır. Gerçek Keycloak 26.0 ile uçtan uca denendi (`test/e2e/oidc/`); sahte sağlayıcıyla bozuk imza, yanlış aud/iss, süresi dolmuş, nonce uyuşmazlığı, grup talebi yok vb. birim testleri var.
- İki adımlı doğrulama (TOTP, RFC 6238) yerel ve LDAP hesapları için: QR kodu çevrimdışı saf-Python kodlayıcıyla (`services/qr.py`, referans kütüphane çıktısıyla karşılaştırıldı), sır şifreli, 10 kurtarma kodu (özetli, tek kullanımlık), ±30 sn saat farkı, tekrar koruması, kod denemesi sınırlaması, yöneticiler için zorunlu kılma ayarı, yönetici sıfırlaması.
- Oturum yönetimi: JWT'ye `sid` eklendi, `sessions` tablosu (CREATE TABLE IF NOT EXISTS ile oluşur). Oturumlar listelenir, tek tek iptal edilir, "her yerden çıkış", yönetici kullanıcı oturumlarını iptal eder, hareketsizlik zaman aşımı ayarı, çıkış sunucuda iptal eder. `sid` taşımayan eski token'lar süreleri dolana kadar çalışır. Bearer/çerez davranışı ve CSRF başlığı aynen korundu.
- Arayüz: Profil ve güvenlik sayfası (`#/profile`: hesap, dil/saat dilimi, oturumlar, TOTP kurulumu ve kurtarma kodları), Ayarlar > Tek oturum açma ve Güvenlik sekmeleri, giriş sayfasında SSO düğmesi ve kod adımı; Türkçe/İngilizce metinler, Playwright testleri (`tests/ui/test_security.py`).

Arayüz
- Talep zaman çizelgesi notları ve denetim satırları `code`/`params` taşır (eski satırlar okunmaya devam eder); Türkçe/İngilizce çevrilir (`errors.timeline.*`). Denetim satırı açılınca çevrilmiş açıklama gösterilir.

Sertifika sahibi bildirimleri, şablonlar, toplu işlemler, telefon düzeni
- Sahip bilgisi: Route, Ingress (Secret'ı kullanan) ve Secret üzerindeki `certrotate.io/owner` (e-posta veya virgülle liste) ve `certrotate.io/owner-team` ek açıklaması/etiketi okunur; keşif kaydında `owner_emails` ve `owner_team` olarak tutulur. Adresler katı biçimle doğrulanır (denetim karakteri içeren değer tümden reddedilir, en çok 10 adres). Sertifika sayfasında sahip e-postası ve ekibi, envanterde sahip sütunu (ekip etiketiyle) ve sahip/ekip/e-posta süzgeci (`GET /api/certificates?owner=`) vardır.
- Sahibe bildirim, Ayarlar > Bildirimler'de "Sertifika sahiplerine bildir" anahtarıyla açılır (varsayılan KAPALI). Süre eşiği ve yenileme sonuçları (başarılı, başarısız, geri alındı) kurallara ek olarak sahibin her adresine ayrı ayrı gönderilir (seçilen veya ilk etkin SMTP kanalı üzerinden); `certrotate.io/owner-team` değeri ekip eşlemesiyle bir kanala ve/veya ek adreslere yönlendirilir. Adres başına tekrar bastırma, eşleşen kuralın sessiz saatleri geçerlidir (başarısız/geri alınan yenilemeler hariç). Ayarlar kaydedilirken adres, ekip adı ve kanal doğrulanır.
- Bildirim şablonları: olay, dil ve kanal türüne (hepsi, Slack, Teams, webhook, e-posta) göre konu ve mesaj özelleştirilir. Yalnızca `{kind} {ns} {name} {cluster} {days} {owner} {owner_team} {serial} {detail} {request} {decision} {actor} {event} {link}` yer tutucuları vardır; nitelik erişimi, indeks, biçim belirteci ve kod çalıştırma yoktur (`{0.__class__}` gibi girdiler kaydederken `template.unknown_placeholder` ile reddedilir; `{{` ve `}}` düz parantezdir). Konu en çok 200, mesaj en çok 2000 karakter. Kaydedilmiş geçersiz şablon gönderimde yerleşik metne düşer. Varsayılanlar TR/EN, alıcı dili kural dili, yoksa varsayılan dil. E-postada HTML bölümü eklenir ve tamamen kaçışlanır, konuda satır sonu atılır. `GET /api/notifications/templates/defaults`, `POST /api/notifications/templates/preview` ve arayüzde Önizleme / Varsayılana dön düğmeleri.
  - Önceki `format()` tabanlı şablonlama `{name.__class__}` gibi nitelik erişimine izin veriyordu; kaldırıldı. Eski `{dil: {olay: metin}}` biçimi okunur ve "tüm kanallar" olarak taşınır.
- Kuyrukta toplu işlemler: `POST /api/bulk/requests/approve|postpone|cancel` (en çok 100 talep). Her talep ayrı denetlenir (rol, kendi talebini onaylayamama, durum), kısmi başarısızlık talep başına `code`/`message` ile döner; her talep için `bulk.<işlem>` denetim kaydı (başarısızlar `result=refused`) ve normal onay/erteleme kayıtları yazılır. Erteleme tarih/saat ve zorunlu gerekçe ister (`request.postpone_reason`). Arayüzde seçim çubuğu (Onayla, Ertele, İptal) ve talep başına sonuç penceresi; izleyici hiçbirini görmez, onaylayıcı olmayan Onayla düğmesini görmez.
- Telefon düzeni (<720 px): yoğun tablolar kart olur (`data-label`), 44 px dokunma hedefleri, seçim çubuğu ekranda yapışık, sihirbaz ve pencere altbilgisi yapışık, PEM/kubeconfig alanları tam genişlikte ve yatay kaydırmalı, sayfa yatay kaymaz (`frontend/css/mobile.css`).
- Demo verisinde ilk Route ve Ingress'e örnek sahip ek açıklaması eklendi.

## 0.4.1

Gerçek OpenShift 4.22 kümesinde bulunup düzeltilenler
- Route sertifikası yazma, kubernetes istemcisi 37.x ile `call_api` imza değişikliği yüzünden başarısız oluyordu; yazma `patch_namespaced_custom_object(_content_type=json-patch)` ile yapılıyor. Gerçek istemciyi kullanan sözleşme testi eklendi (`test_kube_contract.py`). Bağımlılık `kubernetes>=35,<38` ile sınırlandı.
- OpenShift, Route sertifika alanları için `routes/custom-host` üzerinde `create` yetkisi ister. `certrotate-rotate` rolüne (Helm, `deploy/`, OLM CSV) eklendi; küme izin kontrolü bunu da raporlar.
- Gerçek kümede doğrulama başarısızlığında otomatik geri alma denendi (RolledBack, eski seri geri geldi). `03-rotate.sh` artık uygulama `Active` bitmezse hata verir; `E2E_EXPECT_ROLLBACK=1` ile geri alma senaryosunu sınar.
- ACME: sunucu rastgele `badNonce` döndürdüğünde (RFC 8555 §6.5) istek yeniden deneniyordu değil, hata veriyordu; artık taze nonce ile 3 kez yeniden dener. Pebble ile http-01 gerçek OpenShift Route üzerinde uçtan uca doğrulandı.
- PostgreSQL: iki kopyayla gerçek Postgres 16 üzerinde deneme. Kopyalar aynı veriyi görür; lider kopya `kill -9` ile öldürülünce diğeri ~30 sn içinde zamanlayıcı liderliğini aldı. Veritabanı yeniden başlatılınca ilk okuma 500 veriyordu; ölü bağlantıda okuma sorguları bir kez yeniden bağlanıp tekrarlanıyor (yazmalar tekrarlanmaz).
- EJBCA CE kapsayıcısı ayağa kaldırıldı ama REST uç noktası istemci sertifikasıyla bağlantıyı kesti; EJBCA adaptörü gerçek sunucuyla doğrulanamadı.
- Doğrulanan akış: Manuel CA ve Vault PKI ile talep, imzalama, uygulama, yönlendiricinin yeni seriyi sunması ve geri alma.

Yeni
- Gerçek OpenLDAP ile giriş matrisi (`test/e2e/ldap/run.sh`): grup-rol eşlemesi, grupsuz kullanıcı, yanlış parola, filtre enjeksiyonu denemeleri, yerel yönetici yedeği.
- `GET /api/policies/{id}`; `GET /api/certificates` için `q`, `status`, `namespace`, `kind`, `limit`, `offset` ve `X-Total-Count`.
- Hata kodları: API hataları `code` ve `params` taşır, arayüz kodla çevirir.
- Giriş sınırlaması hesap ve adres bazında da uygulanır, `Retry-After` döner.
- Yedekleme: `python -m app.tools.backup create|verify|restore`, isteğe bağlı zamanlanmış yedek (`BACKUP_DIR`).
- İsteğe bağlı kapsayıcı içi TLS (`TLS_CERT_FILE`, `TLS_KEY_FILE`), HSTS başlığı, Caddy örneği (`deploy/tls`).
- `make security` (bandit, trivy), CI güvenlik işi, `make bundle-validate`.
- Erişilebilirlik düzeltmeleri ve testleri, Türkçe terim gözden geçirmesi (`docs/tr-terimce.md`).
- Sürüm tek kaynaktan (`app.__version__`).

## Önceki geliştirme (0.4.0 içinde)

- İsteğe bağlı PostgreSQL desteği (`DATABASE_URL`, `psycopg` v3). Varsayılan SQLite, `repo.py` arayüzü aynı. Şema göçleri `schema_migrations` tablosunda.
- Çok kopya: PostgreSQL'de zamanlayıcı lider seçimi (kiralama satırı), istek başına kiralama, denetim zinciri ve durum güncellemeleri için advisory lock.
- Helm: `database.url` / `database.existingSecret`, `replicaCount`, `strategy: RollingUpdate` (yalnızca PostgreSQL ile).
- `GET /api/system` artık `database` (sqlite|postgres) ve `replicas_supported` döndürür; `GET /api/scheduler` `leader` alanı ekler.
- ADR-0004.

## 0.3.0

Mimari
- Durum SQLite'a taşındı (WAL); JSON dosyaları kaldırıldı. Ayarlardaki gizli alanlar şifreli saklanır.
- Katmanlı paket yapısı: api, services, domain, adapters (targets, issuers), infra.
- Arka plan zamanlayıcı ve yeniden başlatmaya dayanıklı yenileme motoru.
- Oturum HttpOnly çerezdir, değiştirme isteklerinde CSRF başlığı gerekir. Dört rol.
- Denetim kaydı hash zincirlidir, bütünlük doğrulanabilir.

Özellikler
- Politika tabanlı otomatik yenileme, bakım penceresi (cron, saat dilimi, dondurma).
- Onay akışı (iki kişi kuralı, çoklu onay).
- CA adaptörleri: manuel, AD CS, EJBCA, Vault, ACME.
- API sunucusu, konsol/OAuth, registry ve IngressController sertifikaları; ClusterOperator beklemesi ve otomatik geri alma. Trust bundle izlenir.
- Bildirimler: Slack, Teams, webhook, e-posta; kurallar, sessiz saatler, tekrar bastırma, sahibe yönlendirme.
- Denetim aktarımı (syslog, S3, webhook), CSV ve PDF raporlar, aylık rapor e-postası.
- Prometheus metrikleri, Kubernetes Event, Grafana panosu, Helm chart.
- Çoklu küme; ServiceAccount token, kubeconfig ve pod içi erişim.
- Türkçe ve İngilizce arayüz.

Güvenlik
- Kubeconfig'de `exec`, `auth-provider`, dosya yolu ve `insecure-skip-tls-verify` reddedilir.
- Issuer ve küme bağlantılarında TLS doğrulaması kapatılamaz.
- API belgeleri varsayılan olarak kapalıdır.

## 0.2.x
İlk çalışan sürüm: Route ve Secret keşfi, manuel yenileme, LDAP girişi, çoklu küme.
