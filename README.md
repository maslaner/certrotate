# CertRotate

OpenShift kümelerindeki TLS sertifikalarını bulan, süresi dolmadan kurumsal CA'dan yenisini alan, doğru yere uygulayan ve gerçek TLS el sıkışmasıyla doğrulayan bir yönetim aracı. Sorun çıkarsa önceki sertifikayı geri yükler. Her adım denetim kaydına yazılır.

Backend Python (FastAPI), arayüz derleme gerektirmeyen statik JavaScript'tir. Türkçe ve İngilizce arayüz.

## Neleri yönetir

| Nokta | Nasıl bulunur | Nasıl yenilenir |
|---|---|---|
| Route (edge, reencrypt) | `spec.tls` içindeki sertifika | `spec.tls` patch |
| Ingress | `spec.tls[].secretName` ile bağlı Secret | Secret güncellenir, tüketen iş yükleri yeniden başlatılır |
| IngressController varsayılanı | `spec.defaultCertificate` | Secret güncellenir, `ingress` operatörü beklenir |
| API sunucusu | `APIServer/cluster` içindeki `namedCertificates` | Secret güncellenir, `kube-apiserver` rollout'u beklenir |
| Konsol ve OAuth | `Ingress/cluster` içindeki `componentRoutes` | Secret güncellenir, ilgili operatör beklenir |
| Image registry | `configs.imageregistry/cluster` içindeki `routes[].secretName` | Secret güncellenir, `image-registry` beklenir |
| `kubernetes.io/tls` Secret | tüm namespace'ler | Secret güncellenir |
| Güven paketi (trust bundle) | `Proxy/cluster` `trustedCA` ve `user-ca-bundle` | Yalnızca izlenir, değiştirilmez |

OpenShift'in kendi döndürdüğü sertifikalar (ownerReference, service-ca, `openshift-*` ve `kube-*` içindeki sahipsiz Secret'lar) yalnızca izlenir. `certrotate.io/ignore=true` taşıyan nesneye dokunulmaz.

Sertifika sahibi: `certrotate.io/owner` (e-posta ya da virgülle liste) ve `certrotate.io/owner-team` ek açıklamaları Route, Ingress ve Secret üzerinden okunur. Ayarlar > Bildirimler'de "Sertifika sahiplerine bildir" açılırsa (varsayılan kapalı) süre ve yenileme bildirimleri sahibe de gider; ayrıntı: docs/kullanici-kilavuzu.md.

Arayüz: Ctrl+K komut paleti (sertifika, talep, politika, sayfa araması), bitiş takvimi (`#/calendar`, iCal çıkışı `/api/calendar.ics`), Sertifikalar/Yenilemeler/Denetim sayfalarında adlandırılmış kayıtlı görünümler (kişisel ya da yöneticinin paylaştığı) ve sertifika başına etiket, not ve sahip ataması (CertRotate veritabanında; kümedeki sahip ek açıklaması önceliklidir). Ayrıntı: docs/kullanici-kilavuzu.md.

## Yenileme akışı

```
Requested → PendingCA → Issued → AwaitingApproval → Waiting → Applying → Verifying → Active
                                                                   └──→ RolledBack / Failed
```

1. Yeni özel anahtar üretilir, mevcut SAN'larla CSR çıkarılır, issuer'a gönderilir. Eski anahtar yeniden kullanılmaz.
2. Gelen sertifika doğrulanır: açık anahtar, SAN eşitliği, kalan süre, zincir.
3. Kritik noktalar (API sunucusu, IngressController, registry, konsol/OAuth) ve onay isteyen politikalar iki kişi kuralıyla onaya gider. Talep eden kişi kendi talebini onaylayamaz.
4. Bakım penceresi (cron, saat dilimi, dondurma tarihleri) açılınca uygulanır. Önceki paket 7 gün saklanır.
5. Platform noktalarında ilgili ClusterOperator'ın `Available=True`, `Progressing=False`, `Degraded=False` olması beklenir.
6. Gerçek TLS el sıkışması yapılır, sunulan seri numarası beklenenle karşılaştırılır. Uyuşmazsa ya da operatör bozulursa önceki sertifika otomatik geri yüklenir.
7. İşlem yarıda kesilirse motor kaldığı yerden devam eder; adımlar yeniden çalıştırılabilir.

Politika modları: **Otomatik** (pencere açılınca kendiliğinden), **Kuru çalıştırma** (plan üretir, değiştirmez), **Manuel** (operatör başlatır).

## Issuer'lar (CA)

| Tür | Protokol | Not |
|---|---|---|
| Manuel | CSR çıkarılır, PEM elle içe aktarılır | Her CA için geçerli köprü |
| Microsoft AD CS | certsrv web kayıt (NTLM veya basic) | Onay bekleyen istekler yoklanır |
| EJBCA | REST `pkcs10enroll` | İstemci sertifikası veya token |
| HashiCorp Vault | `pki/sign/<rol>` | Token veya AppRole |
| ACME (RFC 8555) | http-01 veya dns-01 (webhook) | Dış yüzlü Route'lar için |

Adaptörler sahte sunucularla test edilmiştir. Gerçek bir CA ile kabul testi üretimden önce yapılmalıdır.

## Roller

| Rol | Yetki |
|---|---|
| İzleyici | Görüntüleme |
| Operatör | Yenileme talebi açma, sertifika içe aktarma, uygulama, geri alma |
| Onaylayıcı | Talepleri onaylama veya reddetme |
| Yönetici | Politika, issuer, LDAP, küme, bildirim ve denetim aktarımı ayarları |

Roller LDAP gruplarına ya da OIDC (tek oturum açma) grup/rol taleplerine eşlenir. Birden fazla grupta olan kullanıcı yetkileri birleşir. LDAP rolleri varsayılan olarak 15 dakikada bir dizinden yeniden okunur (`LDAP_RESYNC_INTERVAL`), gruptan çıkarılan kişi yeniden girmeden yetkisini kaybeder; OIDC rolleri yalnızca girişte yenilenir. Yerel ve LDAP hesapları için isteğe bağlı TOTP, sunucu tarafında iptal edilebilir oturumlar ve boşta kalma zaman aşımı vardır; ayrıntı `docs/security.md` bölüm 4 ve `docs/kullanici-kilavuzu.md` bölüm 8.

## Çalıştırma

Yerelde:

```bash
make deps
make test
AUTH_MODE=local LOCAL_ADMIN_PASSWORD=<parola> make run     # http://127.0.0.1:8080
make demo                                                    # örnek verili demo, http://127.0.0.1:8099
```

Docker:

```bash
docker build -t certrotate:dev .
docker run -p 8080:8080 -v certrotate-data:/data \
  -e LOCAL_ADMIN_PASSWORD=<parola> -e SESSION_SECRET=$(openssl rand -base64 36) \
  -e CERTROTATE_SECRET_KEY=$(python3 -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())") \
  certrotate:dev
```

OpenShift: `helm install certrotate charts/certrotate -n certrotate-system --create-namespace`. Ayrıntılar `docs/operations.md` ve `charts/certrotate/values.yaml` içindedir.

Giriş yaptıktan sonra Ayarlar bölümünden LDAP'i, kümeleri ve issuer'ları tanımlayın. Yerel yönetici hesabı LDAP açıkken de acil durum girişi olarak kalır.

## Küme erişimi

| Yöntem | Kullanım |
|---|---|
| ServiceAccount token | API adresi, token ve CA. Yetkiler `deploy/openshift.yaml` ve Helm chart'ındaki iki ClusterRole ile verilir |
| Kubeconfig | İçerik yapıştırılır ya da dosyadan yüklenir. `exec`, `auth-provider`, dosya yolu ve `insecure-skip-tls-verify` içeren kubeconfig reddedilir |
| Pod içi | CertRotate'in çalıştığı kümenin ServiceAccount'u |

TLS doğrulaması her zaman açıktır. İstenen sayıda küme eklenebilir, hepsi tek envanterde görünür.

## Ayarlar ve gizli bilgiler

Durum varsayılan olarak `DATA_DIR/certrotate.db` (SQLite, WAL) dosyasındadır; `DATABASE_URL=postgresql://...` verilirse PostgreSQL kullanılır (`psycopg`). Token, kubeconfig, LDAP parolası, issuer ve bildirim kimlik bilgileri `CERTROTATE_SECRET_KEY` ile şifrelenerek saklanır ve arayüzde bir daha gösterilmez. Anahtar yoksa veri dizininde 0600 izinli bir dosya üretilir; üretimde anahtarı ortam değişkeniyle vermek ve yedeklemek gerekir.

Önemli ortam değişkenleri: `SESSION_SECRET`, `CERTROTATE_SECRET_KEY`, `LOCAL_ADMIN_USER`, `LOCAL_ADMIN_PASSWORD`, `DATA_DIR`, `DISCOVERY_INTERVAL_SECONDS`, `ENGINE_INTERVAL_SECONDS`, `KUBE_MODE`, `COOKIE_SECURE`, `METRICS_TOKEN`, `PUBLIC_URL`, `ALLOW_SELF_APPROVAL`, `LOG_LEVEL`, `VERIFY_CONNECT_HOST`, `ENABLE_API_DOCS`, `AUDIT_RETENTION_DAYS`, `AUDIT_ARCHIVE_DIR`, `ISSUER_TIMEOUT_SECONDS`, `REQUEST_STUCK_MINUTES`.

## İzleme ve denetim

- `/metrics` yalnızca `METRICS_TOKEN` tanımlıysa ve `Authorization: Bearer` ile açılır. Grafana panosu `monitoring/`, uyarı kuralları Helm chart'ındadır.
- Denetim kaydı hash zincirlidir; arayüzden bütünlük doğrulanır. Syslog, S3/MinIO ve webhook'a aktarılabilir. CSV ve PDF raporlar Denetim sayfasındadır.
- Yenileme olayları ilgili nesne için Kubernetes Event olarak da yazılır.

## Dizin yapısı

```
backend/app/       api, services, domain, adapters (targets, issuers), infra
backend/tests/     birim, adaptör, motor ve API testleri
backend/demo/      örnek verili demo sunucu
frontend/          statik arayüz (TR/EN)
charts/certrotate  Helm chart
deploy/            ham OpenShift manifestleri
bundle/            OLM paketi iskeleti (denenmedi)
monitoring/        Grafana panosu
test/e2e/crc/      OpenShift Local üzerinde çalıştırılacak betikler
docs/              iş analizi, mimari, kılavuz, runbook
```

## Sınırlar

- SQLite'tan PostgreSQL'e geçiş: `python -m app.tools.migrate` (docs/operations.md).
- Varsayılan SQLite tek kopya çalışır. `DATABASE_URL` ile isteğe bağlı PostgreSQL çok kopyaya izin verir (docs/architecture/adr-0004-postgresql.md; kalan kısıtlar orada ve docs/operations.md'de).
- HSM ile anahtar üretimi yoktur.
- Trust bundle yalnızca izlenir; MachineConfig rollout adaptörü yoktur.
- OLM paketi gerçek bir katalogda denenmemiştir.
- Gerçek AD CS, EJBCA, Vault ve OpenShift ortamında kabul testi yapılmadı; bu bileşenler sahte sunucu ve sahte küme ile test edildi.

## Lisans

CertRotate, kullanıcının tercihine göre aşağıdaki iki lisanstan biriyle kullanılabilir:

- Apache License 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT License ([LICENSE-MIT](LICENSE-MIT))

Bu projeye gönderilen katkılar, aksi açıkça belirtilmedikçe aynı iki lisansla sunulmuş sayılır.

Copyright (c) 2026 Mehmet Emin Aslaner

SPDX-License-Identifier: Apache-2.0 OR MIT
