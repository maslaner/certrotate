# CertRotate: Güvenlik

Kapsam: bu mimarideki (FastAPI, SQLite, çerez oturumu, Fernet ile şifreli ayarlar, hash zincirli denetim) uygulama ve Helm/OpenShift dağıtımı. Bağımsız bir güvenlik değerlendirmesi yapılmamıştır; aşağıdaki tablo tasarım düzeyinde bir tehdit modelidir.

## 1. Varlıklar

| Varlık | Nerede | Hassasiyet |
|---|---|---|
| Hedef sertifikaların özel anahtarları | hedef nesne, `certrotate-pending-*` ve `certrotate-prev-*` Secret'ları | Çok yüksek |
| Küme token'ları, issuer ve LDAP bind kimlik bilgileri | SQLite (Fernet ile şifreli) | Yüksek |
| `CERTROTATE_SECRET_KEY`, `SESSION_SECRET`, `METRICS_TOKEN` | Kubernetes Secret, pod ortamı | Çok yüksek |
| Denetim kaydı | SQLite (hash zinciri) | Yüksek (bütünlük) |
| Oturum çerezi | kullanıcı tarayıcısı | Yüksek |

## 2. Tehdit modeli

| Tehdit | Önlem | Kalan risk |
|---|---|---|
| Oturum çalma (XSS, ağ dinleme) | HttpOnly çerez, `COOKIE_SECURE=true`, SameSite, değiştirme isteklerinde CSRF koruması, route'ta TLS ve yönlendirme; oturumlar sunucu tarafında da tutulur (`sid`): kullanıcı veya yönetici iptal edebilir, boşta kalma zaman aşımı ayarlanabilir | Ele geçirilmiş tarayıcıda çerez, iptal edilene kadar kullanılabilir. `COOKIE_SECURE=false` yalnızca yerel geliştirmede olmalı |
| Parola tahmini | LDAP bind, başarısız giriş sınırlaması (IP+kullanıcı), boş parola reddi, isteğe bağlı TOTP ikinci adımı (kod denemeleri de sınırlanır) | Dağıtık saldırı; sınırlama süreç belleğinde, yeniden başlatmada sıfırlanır. LDAP tarafında kilitleme politikası da gerekir |
| Yetkisiz işlem (rol aşımı) | Sunucu tarafı rol denetimi, grup eşleme, talep eden kişi kendi talebini onaylayamaz | Yönetici rolü yüksek yetkilidir; grup üyeliği LDAP'ta yönetilir |
| Depodaki gizli bilgilerin sızması (disk, yedek, PVC) | Token ve kimlik bilgileri Fernet ile şifreli; özel anahtar veritabanına yazılmaz | Yedek ile birlikte anahtar da çalınırsa şifre çözülür. Anahtar ve yedek ayrı saklanmalı |
| Denetim kaydının değiştirilmesi | Hash zinciri; zincir doğrulaması bozulmayı gösterir | Veritabanına yazabilen saldırgan tüm zinciri yeniden hesaplayabilir. Bütünlük için kaydı SIEM'e dışa aktarın, zincirin son hash'ini harici saklayın |
| Aşırı yetkili ServiceAccount | Okuma ve yazma rolleri ayrı, yazma isteğe bağlı (`rbac.write`), Role ile uygulama namespace'i sınırlı, `configmaps` yalnızca `openshift-config` | Küme genelinde `secrets get/list/patch` gerekir; pod ele geçirilirse tüm Secret'lar okunabilir ve yazılabilir |
| Pod ele geçirilmesi | restricted-v2 uyumlu: root değil, tüm yetkiler düşürülmüş, seccomp RuntimeDefault, salt okunur kök dosya sistemi, ağ çıkışı NetworkPolicy ile sınırlı | NetworkPolicy IP tabanlıdır ve varsayılan olarak kapalıdır (`networkPolicy.enabled=false`); açılmalı |
| Kötü niyetli ya da hatalı sertifika içe aktarma | Açık anahtar eşleşmesi, SAN eşitliği, kalan süre ve zincir doğrulaması, TLS el sıkışmasıyla seri doğrulama, otomatik geri alma | Güvenilir CA'nın yanlış sertifika vermesi engellenemez |
| Metriklerden bilgi sızması | `METRICS_TOKEN` yoksa 404, varsa Bearer zorunlu | Metrik etiketleri küme, namespace ve nesne adlarını içerir |
| Tedarik zinciri | CI'da Trivy taraması, tag'de cosign keyless imza ve SBOM, Dependabot | İmzanın dağıtımda doğrulanması (admission politikası) bu depoda yoktur |
| Günlüklerden sızma | Özel anahtar ve token yazılmaz | Kullanıcı adları ve nesne adları günlüktedir |

## 3. Korunmayanlar

Bunlar bilinçli sınırlardır; risk kabulü için belgelenmelidir.

- SQLite tek düğümdür: yüksek erişilebilirlik yoktur, tek yazar, tek PVC. Disk kaybı yedek yoksa veri kaybıdır. İsteğe bağlı PostgreSQL ve kiralama tabanlı lider seçimi vardır (ADR-0004); PostgreSQL'in kendi HA ve yedeği ayrıca kurulmalıdır.
- `CERTROTATE_SECRET_KEY` ortam değişkeni olarak podda durur. Pod'a `exec` yetkisi olan, `Secret` okuyabilen veya düğüme erişen biri anahtarı alabilir. KMS/HSM entegrasyonu yoktur.
- Anahtar döndürme yarı elle yapılır; eski anahtarla şifreli kayıtlar için otomatik yeniden şifreleme sözleşmede yoktur (runbook bölüm 7).
- Küme geneli `secrets` erişimi vardır; kapsam etiketi ile daraltma uygulamada sağlanıyorsa kullanılmalı, RBAC düzeyinde zorlanmaz.
- Denetim zinciri sahte değiştirmeyi kanıtlar, silinmeye karşı harici bir çapa olmadan koruma vermez.
- Brute force sayacı süreç belleğindedir ve tek kopyaya bağlıdır.
- `AUTH_MODE=local` tek yönetici parolasıdır; üretimde kullanmayın.
- Sürüm 0.1 için sızma testi, bağımsız kod incelemesi ve yük testi yapılmamıştır.
- Slack webhook URL (`SLACK_WEBHOOK_URL`) Secret içindedir; URL bilen herkes kanala mesaj gönderebilir.
- LDAP `nested_groups` gerçek Active Directory'de, OIDC Keycloak dışındaki sağlayıcılarda ve TOTP QR kodunun gerçek telefon uygulamasıyla okutulması denenmedi (bölüm 4).
- Oturum iptali `sid` taşımayan eski token'ları kapsamaz; yönetici zorunluluğu SSO kullanıcılarını kapsamaz.

## 4. Kimlik doğrulama ayrıntıları (0.5.0)

Bu bölüm neyin gerçekten sınandığını da yazar; sınanmayanlar açıkça belirtilmiştir.

### 4.1 LDAP: TLS, yönlendirme, sorgu

- `ldaps://` ve StartTLS'te sertifika ve **ana makine adı** doğrulanır (`verify=true`, varsayılan). Özel CA için `ca_pem` verilir. Doğrulama hatası ya da StartTLS yükseltmesinin başarısız olması bağlantıyı **düz metne düşürmez**, giriş reddedilir. İstemciye yalnızca genel bir "dizine ulaşılamadı ya da sertifikası reddedildi" iletisi gider; asıl neden denetim kaydındadır.
- ldap3 kütüphanesinin Python 3.13'te kullandığı eski `match_hostname` kopyası IP adresiyle bağlanmayı (IP SAN) her zaman reddediyordu; `infra/ldap.py` bunu yalnızca IP SAN karşılaştırması için düzeltir. DNS adı kuralları kütüphanede kalır.
- Yönlendirmeler (referral) izlenmez (`auto_referrals=False`); bind parolası başka bir sunucuya gönderilmez.
- Kullanıcı filtresinde `{username}` (yazılan metin), `{local}` (`@` öncesi ya da `DOMAIN\` sonrası) ve `{domain}` kullanılır; hepsi kaçışlıdır. sAMAccountName ve UPN ile girişe izin veren örnek: `(&(objectClass=user)(|(sAMAccountName={local})(userPrincipalName={username})))`. **`{local}` alan adını yok sayar**: `ayse@baska.alan` da `ayse` olarak aranır. Alan adının eşleşmesi gerekiyorsa filtrede yalnızca `userPrincipalName={username}` kullanın.
- Grup arama sayfalıdır (RFC 2696, sayfa 500); sunucu sınırı olan dizinlerde tüm gruplar gelir.
- **İç içe gruplar** (`nested_groups`, `group_base`): Active Directory için `(&(objectClass=group)(member:1.2.840.113556.1.4.1941:=<kullanıcı DN>))` sorgusu grup tabanında çalıştırılır; `memberOf` ile gelenlere eklenir. **Gerçek bir Active Directory'ye karşı ÇALIŞTIRILMADI.** Birim testlerinde ldap3 MOCK dizini kullanılır ve eşleştirme kuralı test kodu içinde taklit edilir (döngü, iki seviyeli yuva, kaçışlı DN denenir); bu, sorgunun doğru kurulduğunu ve yanıtın doğru işlendiğini gösterir, AD'nin kuralı böyle değerlendirdiğini göstermez. OpenLDAP bu kuralı bilmez. AD'nin birincil grubu (`primaryGroupID`) ve çok büyük gruplarda `MaxValRange` davranışı ele alınmamıştır.
- Gerçek dizin sınaması: yerel OpenLDAP (slapd) üzerinde LDAPS, StartTLS, yanlış CA, ana makine adı uyuşmazlığı ve `verify=false` ayrımı `backend/tests/test_ldap_real.py` ve `test/e2e/ldap/run.sh` ile denenir.

### 4.2 Tek oturum açma (OIDC)

- Yetkilendirme kodu akışı, **PKCE (S256)**, `state` ve `nonce`. Akış durumu (`state`, `nonce`, doğrulayıcı) imzalı, 10 dakikalık, HttpOnly ve `SameSite=Lax` bir çerezde (`cr_oidc`, yol `/api/auth/oidc`) tutulur; kimlik sağlayıcıdan dönüş başka bir site olduğu için `Strict` kullanılamaz. Çerez yoksa ya da `state` uyuşmazsa giriş reddedilir (başka tarayıcıda başlatılmış girişin bu tarayıcıya iliştirilmesi engellenir). Oturum çerezi `Strict` kalır.
- ID token doğrulaması (PyJWT): imza JWKS ile (`kid` ile; bilinmeyen `kid` için anahtarlar en çok 30 sn'de bir yenilenir), yalnızca asimetrik algoritmalar (RS/PS/ES/EdDSA; `none` ve `HS*` reddedilir), `iss` (keşif belgesindeki issuer ile aynı olmalı), `aud` (birden çok değerde `azp` zorunlu), `exp`, `iat`, `sub` zorunlu, 60 sn saat payı, `nonce` eşleşmesi. Access ve refresh token saklanmaz.
- Grup/rol talebi `groups_claim` ile okunur (noktalı yol: `realm_access.roles`), kimlik belirtecinde yoksa userinfo uç noktasına bakılır. Grup yolları (`/ekip/yoneticiler`) tam yol ya da son bölümle eşleşir. LDAP ile aynı sözleşme: hiç eşleme yoksa herkes izleyici; eşleme varsa ve hiçbiri tutmuyorsa giriş reddedilir.
- İstemci sırrı Fernet ile şifreli saklanır, API'den geri okunamaz. Issuer `https://` olmalıdır (yalnızca `localhost`/`127.0.0.1` için `http://` kabul edilir).
- Yerel yönetici hesabı (kırılma camı) SSO açıkken de çalışır; giriş sayfasında "veya yerel hesapla" altında durur.
- Çıkış (0.6.1): sağlayıcının keşif belgesinde `end_session_endpoint` varsa giriş sırasında ID token şifreli (`kv`, anahtar `oidc-idt:<sid>`, oturum süresi kadar, süresi dolanlar her girişte süpürülür) saklanır ve `POST /api/auth/logout` yanıtı `logout_url` döner (`id_token_hint`, `client_id`, `post_logout_redirect_uri` = uygulamanın kökü, `PUBLIC_URL` varsa o). Tarayıcı bu adrese yönlendirildiğinde sağlayıcıdaki oturum da kapanır; **`post_logout_redirect_uri` değerinin sağlayıcıda izinli olması gerekir** (Keycloak: "Valid post logout redirect URIs"). Sağlayıcı bu uç noktayı bildirmiyorsa, token yoksa ya da sağlayıcıya ulaşılamıyorsa yanıt eskisi gibi `{"ok": true}` kalır ve yalnızca CertRotate oturumu sonlanır. Gerçek sağlayıcıyla yalnızca sahte (mock) sağlayıcı testleri yapıldı; Keycloak e2e betiği henüz logout'u kapsamıyor.
- SSO kullanıcılarının rolleri yalnızca giriş sırasında yenilenir (aşağıda 4.7): kimlik sağlayıcıda grubu değişen kişi, yeniden girene ya da oturumu iptal edilene kadar eski rollerle çalışır.
- **Gerçek Keycloak 26.0** (Docker) ile uçtan uca sınandı: `test/e2e/oidc/run.sh`. Microsoft Entra ID, Okta, ADFS ile **sınanmadı**; grup talebinin biçimi (Entra'da grup nesne kimlikleri, 200+ grupta "overage") sağlayıcıya göre değişir.

### 4.3 İki adımlı doğrulama (TOTP)

- RFC 6238 (HMAC-SHA1, 6 hane, 30 sn); RFC ek B vektörleri testte doğrulanır. ±1 adım (±30 sn) saat farkı kabul edilir. **Tekrar koruması**: kabul edilen en son adım saklanır, aynı ya da daha eski adımın kodu reddedilir.
- Sır Fernet ile şifreli saklanır; kurtarma kodları (10 adet) tuzlu PBKDF2 ile özetlenir, her biri bir kez geçerlidir. Kod denemeleri başarısız giriş sınırlamasına tabidir (5 hata / 5 dk).
- Yalnızca CertRotate'in kendi doğruladığı hesaplar için (yerel ve LDAP). SSO kullanıcıları ikinci adımı kimlik sağlayıcıda kurar.
- **Yönetici için zorunlu kılma** (Ayarlar > Güvenlik): kurulumu yapmamış yönetici yalnızca profil sayfasına ve `/api/auth/*` uçlarına erişir. Kapatma yönetici için reddedilir. Cihazını ve kodlarını kaybeden kullanıcıyı başka bir yönetici sıfırlar (`DELETE /api/admin/users/{kaynak}/{kullanıcı}/totp`). Tek yönetici kaldıysa ve kilitlendiyse: SSO yöneticisi ya da kırılma camı hesabı yoksa veritabanında `DELETE FROM kv WHERE key='totp:local:admin'` ile sıfırlanır (yetkili erişim gerekir).
- QR kodu sunucuda, çevrimdışı çalışan küçük bir saf-Python kodlayıcıyla (bayt modu, düzey M, sürüm 1-10) üretilir; çıktı referans `qrcode` kütüphanesinin aynı maske için ürettiği matrisle karşılaştırılmıştır. Gerçek bir telefon uygulamasıyla okutma denenmedi; QR okunamazsa sayfada anahtar ve `otpauth://` bağlantısı da gösterilir.

### 4.4 Oturumlar

- Giriş `sid` talepli JWT üretir ve `sessions` tablosuna satır yazar. Her istekte satır denetlenir: iptal edilmiş, süresi dolmuş ya da `idle_timeout_minutes` kadar hareketsiz oturum 401 (`auth.session_revoked`) döner. Çıkış satırı iptal eder (JWT'nin kendisi çıkıştan sonra da geçersizdir).
- Kullanıcı kendi oturumlarını listeler, tek tek iptal eder ya da "her yerden çıkış" yapar; yönetici herkesin oturumlarını listeler ve kullanıcı bazında iptal eder. Hepsi denetim kaydına yazılır.
- `sid` taşımayan token'lar (yükseltmeden önce verilenler, Bearer ile elle üretilenler) varsayılan olarak süreleri dolana kadar çalışır ama artık iptal edilebilir (0.6.1): kullanıcı satırındaki `tokens_valid_after` damgası, "her yerden çıkış", yönetici "oturumları iptal et", TOTP sıfırlama, kullanıcıyı devre dışı bırakma ve dizin eşitlemesinde rolün düşmesi/kalkması sırasında şimdiki zamana ayarlanır; `iat` değeri damgadan küçük ya da eşit olan `sid`'siz JWT 401 `auth.session_revoked` alır (aynı saniyede verilmiş önceki token da dahil: fail closed). `sid`'li oturumlar satırlarıyla yönetilir, damgadan etkilenmez. Ayarlar > Güvenlik'te (yalnızca API: `PUT /api/settings/security`, `reject_legacy_tokens`, varsayılan `false`) açılırsa `sid`'siz her oturum JWT'si 401 `auth.legacy_token_rejected` alır; API belirteçleri (`crt_`) etkilenmez. `"her yerden çıkış"` isteği `except_current` ile ve çağıran `sid`'siz bir token kullanıyorsa damga atılmaz (kendi token'ını da öldürürdü); yanıttaki `legacy_tokens_ended` bunu bildirir.
- Bu tablo yönetici-erişimli veritabanında düz durur; veritabanına yazabilen saldırgan oturum açabilir (JWT imza anahtarına da erişmiyorsa yalnızca iptali geri alabilir).

### 4.5 Kullanıcılar bölümü (yalnızca yönetici)

- `users` tablosu (ilk kullanımda `CREATE TABLE IF NOT EXISTS`) her başarılı girişte yazılır: kullanıcı adı, kaynak (`local`/`ldap`/`oidc`), son girişteki roller ve gruplar, `mail` (dizin verirse), ilk/son giriş, giriş sayısı, `disabled` bayrağı. Kimlik `(kaynak, küçük harfli kullanıcı adı)`'dır; `AYSE` yazarak devre dışı bırakma atlatılamaz. LDAP'ta aynı DN'e giden farklı yazımlar (`ayse`, `ayse@corp.test`) devre dışı bırakmada birlikte ele alınır.
- Devre dışı bırakma: şifre doğru olsa bile giriş `403 auth.user_disabled` ile reddedilir (parola yanlışsa dışarıya durum sızmaz, olağan hata döner), her istekte de denetlenir (eski `sid`'siz token dahil), açık oturumlar ve kullanıcının API belirteçleri iptal edilir. Yerel kırılma camı yöneticisi (`LOCAL_ADMIN_USER`, parola tanımlıyken) asla devre dışı bırakılamaz (`users.break_glass`); etkin son yönetici devre dışı bırakılamaz (`users.last_admin`).
- Dizin gezintisi `user_filter` şablonundan türetilir (`{username}` yerine `*`), arama metni `escape_filter_chars` ile tek parça kaçışlanır (en çok 100 karakter, denetim karakteri 422), RFC 2696 sayfalama ile en çok 2000 kayıt okunur; daha fazlası ya da sunucunun kendi sınırı "daha fazla sonuç var" olarak işaretlenir. Sayfa başına en çok 200. Servis hesabı salt okunur kullanılır; her arama `users.directory_search` olarak denetlenir. İç içe grup (`nested_groups`) açıksa yalnızca gösterilen sayfa için çözülür (gerçek AD'de denenmedi).
- Yetki sürücüsü salt okunurdur: rol başına hangi grubun yetkiyi verdiği, tanımlı grup kalıpları ve eşleme son girişten sonra değiştiyse uyarı.

### 4.6 API belirteçleri

- `Authorization: Bearer crt_<kimlik>_<gizli>`. Yalnızca yönetici ve operatör oluşturur; rol, sahibinin yetkilerinin alt kümesi olmalı (`token.role_exceeds`); son kullanma zorunlu, en çok 365 gün; isteğe bağlı CIDR izin listesi (en çok 20, istemci adresi `request.client.host`; ters vekil arkasında `--proxy-headers` ve güvenilir vekil ayarı gerekir); kullanıcı başına en çok 25 etkin belirteç.
- Gizli kısım 256 bit rastgeledir ve yalnızca tuzlu SHA-256 özeti saklanır (`api_tokens`); düz metin oluşturma yanıtında bir kez görünür. Kimlik doğrulama sabit zamanlı karşılaştırır; süre/iptal/adres ayrıntısı yalnızca gerçek gizli kısmı bilene gösterilir (`auth.token_expired|revoked|ip_denied`), aksi `auth.token_invalid`.
- Her istekte sahibin **güncel** durumu okunur: sahip devre dışıysa ya da son girişteki rolleri artık belirtecin rolünü kapsamıyorsa `403 auth.token_owner_denied`. Belirteç hiçbir zaman sahibinin yetkisini aşamaz ve yeni belirteç, oturum ya da iki adımlı doğrulama (`/api/auth/*`, belirteç oluşturma/iptal) yönetemez (`token.not_allowed`).
- Hatalı denemeler istemci adresi başına sınırlanır (`tok|<ip>`, 5 dakikada 20; aşılırsa 429 ve `Retry-After`, o adresteki geçerli belirteç de bekler). Her hata `token.auth_failed` (yalnızca kimlik, gizli kısım değil), oluşturma/iptal `token.created|revoked`, belirteçle yapılan her değiştirici istek `token.request` olarak denetlenir (GET'ler yazılmaz). `last_used_at`/`last_used_ip` en çok 30 sn'de bir güncellenir.
- CSRF: başlık yalnızca çerez oturumu için istenir; `Authorization` başlığıyla gelen istekler (oturum JWT'si dahil) CSRF dışıdır, çünkü tarayıcı bu başlığı kendiliğinden eklemez. Yönetici belirteçleri `totp_enforce_admin` ve boşta kalma zaman aşımına tabi değildir (oturum değildir); bu yüzden yönetici belirteci kısa süreli ve adres kısıtlı verilmelidir.
- Sınırlar: belirteç rolü sahibin `users` satırındaki rolüyle karşılaştırılır. LDAP kullanıcılarında bu satır en geç `LDAP_RESYNC_INTERVAL` (900 sn) içinde dizinden tazelenir (4.7); OIDC kullanıcılarında yalnızca girişte tazelenir, yani kimlik sağlayıcıda rolü düşen ama yeniden giriş yapmayan biri için belirteç, bir sonraki girişe kadar eski rolün altkümesinde çalışır.

### 4.7 Rol tazeliği: dizin eşitlemesi (0.6.1)

Roller eskiden giriş anında JWT'ye ve `users` satırına yazılıyor, sonra yenilenmiyordu: LDAP'ta gruptan çıkarılan ya da silinen kişi yeniden girene kadar eski yetkilerle çalışıyordu (API belirteçleri de eski sahip rolünü taşıyordu). Şimdi:

- Zamanlayıcıdaki `directory-resync` işi (yalnızca lider kopya; `LDAP_RESYNC_INTERVAL` sn, varsayılan 900, `0` = kapalı) `users` tablosundaki devre dışı olmayan her `ldap` kaynaklı kullanıcıyı servis hesabıyla, girişteki kullanıcı filtresi, taban ve grup işleme (iç içe gruplar dahil) ile arar, satırı (roller, gruplar, görünen ad, e-posta, DN) günceller. Yönetici `POST /api/admin/users/resync` ile aynı işi hemen çalıştırır ve sayıları alır.
- `sid`'li LDAP/OIDC oturumlarında her istekte rol olarak JWT'dekiler değil `users` satırındaki güncel roller kullanılır; düşürme bir sonraki istekte geçerli olur, yeniden giriş gerekmez. (Yükseltme de aynı şekilde bir sonraki istekte geçerli olur.) Satırın rolü boşsa 403 `auth.roles_revoked`.
- Roller küçülürse `sid`'siz token'lar için damga atılır. Kullanıcı hiçbir izinli role eşlenmiyorsa ya da dizinden kaybolduysa: satırın rolleri boşaltılır, tüm oturumlar iptal edilir, damga atılır, API belirteçleri `403 auth.token_owner_denied` verir (belirteç iptal edilmez; roller geri gelirse çalışır).
- Dizine ulaşılamazsa (bağlantı, TLS, bind) hiçbir şey değişmez; kesinti başına günlüğe bir uyarı ve bir `users.resync_failed` denetim kaydı yazılır, dizin dönünce sayaç sıfırlanır. Süzgeç ya da taban yanlış yapılandırıldığında kitlesel yetki silmeyi önlemek için, en az 5 bilinen kullanıcı varken hiçbiri bulunamazsa işlem `users.resync_aborted` ile iptal edilir ve hiçbir şey değiştirilmez. Süzgecin birden çok kayıt döndürdüğü kullanıcılar atlanır.
- Denetim: rol/grup değişimi `users.resync_changed` (önce/sonra roller, eklenen/çıkarılan gruplar), yetkinin tamamen kalkması `users.resync_denied` (neden `no_role` ya da `not_found`, iptal edilen oturum ve durdurulan belirteç sayısı), yönetici çalıştırması her zaman `users.resync` özeti, hata `users.resync_failed`.
- Sınırlar: OIDC kullanıcılarının dizini yoktur, rolleri yalnızca girişte tazelenir. Yerel hesaplar etkilenmez. Yeni rolü olan ama hiç girmemiş kişi satırda yoktur. Eşitleme gerçek bir LDAP/AD'ye karşı değil, ldap3 MOCK dizinine karşı sınandı. Eşitleme işi dizindeki tüm bilinen kullanıcılar için kullanıcı başına bir arama yapar (binlerce kullanıcıda tur süresi uzar; aralığı buna göre ayarlayın).

## 5. Sertleştirme kontrol listesi

1. `networkPolicy.enabled=true`, her kategori için CIDR verildi.
2. `COOKIE_SECURE=true`, route TLS kurumsal sertifikayla.
3. Secret harici bir kasadan (`secret.existingSecret`), Secret'a erişim RBAC ile sınırlı.
4. `CERTROTATE_SECRET_KEY` ve veritabanı yedeği ayrı kasalarda.
5. Yalnızca gereken kümelerde `rbac.write=true`.
6. Denetim kaydı SIEM'e aktarılıyor; yedekten geri yükleme tatbikatı yapıldı.
7. İmaj `cosign verify` ile doğrulanıyor:
   ```bash
   cosign verify ghcr.io/example/certrotate:X.Y.Z \
     --certificate-identity-regexp 'https://github.com/example/certrotate/.github/workflows/ci.yml@refs/tags/v.*' \
     --certificate-oidc-issuer https://token.actions.githubusercontent.com
   ```
8. LDAP bağlantısı `ldaps://` ve CA doğrulamasıyla; LDAP tarafında hesap kilitleme politikası var.
9. Yöneticiler için TOTP zorunlu (Ayarlar > Güvenlik) ya da SSO'da kimlik sağlayıcıda çok adımlı doğrulama; boşta kalma zaman aşımı ayarlı.
10. SSO kullanılıyorsa istemci sırrı döndürme planı var, yönlendirme URI'si yalnızca CertRotate adresini içeriyor (joker yok).
11. `LDAP_RESYNC_INTERVAL` açık (varsayılan 900 sn); SSO kullanılıyorsa rollerin yalnızca girişte tazelendiği bilinerek kısa `JWT_TTL_SECONDS` ve boşta kalma zaman aşımı ayarlı. Yükseltme sonrası eski token'lar bitince `reject_legacy_tokens` açıldı.
