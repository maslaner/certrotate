# CertRotate: Yazılım mimarisi

## 1. İlk sürümün zayıf noktaları ve çözüm durumu

İlk sürüm hızlı bir kanıtlama (PoC) olarak yazıldı. Aşağıdaki tablodaki her satır 0.3 sürümünde uygulanmıştır; "Çözüm" sütunu gerçekleştirilen tasarımı anlatır.

| Konu | Sorun | Çözüm |
|---|---|---|
| Durum | JSON dosyası, kilitleme tek süreçle sınırlı, sorgulanamıyor | SQLite (WAL) arkasında depo arayüzü; sonra PostgreSQL |
| Gizli bilgiler | Token, kubeconfig, LDAP parolası düz JSON | Uygulama anahtarıyla (Fernet) şifreleme |
| Oturum | JWT tarayıcı belleğinde, XSS'te çalınabilir | HttpOnly + SameSite çerez, değiştirme isteklerinde CSRF başlığı |
| Yetki | İki rol | Dört rol, grup eşleme, küme bazlı kapsam |
| Katmanlama | Tek dosyada yönlendirme, iş mantığı ve küme erişimi iç içe | Katmanlı paket yapısı (aşağıda) |
| Yenileme | İstek içinde senkron çalışır | Arka plan motoru, idempotent faz makinesi, iş kuyruğu |
| Denetim | Düz dosya, değiştirilebilir | Hash zincirli kayıt, doğrulama ve dışa aktarma |
| Gözlem | Yok | /metrics, yapılandırılmış günlük, Kubernetes Event |

## 2. Mantıksal mimari

```
 Tarayıcı (SPA, TR/EN)
        │  HTTPS, çerez oturumu
 ┌──────▼──────────────────────────────────────────────┐
 │ API katmanı (FastAPI): auth, certificates, policies, │
 │ approvals, settings, audit, reports, metrics         │
 ├──────────────────────────────────────────────────────┤
 │ Servisler: Discovery, RotationEngine, Approvals,     │
 │ Notifier, AuditService, ReportService, Scheduler     │
 ├──────────────────────────────────────────────────────┤
 │ Alan modeli: Certificate, Policy, Phase, Window      │
 ├───────────────┬──────────────────┬───────────────────┤
 │ Target        │ Issuer           │ Altyapı           │
 │ adaptörleri   │ adaptörleri      │ KubeClient, Repo  │
 │ route, secret,│ manual, adcs,    │ (SQLite), Crypto, │
 │ platform      │ ejbca, vault,    │ LDAP, Mail/HTTP   │
 │               │ acme             │                   │
 └───────────────┴──────────────────┴───────────────────┘
        │                 │
  OpenShift API     Kurumsal CA
```

Bağımlılık yönü yukarıdan aşağıya doğrudur. Alan modeli altyapıyı bilmez. Adaptörler arayüz (Protocol) ile tanımlanır, böylece yeni CA veya sertifika noktası eklemek tek dosyadır.

## 3. Paket yapısı

```
backend/app/
  main.py              uygulama kurulumu
  config.py            ortam ayarları
  api/                 yönlendiriciler ve bağımlılıklar
  domain/              sertifika modeli, fazlar, politika eşleme, bakım penceresi
  services/            discovery, rotation, approvals, notifier, audit, reports, scheduler
  adapters/targets/    route, secret, platform
  adapters/issuers/    base, manual, adcs, ejbca, vault, acme
  infra/               kube, db, crypto, ldap, http
```

## 4. Faz makinesi

```
Discovered → Scheduled → PendingCA → Issued → AwaitingApproval → Waiting(pencere)
          → Applying → Verifying → Active
Hata dalları: Failed, RolledBack
```

Kurallar:
- Her geçiş depoda tek işlemde (transaction) kaydedilir; motor yeniden başlasa kaldığı yerden devam eder.
- Faz işleyicileri idempotenttir (aynı fazı iki kez çalıştırmak zarar vermez).
- Hata durumunda neden `error` alanına yazılır, geri alma yalnızca saklanan önceki paketle yapılır.
- Eski özel anahtar yeniden kullanılmaz; anahtar yalnızca hedefte ve geçici Secret'ta bulunur.

## 5. Veri modeli (özet)

| Tablo | İçerik |
|---|---|
| `settings` | LDAP, bildirim kanalları, dışa aktarma (hassas alanlar şifreli) |
| `clusters` | Bağlantı bilgisi (şifreli), kapsam etiketi |
| `issuers` | Tür, yapılandırma, kimlik bilgisi (şifreli) |
| `policies` | Seçici, issuer, renewBefore, anahtar algoritması, pencere, onay, mod |
| `cert_state` | Sertifika başına faz, plan, önceki paket referansı, hata |
| `requests` | Yenileme talepleri: talep eden, issuer talep kimliği, durum |
| `approvals` | Talep, onaylayan, karar, zaman |
| `notifications_sent` | Aynı eşik için tekrar bildirim engeli |
| `audit` | Zincirli kayıt (önceki hash, hash) |

## 6. Güvenlik mimarisi

- Kimlik doğrulama: LDAP bind, çerez oturumu (HttpOnly, Secure, SameSite=Strict), başarısız giriş sınırlaması.
- Yetkilendirme: rol bazlı, her uçta sunucu tarafında zorunlu. Talep eden kişi kendi talebini onaylayamaz.
- Gizli bilgiler: uygulama anahtarı ortamdan (`CERTROTATE_SECRET_KEY`) gelir, yoksa veri dizininde 0600 dosyada üretilir. Üretimde ortam/Secret önerilir.
- Küme erişimi: ayrı ServiceAccount, yazma yetkileri ayrı ClusterRole, TLS doğrulaması her zaman açık.
- Günlük: özel anahtar ve token hiçbir zaman yazılmaz.
- CA trafiği: yalnızca issuer'da tanımlı adreslere, NetworkPolicy ile sınırlı.

## 7. Dağıtım topolojileri

1. Küme içi: Deployment + PVC (SQLite) ya da PostgreSQL; ServiceAccount ile yönetilen küme.
2. Küme dışı: Docker/VM üzerinde, hedef kümelere kubeconfig veya ServiceAccount token ile bağlanır.
3. Çoklu küme: tek örnek birden fazla kümeyi yönetir; kümeler arası ayrım veritabanında küme kimliğiyle yapılır.

Yüksek erişilebilirlik: PostgreSQL ile çok kopya çalışabilir (lider seçimi, istek kiralaması ve fencing; ADR-0004). Varsayılan SQLite tek kopyadır.

## 8. Test stratejisi

| Katman | Yöntem |
|---|---|
| Alan modeli, politika, pencere | Birim testi (tablo tabanlı) |
| Adaptörler | Sahte HTTP sunucusu ile sözleşme testi (AD CS, EJBCA, Vault, ACME) |
| Motor | Sahte küme + sahte issuer ile faz makinesi senaryoları, hata ve geri alma |
| API | İstek bazlı testler, rol matrisi |
| Arayüz | Uçtan uca tarayıcı testi (Playwright) |
| Gerçek ortam | OpenShift Local (CRC) üzerinde kabul betiği |

Gerçek AD CS, EJBCA ve OpenShift ortamı bu geliştirme ortamında yoktur; adaptörler sahte sunucularla doğrulanır, üretim öncesi test CA'sında kabul testi zorunludur.
