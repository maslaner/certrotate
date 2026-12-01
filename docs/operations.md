# CertRotate: İşletim rehberi

## 1. Boyutlandırma

| Bileşen | Başlangıç | Not |
|---|---|---|
| CPU / bellek | istek 50m / 128Mi, sınır bellek 512Mi (`resources`) | Keşif turu sırasında kısa süreli artış olur. Binlerce Secret listelenen kümelerde bellek sınırını 1Gi'ye çıkarın. |
| Disk (PVC) | 1Gi, ReadWriteOnce | SQLite durumu, denetim zinciri ve ayarlar. Özel anahtarlar veritabanında değil kümedeki Secret'larda durur. Günlük büyümesi küçüktür; yedek ve denetim kaydı saklama süresi büyümeyi belirler. |
| Replika | SQLite: 1, strateji Recreate. PostgreSQL: 2 veya daha fazla, RollingUpdate | SQLite tek yazarlıdır; ikinci kopya veri bozar, ölçeklemeyin, PodDisruptionBudget anlamsızdır. `database.url` / `database.existingSecret` verilirse kopya sayısı artırılabilir (aşağıdaki bölüm). |
| Keşif sıklığı | `DISCOVERY_INTERVAL_SECONDS=600` | Küme sayısı ve nesne sayısı arttıkça tur süresi (`certrotate_discovery_duration_seconds`) interval'in yarısını geçmemeli. |
| Motor sıklığı | `ENGINE_INTERVAL_SECONDS=30` | Faz geçişlerinin gecikmesini belirler; düşürmek API yükünü artırır. |

Bu rakamlar ilk tahmindir, yük testiyle doğrulanmamıştır. Gerçek kullanım için `certrotate_discovery_duration_seconds` ve pod bellek grafiğini izleyin.

## 2. RBAC açıklaması

Yönetilen (pod'un çalıştığı) kümede iki ClusterRole ve iki Role kullanılır. Yetkiler iki role bölünmüştür; `rbac.write=false` ile yazma rolü hiç kurulmaz (salt okunur izleme kipi).

| Rol | Kapsam | Kaynak ve fiil | Neden |
|---|---|---|---|
| `*-discovery` (ClusterRole) | küme | namespaces get/list | Envanter ve sahip etiketi |
| | | routes get/list | Route sertifikaları |
| | | ingresses (networking.k8s.io) list | Ingress TLS Secret bağlantısı |
| | | ingresscontrollers list | Varsayılan sertifika |
| | | apiservers, ingresses, proxies, infrastructures (config.openshift.io) get | Platform sertifikaları ve alan adları (izleme) |
| | | configs (imageregistry.operator.openshift.io) get | Registry sertifikası |
| | | clusteroperators get/list | Operatör sağlığı, platform rollout takibi |
| | | secrets get/list (küme geneli) | `kubernetes.io/tls` Secret'ları |
| | | deployments, statefulsets list | Secret'ı tüketen iş yükleri |
| | | selfsubjectaccessreviews create | "Bağlantıyı test et" yetki raporu |
| `*-rotate` (ClusterRole, isteğe bağlı) | küme | routes patch | Route `spec.tls` güncelleme |
| | | secrets patch | Hedef Secret güncelleme |
| | | deployments, statefulsets patch | Yeniden başlatma (annotation) |
| | | events create | Kubernetes Event üretimi |
| `*-own` (Role) | uygulama namespace'i | secrets create/get/update/patch/delete | `certrotate-pending-*`, `certrotate-prev-*` Secret'ları |
| `*-openshift-config` (Role) | `openshift-config` | configmaps get | Güvenilen CA paketi |

Bilinen sınırlar:
- `secrets get/list` küme geneldir, yani CertRotate ServiceAccount'u tüm Secret içeriklerini okuyabilir. Bu, TLS Secret'larını bulmanın bedelidir; Kubernetes RBAC'ta türe göre ayrım yoktur. Azaltma: ServiceAccount token'ını koruyun, NetworkPolicy ile çıkışı sınırlayın, uygulama namespace'ine erişimi kısıtlayın.
- `secrets patch` küme geneldir. Yazma rolünü yalnızca yenilemeyi açacağınız kümelerde kurun.
- Platform bileşenlerinin (API sunucusu, ingress, proxy) yazılması için bu sözleşmede yetki yoktur (yalnızca `get`). Gerekirse `rbac.extraClusterRules` ile bilinçli ekleyin.
- Uzak (token kipi) kümelerde aynı rolleri o kümede ServiceAccount'a bağlayın; `*-own` karşılığı Role'ün uygulamanın `CERTROTATE_NAMESPACE` değeriyle eşleşen namespace'te olması gerekir.

## 3. Ağ akışları

CertRotate pod'undan çıkış akışları `networkPolicy.enabled=true` ile kısıtlanır. Her kategori için hedef CIDR'lar `networkPolicy.egress.<kategori>.cidrs` ile verilir; boş kategori için kural üretilmez, yani trafik engellenir.

| Yön | Kaynak | Hedef | Port | Amaç | Değer |
|---|---|---|---|---|---|
| Giriş | OpenShift router (namespace `network.openshift.io/policy-group=ingress`) | pod | 8080/TCP | Arayüz ve API | `ingress.fromOpenShiftIngress` |
| Giriş | OpenShift izleme (`policy-group=monitoring`) | pod | 8080/TCP | `/metrics` | `ingress.fromOpenShiftMonitoring` |
| Çıkış | pod | `openshift-dns` | 53, 5353 UDP/TCP | DNS | `egress.dns` |
| Çıkış | pod | yerel ve uzak küme API sunucuları | 6443, 443/TCP | Keşif, yenileme | `egress.kubeApi` |
| Çıkış | pod | LDAP/AD | 636 (389 StartTLS)/TCP | Kimlik doğrulama | `egress.ldap` |
| Çıkış | pod | CA (AD CS, EJBCA, Vault, ACME) ve doğrulama için router adresleri | 443/TCP | Sertifika talebi, TLS doğrulaması | `egress.cas` |
| Çıkış | pod | SMTP | 587, 465, 25/TCP | E-posta bildirimi | `egress.smtp` |
| Çıkış | pod | Slack/Teams/SIEM | 443/TCP | Webhook bildirimi | `egress.webhooks` |

Notlar: Route erişimi için router, kümenin kendi trafiğiyle gelir. Doğrulama el sıkışması router IP/portuna (`VERIFY_CONNECT_HOST`) gittiği için o adres `cas` kategorisine eklenmelidir. NetworkPolicy yalnızca IP bloklarıyla çalışır; adı değişen hedefler için CIDR güncel tutulmalıdır.

## 4. İzleme

Prometheus `GET /metrics` uç noktasını `Authorization: Bearer <METRICS_TOKEN>` ile okur. `METRICS_TOKEN` tanımlı değilse uç nokta 404 döner. Helm'de `metrics.serviceMonitor.enabled=true` ServiceMonitor'u token Secret'ına bağlar.

| Metrik | Anlam |
|---|---|
| `certrotate_certificate_expiry_seconds{cluster,namespace,name,kind}` | Sertifikanın bitişine kalan süre (saniye); alarm kuralları bu yorumu varsayar (negatif = süresi dolmuş). Sürümde farklıysa kuralları ve panoyu güncelleyin. |
| `certrotate_certificates_total{cluster,status}` | Duruma göre sertifika sayısı |
| `certrotate_rotation_total{cluster,result}` | Yenileme sonuçları: `success`, `rolled_back`, `failed` |
| `certrotate_rotation_requests{cluster,phase}` | Faza göre talep sayısı |
| `certrotate_cluster_up{cluster}` | 1 küme erişilebilir, 0 değil |
| `certrotate_discovery_last_success_timestamp_seconds{cluster}` | Son başarılı keşif zamanı |
| `certrotate_discovery_duration_seconds{cluster}` | Son keşif süresi |
| `certrotate_notifications_total{channel_type,result}` | Bildirim sonuçları |

Alarmlar (`metrics.prometheusRule.enabled=true`):

| Alarm | Koşul | Önem | Eylem |
|---|---|---|---|
| CertRotateCertificateExpiresIn14Days | 7 ile 14 gün arası, 10 dk | warning | Yenileme talebinin açıldığını doğrulayın; politika `renewBefore` değerine bakın |
| CertRotateCertificateExpiresIn7Days | 0 ile 7 gün arası | critical | Hemen elle müdahale, runbook bölüm 1 ve 4 |
| CertRotateCertificateExpired | süresi dolmuş | critical | Kesinti riski; acil yenileme |
| CertRotateDiscoveryStale | 30 dk (ayarlanabilir) başarılı keşif yok | warning | Runbook bölüm 3 |
| CertRotateClusterDown | `cluster_up == 0` | critical | Runbook bölüm 3 |
| CertRotateRotationFailed | 15 dk içinde `failed` artışı | critical | Runbook bölüm 1 |
| CertRotateRotationRolledBack | 15 dk içinde `rolled_back` artışı | warning | Runbook bölüm 2 |
| CertRotateTargetDown | scrape başarısız | critical | Pod ve `METRICS_TOKEN` kontrolü |

Süresi dolmuş sertifika için `CertRotateCertificateExpiresIn7Days` ve `Expired` birbirini dışlar (koşullar ayrık). Rotasyon sayaçları pod yeniden başladığında sıfırlanabilir; alarmlar `increase()` kullandığı için bunu tolere eder. `increase` yeni oluşan bir seride ilk artışı kaçırabilir; ilk başarısızlık görünmeyebilir, ayrıca `certrotate_rotation_requests{phase="Failed"}` panoda izlenmelidir.

Grafana panosu: `monitoring/grafana-dashboard.json` (uid `certrotate`), içe aktarırken `DS_PROMETHEUS` için Prometheus veri kaynağını seçin.

## 5. Günlük işler

- Günlük: veritabanı yedeği (runbook bölüm 8).
- Haftalık: `CertRotateDiscoveryStale` dışı sessiz hatalar için Denetim kaydı; bekleyen onaylar.
- Üç ayda bir: `SESSION_SECRET` döndürme, ServiceAccount token'larını yenileme, yedekten geri yükleme tatbikatı.

## PostgreSQL ve çok kopya (isteğe bağlı)

Etkinleştirme: `DATABASE_URL=postgresql://kullanıcı:parola@host:5432/certrotate?sslmode=require`. Helm: `database.existingSecret` (anahtar `DATABASE_URL`) veya `database.url`; ardından `replicaCount: 2`, `strategy: RollingUpdate`. PostgreSQL ayarlıyken PVC oluşturulmaz (veri dizini emptyDir). Veritabanını ve kullanıcıyı önceden oluşturun; tablolar ilk açılışta kendiliğinden kurulur (`schema_migrations`). Uygulama kullanıcısı tablo oluşturabilmelidir.

Gereklilikler
- Tüm kopyalarda aynı `CERTROTATE_SECRET_KEY` ve `SESSION_SECRET` (chart bunu tek Secret'tan verir).
- Kopyalar arası saat sapması en fazla birkaç saniye olmalı (kiralama süreleri 30 sn / 600 sn).
- Bağlantı TLS'i için `sslmode=verify-full` ve `sslrootcert` kullanın; parola Secret'ta kalır.

Davranış
- `/api/scheduler` yanıtındaki `leader` alanı kopyanın zamanlayıcı lideri olup olmadığını gösterir; yalnızca lider arka plan işlerini çalıştırır, `discovery` her kopyada çalışır. Lider yok olursa yaklaşık 30 sn içinde başka kopya devralır.
- Bir istek çalışırken kopya çökerse istek en geç 10 dk sonra başka kopyaya geçer.

Bilinen sınırlar (dürüst liste)
- Giriş denemesi sınırlaması PostgreSQL'de `login_failures` tablosunda tutulur ve kopyalar arasında geçerlidir (SQLite'ta bellekte). Veritabanına ulaşılamazsa kopya kendi bellek sayacına döner (sınır kopya başına uygulanmaya devam eder, açılmaz). Prometheus sayaçları kopya başınadır.
- Bağlantı havuzu yoktur; kopya başına tek bağlantı kullanılır.
- Sertifika envanteri kopya başına bellektedir; kopyalar anlık olarak küçük farklar gösterebilir.
- SQLite'tan PostgreSQL'e veri taşıma için `python -m app.tools.migrate` vardır (aşağıdaki bölüm).
- PostgreSQL yedeği ve yüksek erişilebilirliği operatörün sorumluluğundadır (`pg_dump`, replikasyon).

Test: `DATABASE_URL_TEST=postgresql://... make test` PostgreSQL testlerini de çalıştırır (hedef veritabanı her testte sıfırlanır; geçici bir veritabanı verin). Ayarlı değilse bu testler atlanır.


### SQLite'tan PostgreSQL'e geçiş

    # 1. Tüm kopyaları durdurun (SQLite tek yazarlıdır; geçiş sırasında yazan olmamalı).
    # 2. Boş bir veritabanı ve kullanıcı oluşturun; ne yapılacağına önce bakın:
    docker exec certrotate python -m app.tools.migrate --from-sqlite /data --to 'postgresql://certrotate:PAROLA@db:5432/certrotate?sslmode=require' --dry-run
    # 3. Gerçek kopyalama:
    docker exec certrotate python -m app.tools.migrate --from-sqlite /data --to 'postgresql://...'
    # 4. DATABASE_URL ile (ve aynı CERTROTATE_SECRET_KEY ile) uygulamayı başlatın; Denetim sayfasında "Bütünlüğü doğrula" çalıştırın.

Araç `kv`, `entities`, `state`, `requests`, `audit` (sıra numaraları ve hash'ler aynen), `audit_checkpoint`, `notif_sent` ve `notif_log` tablolarını tek işlemde kopyalar, `audit.seq` ve `notif_log.id` sıralarını ilerletir, sonra hedefte denetim zincirini doğrular, satır sayılarını ve zincirin son hash'ini kaynakla karşılaştırır; biri tutmazsa işlem geri alınmış olarak hata verir. Kopyalanmayanlar çalışma zamanı durumudur: `leases`, `login_failures`.

- Kaynak dosyaya yazılmaz: SQLite yedekleme arayüzüyle geçici bir kopya alınır.
- Hedefte herhangi bir tabloda veri varsa araç durur; `--force` bu tabloları boşaltıp yeniden doldurur. `--dry-run` hedefe hiçbir şey yazmaz (şema bile kurmaz), kaynağın denetim zincirini doğrular ve sayıları gösterir.
- Kaynaktaki denetim zinciri bozuksa araç durur (`--force` ile olduğu gibi kopyalanır).
- Şifrelenmiş alanlar (`enc:...`) olduğu gibi kopyalanır; PostgreSQL'e geçen uygulamaya aynı `CERTROTATE_SECRET_KEY` verilmelidir (anahtar `DATA_DIR/secret.key` içinde üretildiyse değerini ortam değişkenine taşıyın; araç bunu hatırlatır).
- Geri dönüş: SQLite dosyası değişmediği için `DATABASE_URL`'siz başlatmak eski duruma döner (geçişten sonra PostgreSQL'e yazılanlar kaybolur).

Doğrulama: gerçek postgres:16 ile SQLite'tan kopyalama, zincirin aynı sayı ve hash ile doğrulanması, boş olmayan hedefin reddi, `--force`, `--dry-run` ve arşivlenmiş (checkpoint'li) denetim kaydının taşınması otomatik testlerle denendi (`DATABASE_URL_TEST` ile `backend/tests/test_migrate.py`).

## Denetim kaydı saklama (retention)

Denetim kaydı hash zincirlidir; satır silmek zinciri bozar. Bu yüzden saklama süresi dolan kayıtlar silinmeden önce imzalı bir arşive yazılır ve zincir bir checkpoint ile sürdürülür.

| Ayar | Varsayılan | Anlam |
|---|---|---|
| `AUDIT_RETENTION_DAYS` | `0` | 0 = süresiz sakla. >0 ise bu günden eski kayıtlar arşivlenip veritabanından silinir |
| `AUDIT_ARCHIVE_DIR` | `DATA_DIR/audit-archive` | Arşiv dosyalarının dizini (kalıcı birimde olmalı) |

Zamanlayıcıdaki `audit-retention` işi saatte bir çalışır (yalnızca lider kopya). Çalışma sırası: (1) silinecek ön ek zinciri doğrulanır; bozuksa hiçbir şey arşivlenmez ve iş hata verir, (2) `audit-<ilk>-<son>.jsonl` dosyası yazılır (0600, fsync): her satır bir kayıt, son satır `trailer` (aralık, kayıt sayısı, ilk `prev_hash`, son `hash`, kayıtların SHA-256'sı) ve bu trailer üzerinde `CERTROTATE_SECRET_KEY`'den türetilen anahtarla HMAC-SHA256, (3) dosya diskten okunup doğrulanır, (4) tek işlemde `audit_checkpoint` satırı (son arşivlenen kaydın `seq` ve `hash` değeri) eklenir ve eski satırlar silinir, (5) zincire `audit.archived` kaydı eklenir.

`/api/audit/verify` (Denetim sayfasındaki "Bütünlüğü doğrula") zinciri en yeni checkpoint'in hash'inden başlatarak doğrular ve yanıtta `archived` (arşivlenen kayıt sayısı, son seq) döner. Checkpoint değeri değiştirilirse ya da kalan ilk satır silinirse doğrulama başarısız olur; `audit.archived` kaydındaki `last_hash` ile checkpoint da çapraz kontrol edilir. Arşiv dosyasının kendisi `app.services.audit_retention.verify_archive` ile imza, içerik ve iç zincir yönünden doğrulanır.

Korumalar: en yeni kayıt asla silinmez (zincir ondan devam eder); denetim aktarımı (syslog/S3/webhook) açıksa henüz aktarılmamış kayıtlar silinmez; arşiv yazılamazsa (disk dolu, dizin yok) hiçbir satır silinmez ve iş hata verir (Ayarlar > Sistem'de görünür). Salt okunur durum: `GET /api/audit/retention` ve Ayarlar > Sistem > "Denetim kaydı saklama".

Sınırlar: PostgreSQL'de arşiv işi lider kopyada çalışır ve dosyayı o kopyanın `AUDIT_ARCHIVE_DIR` dizinine yazar. Lider değişirse arşivler farklı kopyalarda birikir; dizini tüm kopyaların paylaştığı bir birime (RWX PVC, NFS) koyun ya da arşivleri düzenli toplayın. Arşivi silmek zinciri bozmaz ama silinen kayıtların kanıtını yok eder; arşivleri yedekleyin. İmza anahtarı şifreleme anahtarıyla aynı kaynaktan türer: anahtarı kaybederseniz eski arşivlerin imzası doğrulanamaz.

## Dış çağrılar: zaman aşımı, yeniden deneme ve takılı kalma

Her giden çağrının açık zaman aşımı vardır; geçici hatalarda sınırlı sayıda yeniden deneme yapılır. HTTP katmanı (`infra/http.py`, `RetrySession`) issuer, bildirim webhook'u ve denetim webhook'u için ortaktır: her çağrıya zaman aşımı verilir (verilmemişse varsayılan), bağlantı hatası/zaman aşımı ve HTTP 429/502/503/504 üstel bekleme (1 sn, 2 sn) ile yeniden denenir. CA'ya giden POST/PUT yalnızca isteğin CA'ya ulaşmadığı kesin olduğunda yinelenir (bağlantı kurulamadı, bağlantı zaman aşımı, 429/503); okuma zaman aşımı ya da bağlantının koparılması durumunda yinelenmez, çünkü CA isteği almış olabilir.

| Çağrı | Zaman aşımı | Yeniden deneme | Sonuç |
|---|---|---|---|
| AD CS (submit/poll/ping) | 30 / 30 / 15 sn | GET: 2 yeniden deneme; POST: yalnız ulaşmadığı kesinse | aşağıdaki talep davranışı |
| EJBCA, Vault (login, sign, revoke) | 30 / 15 sn | aynı | aynı |
| ACME (dizin, nonce, POST, DNS webhook) | 20-30 sn | aynı + `badNonce` için 3 deneme; durum yoklaması en çok 30 x 2 sn | aynı |
| `ISSUER_TIMEOUT_SECONDS` (>0) | tüm issuer çağrılarının zaman aşımını bu değerle değiştirir | | Yavaş CA'larda arttırın |
| Bildirim webhook'u | 10 sn | 1 yeniden deneme | `notif_log` kaydı `failed` |
| E-posta (SMTP) | 15 sn | yok | `failed` |
| Denetim webhook'u | 15 sn | 2 yeniden deneme | aktarım imleci ilerlemez, sonraki turda yeniden denenir |
| Denetim S3 | bağlanma 10 sn, okuma 30 sn, 3 deneme (botocore standard) | | aynı |
| Denetim syslog | 5 sn | yok | aynı |
| Her HTTP çağrısı (issuer, webhook) | yukarıdaki zaman aşımı, ayrıca duvar saati sınırı = bağlantı + okuma zaman aşımı | | `ReadTimeout`, ayrıntı aşağıdaki "Toplam süre sınırı" |
| Kubernetes API | bağlanma 5 sn, okuma 60 sn, urllib3 1 yeniden deneme; ping/yetki kontrolü 8 sn | | Talep `apply.*` hata koduyla Failed |
| LDAP | bağlanma 5 sn, alma 10 sn | yok (etkileşimli giriş) | giriş reddi |
| Doğrulama (TLS el sıkışması) | `VERIFY_TIMEOUT_SECONDS` (10) | `VERIFY_RETRIES` (3) kez, 3 sn x deneme bekleme | uyuşmazlıkta otomatik geri alma |

Bir talebin takılı kalmaması (`services/engine.py`):
- CA'ya ulaşılamıyorsa (bağlantı reddi, 503) talep `Requested`'ta kalır ve sonraki motor turlarında yeniden denenir; 3 tur sonunda `Failed`, kod `issuer.unreachable`.
- CA yanıt vermezse (okuma zaman aşımı) talep hemen `Failed` olur, kod `issuer.no_answer`; CA isteği almış olabileceği için tekrar gönderilmez. Mesaj, CA'da bekleyen talebe bakılmasını söyler.
- Gönderme sırasında süreç ölürse (CA çağrısından önce yazılan `submit_started` işareti kalır) talep yeniden gönderilmez: `Failed`, kod `issuer.submit_unknown`.
- Yoklama (`PendingCA`) hataları ardışık sayılır: 5 ardışık hata `Failed` (`issuer.poll_failed` / `issuer.unreachable`); arada gelen başarılı yanıt sayacı sıfırlar. CA'nın cevaplamadığı talep issuer'ın `timeout_minutes` süresinde (varsayılan 120 dk, manuel 14 gün) `issuer.timeout` ile `Failed` olur.
- Motor her turda önce takılı talepleri temizler (`REQUEST_STUCK_MINUTES`, varsayılan 60 dk): `Requested`, `Issued`, `Applying`, `Verifying` durumunda bu süredir ilerlemeyen talep `Failed` olur, kod `request.stuck`; `PendingCA` talebi CA süresi + bu süre geçince `issuer.timeout` ile kapanır. `Waiting` ve `AwaitingApproval` bilerek hariçtir (günlerce beklemeleri normaldir).
- Çökme sonrası `Applying`/`Verifying`'de kalan talep temizlenmez, devam ettirilir: motor her turda açık talepleri yeniden dağıtır ve uygulama adımı idempotenttir (sunulan seri yeniyse yeniden yazılmaz). Testle denendi (`test_tick_resumes_request_left_in_applying_after_a_crash`).
- Toplam süre sınırı (0.6.1): `requests` zaman aşımları her soket okumasına ayrı uygulanır, bu yüzden baytları damla damla veren bir sunucu (slow-loris) onları hiç tetiklemez. `RetrySession` artık her deneme için **duvar saati süresi** uygular (bağlantı + okuma zaman aşımı; sayısal zaman aşımı `t` için `2t`, varsayılan 30 sn'de 60 sn): süre dolunca bekçi (`infra/http.py` `Deadline`) bağlantının soketini kapatır, bloke okuma hata verir ve çağrı `ReadTimeout` ile biter (POST/PUT yinelenmez; GET sınırlı sayıda yinelenir, toplam `(yeniden deneme + 1) x süre + bekleme`). Aynı mantık TLS doğrulama el sıkışmasında (`VERIFY_TIMEOUT_SECONDS` x 2) ve SMTP diyaloğunda (60 sn) uygulanır; OIDC sağlayıcı çağrılarında (httpx, 20 sn) çağıran serbest bırakılır, yardımcı iş parçacığı kendi zaman aşımıyla biter. Yerel yavaş sunucuyla sınandı (`backend/tests/test_deadline.py`). Kapsam dışı kalanlar: LDAP (ldap3 `receive_timeout` 10 sn, işlem başına), Kubernetes istemcisi (urllib3 bağlanma 5 / okuma 60 sn, işlem başına), S3 (botocore), DNS çözümlemesi (işletim sisteminin çözümleyicisi) için toplam süre sınırı yoktur; bunlar yapılandırılmış, güvenilen uç noktalardır.

### Ağ bölünmesi ve veritabanı kesintisi (PostgreSQL, çok kopya)

`test/e2e/failover/partition.py` iki kopyayı gerçek bir postgres:16 kapsayıcısıyla çalıştırır, bir yenileme sürerken veritabanını `docker pause` ya da `docker network disconnect` ile 45 sn (zamanlayıcı kiralaması 30 sn'den uzun) erişilemez yapar ve şunları denetler: CA tek kez çağrıldı mı, Route en fazla bir kez yazıldı mı, denetim zinciri doğrulanıyor mu, iki kopya yeniden bağlandı mı, tek lider var mı. (`PYTHONPATH=.deps:backend python3 test/e2e/failover/partition.py both --request-lease 15|120`.)

Sonuçlar (iki kopya, pause ve disconnect, istek kiralaması 15 ve 120 sn, dört çalıştırmanın dördünde başarılı): çift yürütme yok. Ayrıntılı bulgu ve düzeltmeler ADR-0004'te ("Ek (0.5.0)"). Özet:
- İstek kiralaması artık işlem sürerken yenilenir ve her yan etkiden önce (CA'ya gönderme, sertifika yazma, geri alma) kontrol edilir; kiralamasını yitiren kopya durur ve isteği yeni sahibine bırakır.
- Zamanlayıcı lideri, kalp atışı yenilenemezse kiralama süresi dolunca işi çalıştırmayı bırakır; veritabanı dönünce tek lider yeniden seçilir.
- CA çağrısı sırasında veritabanı koparsa talep `issuer.submit_unknown` ile `Failed` olabilir (CA'ya ikinci istek gitmez). Böyle bir talep görürseniz CA'da bekleyen/yeni verilmiş bir sertifika olup olmadığına bakın, sonra talebi yeniden deneyin.
- `pause` türü kesintide (asılı bağlantı) uygulama sorguları çözülene kadar bekler; istemci tarafı sorgu zaman aşımı yoktur. Kopya `/api/ready` veritabanına ulaşamadığında 503 verir (okunabilirlik probu); Chart readiness probu olarak bunu kullanıyorsa Kubernetes kopyayı trafikten çıkarır.
- Denenmedi: dakikalar süren kesintide Route yazımı sırasında kopma, ikiden fazla kopya, PostgreSQL replikasyon/failover.

## Yedekleme ve geri yükleme (SQLite)

    docker exec certrotate python -m app.tools.backup create --dir /data/backups --keep 14
    docker exec certrotate python -m app.tools.backup verify /data/backups/certrotate-YYYYMMDD-HHMMSS.db

`BACKUP_DIR` ayarlanırsa uygulama kendi başına günde bir yedek alır (`BACKUP_INTERVAL_SECONDS`, `BACKUP_KEEP`). Kopya SQLite yedekleme arayüzüyle alınır, servis çalışırken tutarlıdır.

Geri yükleme için servisi durdurun, `restore FILE --force` çalıştırın (eski dosya `.before-restore` olarak saklanır) ve servisi başlatın.

Şifreleme anahtarı (`CERTROTATE_SECRET_KEY` veya `data/secret.key`) yedeğin parçası değildir; ayrı ve güvenli saklanmalıdır, olmazsa şifreli alanlar okunamaz. Yedek dosyasını ve anahtarı aynı yerde tutmayın. PostgreSQL için `pg_dump` kullanın. Geri yükleme provası en az üç ayda bir yapılmalıdır.

## HTTPS

Üç seçenek: OpenShift Route (edge TLS, Helm chart varsayılanı), `deploy/tls/` altındaki Caddy örneği veya kapsayıcının kendisi (`TLS_CERT_FILE` ve `TLS_KEY_FILE` birlikte verilir; sağlık kontrolü buna uyum sağlar). HTTPS ile çalışırken `COOKIE_SECURE=true` ve `PUBLIC_URL=https://...` ayarlayın. HTTPS isteklerine `Strict-Transport-Security` eklenir.

## Güvenlik taraması

`make security` bandit ve trivy çalıştırır. Son taramada: Python bağımlılıklarında HIGH/CRITICAL yok; temel imajda 44 HIGH bulgu var ve hiçbirinin düzeltmesi yayımlanmamış (util-linux, ncurses, perl-base). CI yalnızca düzeltmesi olanlarda başarısız olur.

## Kümeyi kalıcı ServiceAccount ile bağlama (küme dışından çalışırken)

    oc apply -f deploy/openshift-rbac.yaml          # cluster-admin ile, bir kez
    CERTROTATE_URL=https://certrotate.example CERTROTATE_PASSWORD=... deploy/register-cluster.sh kume-adi

Betik, süresi dolmayan bir `service-account-token` Secret'ı oluşturur ve kümeyi CertRotate'e kaydeder. Erişimi kaldırmak için `oc -n certrotate-system delete secret certrotate-api-token`. Roller yalnızca `deploy/openshift-rbac.yaml` içindekilerdir (`routes/custom-host` dahil).

## Sürüm yayını

1. `CHANGELOG.md` içine `## X.Y.Z` bölümü yazın; `backend/app/__init__.py`, `charts/certrotate/Chart.yaml`, `deploy/openshift.yaml` ve `bundle/` içindeki sürümleri güncelleyin.
2. `git tag vX.Y.Z && git push --tags`.
3. `ci.yml` imajı derler, tarar, ghcr.io'ya gönderir, cosign ile imzalar ve SBOM ekler; `release.yml` CHANGELOG bölümünden GitHub sürümünü açar ve Helm chart'ını OCI olarak yayımlar.
4. `scan.yml` her pazartesi tabanı yeniden çekip tarar; temel imaj özeti `Dockerfile` içinde sabittir ve Dependabot günceller.

Doğrulama: `cosign verify ghcr.io/<org>/certrotate:X.Y.Z --certificate-identity-regexp '.*' --certificate-oidc-issuer https://token.actions.githubusercontent.com`.
Not: bu iş akışları GitHub'da henüz çalıştırılmadı.

## 0.5.0 ile gelen ayarlar (ortam değişkenleri)

Helm'de `config.extraEnv` ile verilir.

| Değişken | Varsayılan | Anlamı |
|---|---|---|
| `ISSUER_TIMEOUT_SECONDS` | 30 | CA, bildirim ve denetim webhook çağrılarında zaman aşımı |
| `REQUEST_STUCK_MINUTES` | 60 | İlerlemeyen talebi `Failed` (`request.stuck`) yapar |
| `AUDIT_RETENTION_DAYS` | 0 (sonsuz) | Eski denetim satırlarını arşive alıp siler (zincir kontrol noktası korunur) |
| `AUDIT_ARCHIVE_DIR` | `DATA_DIR/audit-archive` | Arşiv dosyaları |
| `BACKUP_DIR`, `BACKUP_INTERVAL_SECONDS`, `BACKUP_KEEP` | boş, 86400, 14 | Zamanlanmış SQLite yedeği |
| `DATABASE_URL` | boş (SQLite) | PostgreSQL, çok kopya için |
| `TLS_CERT_FILE`, `TLS_KEY_FILE` | boş | Kapsayıcı içi HTTPS |

## 0.6.1 ile gelen ayarlar

Helm'de değerler artık birinci sınıftır (`config.*`, `audit.*`, `backup.*`, `tls.*`, `ldap.*`); `config.extraEnv` gerekmez. Düz manifest (`deploy/openshift.yaml`) ve OLM paketi aynı değişkenleri taşır.

| Değişken | Helm değeri | Varsayılan | Anlamı |
|---|---|---|---|
| `LDAP_RESYNC_INTERVAL` | `config.ldapResyncIntervalSeconds` | 900 | Bilinen LDAP kullanıcılarının rollerini dizinden yeniden okur; 0 = kapalı. Yalnızca lider kopya. Aşağıdaki bölüm |
| `JWT_TTL_SECONDS` | `config.jwtTtlSeconds` | 28800 | Oturum ömrü |
| `AUDIT_RETENTION_DAYS`, `AUDIT_ARCHIVE_DIR` | `audit.retentionDays`, `audit.archiveDir`, `audit.existingClaim` | 0, `<dataDir>/audit-archive` | PostgreSQL'de veri dizini emptyDir'dir: arşiv için `audit.existingClaim` (çok kopyada RWX) verin |
| `BACKUP_DIR`, `BACKUP_INTERVAL_SECONDS`, `BACKUP_KEEP` | `backup.enabled/dir/intervalSeconds/keep/existingClaim` | kapalı, 86400, 14 | Yalnızca SQLite (PostgreSQL ile `backup.enabled` şablonu reddeder; `pg_dump` kullanın) |
| `DATABASE_URL` | `database.existingSecret` + `existingSecretKey`, ya da `database.url` | boş | Secret anahtarına `secretKeyRef` ile bağlanır; düz manifestte isteğe bağlı Secret `certrotate-database` |
| `TLS_CERT_FILE`, `TLS_KEY_FILE` | `tls.enabled`, `tls.existingSecret`, `tls.mountPath` | kapalı | Kapsayıcı içi HTTPS; probe'lar ve ServiceMonitor HTTPS'e geçer, Route için `route.tls.termination: reencrypt` ve `route.tls.destinationCACertificate` |
| `RENEW_BEFORE_DAYS`, `WARN_DAYS`, `KEY_ALGORITHM` | `config.renewBeforeDays`, `warnDays`, `keyAlgorithm` | 30, 30, RSA-3072 | |
| `ISSUER_TIMEOUT_SECONDS`, `REQUEST_STUCK_MINUTES`, `VERIFY_TIMEOUT_SECONDS`, `VERIFY_RETRIES` | `config.issuerTimeoutSeconds` ... | 0, 60, 10, 3 | Dış çağrılar bölümü |
| `SYSTEM_NAMESPACE_PREFIXES`, `MANAGED_LABEL`, `CA_BUNDLE_FILE`, `CORS_ORIGINS`, `ENABLE_API_DOCS` | `config.systemNamespacePrefixes`, `managedLabel`, `caBundleFile`, `corsOrigins`, `enableApiDocs` | | |
| `LDAP_URL`, `LDAP_START_TLS`, `LDAP_VERIFY`, `LDAP_CA_FILE`, `LDAP_BIND_DN`, `LDAP_BIND_PASSWORD`, `LDAP_USER_BASE`, `LDAP_USER_FILTER`, `LDAP_GROUP_ATTR`, `LDAP_DISPLAY_ATTR`, `LDAP_*_GROUPS` | `ldap.*`, `secret.ldapBindPassword` | boş | Yalnızca Ayarlar > LDAP kaydedilene kadar kullanılan başlangıç değerleri; kayıttan sonra kayıtlı yapılandırma geçerlidir |
| `METRICS_TOKEN` | `metrics.enabled`, `secret.metricsToken` | açık | `/metrics`; `metrics.serviceMonitor.*` (TLS açıkken `caConfigMap`, `tlsServerName`) |

OIDC için ortam değişkeni yoktur: Ayarlar > Tek oturum açma'da yapılandırılır (istemci sırrı şifreli saklanır). Chart'tan gereken `config.publicUrl`'dür (yönlendirme adresi `https://<host>/api/auth/oidc/callback` ve çıkış sonrası adres `https://<host>/` sağlayıcıda kayıtlı olmalı).

`helm lint` ve `helm template` tüm `charts/certrotate/ci/*.yaml` değerleriyle çalıştırıldı (`make helm-lint`); bir kümeye kurulum bu sürümde denenmedi.

## Dizin eşitlemesi (rol tazeliği)

Roller giriş anında JWT'ye ve `users` satırına yazılır. LDAP'ta gruptan çıkarılan, devre dışı bırakılan ya da silinen kişinin yetkisi eskiden yeniden girişe kadar sürüyordu. 0.6.1'de `directory-resync` işi (`GET /api/scheduler` listesinde, yalnızca lider kopya) her `LDAP_RESYNC_INTERVAL` saniyede devre dışı olmayan tüm `ldap` kaynaklı kullanıcıları dizinden yeniden okur.

- Rol küçülürse açık oturum bir sonraki istekte yeni (küçük) rolle çalışır; yeniden giriş gerekmez. Hiç rol kalmazsa ya da kişi dizinde yoksa roller boşaltılır, oturumlar iptal edilir, `sid`'siz token'lar ve API belirteçleri çalışmaz (belirteçler iptal edilmez; rol dönerse yeniden çalışır).
- Dizin yanıt vermezse hiçbir şey değişmez; bu kesinti için günlüğe bir uyarı ve bir `users.resync_failed` denetim kaydı yazılır. En az 5 bilinen kullanıcıdan hiçbiri bulunamazsa (süzgeç/taban yanlış) iş `users.resync_aborted` ile durur.
- Hemen çalıştırmak için `POST /api/admin/users/resync` (yönetici). Yanıt: `{"status": "ok", "checked", "unchanged", "updated", "roles_changed", "roles_shrunk", "denied", "not_found", "ambiguous", "sessions_revoked", "tokens_stopped", "skipped_disabled", "skipped_other_source"}`. Hatalar: 409 `users.directory_disabled` (LDAP kapalı), 409 `users.resync_busy`, 409 `users.resync_aborted`, 502 `users.directory_unavailable`.
- Denetim: `users.resync_changed`, `users.resync_denied`, `users.resync` (yönetici çalıştırması ya da değişiklik varsa özet), `users.resync_failed`, `users.resync_aborted`.
- **OIDC kullanıcıları eşitlenmez**: kimlik sağlayıcıda rolleri değişen kişi yeniden girene ya da oturumu iptal edilene kadar eski rolle çalışır. Gerekirse Kullanıcılar > Tüm oturumları iptal et (ya da kısa `JWT_TTL_SECONDS`) kullanın.
- Dizinde her kullanıcı için bir arama yapılır; çok büyük kullanıcı tablolarında aralığı büyütün.

## Oturum belirteçlerinin iptali (`sid`'siz JWT'ler)

`sid` taşımayan eski oturum JWT'leri tek tek iptal edilemiyordu. Kullanıcı satırında `tokens_valid_after` damgası vardır; "her yerden çıkış", yönetici "oturumları iptal et", TOTP sıfırlama, devre dışı bırakma ve dizin eşitlemesinde yetki kaybı damgayı şimdiye ayarlar ve `iat` değeri damgaya eşit ya da ondan küçük her `sid`'siz JWT'yi geçersiz kılar. `PUT /api/settings/security` içindeki `reject_legacy_tokens: true` (varsayılan `false`; yalnızca API) `sid`'siz tüm oturum JWT'lerini hemen reddeder (401 `auth.legacy_token_rejected`); yükseltmeden sonra eski token'ların süresi dolunca açın. `users` tablosu eski veritabanlarında `tokens_valid_after` sütununu ilk kullanımda kendiliğinden ekler.

## Envanter dışa aktarma: XLSX

`openpyxl==3.1.5` artık `requirements.txt` içindedir ve imajda kuruludur; `GET /api/inventory/export/options` yanıtı `formats` listesinde `xlsx` ile birlikte `xlsx_available` alanını verir (paket yoksa `false` ve `format=xlsx` 422 `export.format_unavailable`). XLSX'te metinler her zaman metin hücresidir, `=`, `+`, `-`, `@`, sekme ve CR ile başlayanlar ayrıca Excel'in "tırnak öneki" (`quotePrefix`) bayrağını alır; veriye `'` eklenmez (CSV'de eklenir). Dosya `openpyxl` ile geri okunarak testlidir (`backend/tests/test_xlsx.py`); Excel/LibreOffice'te elle açma denenmedi.

## Liste uç noktaları ve hata kodları

Liste yanıtları `X-Total-Count` taşır (sunucu sayfalamalı olanlarda süzgece uyan toplam; diğerlerinde dizi uzunluğu). `GET /api/audit` ve `GET /api/requests` artık `offset` alır. Her hata yanıtı kararlı bir `code` taşır; tam liste ve bu sürümde eklenenler: `docs/api-error-codes.md`.

## PostgreSQL ile test

Tüm uygulama testleri PostgreSQL'e karşı da çalıştırılabilir: `CERTROTATE_TEST_DATABASE_URL=postgresql://... python -m pytest` (veritabanı her testte sıfırlanır; geçici bir veritabanı verin). 0.6.1 hazırlığında postgres:16-alpine ile çalıştırıldı ve 0.6.0'dan kalan bir uyumsuzluk bulundu: `users.is_disabled` bir NUL (`\0`) yer tutucusu gönderiyordu; PostgreSQL metin alanlarında NUL kabul etmediği için PostgreSQL'de kimliği doğrulanmış her istek 500 veriyordu (`NULL` ile değiştirildi).
