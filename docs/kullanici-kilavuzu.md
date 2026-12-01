# CertRotate kullanıcı kılavuzu

## 1. İlk kurulum sırası

1. Yerel yönetici hesabıyla giriş yapın.
2. **Ayarlar > Kümeler**: bir OpenShift kümesi ekleyin ve bağlantıyı test edin. Test, sürümü ve gerekli yetkileri (secret, route, ingress, deployment, clusteroperator) listeler.
3. **Ayarlar > LDAP** (dizin) ya da **Ayarlar > Tek oturum açma** (OIDC): bilgileri girin, dört rol için grupları eşleyin, **Test**'i çalıştırın, sonra etkinleştirin. Yerel yönetici hesabı acil durum girişi olarak kalır. Ardından **Profil ve güvenlik** sayfasından kendiniz için iki adımlı doğrulamayı kurun (bölüm 8).
4. **Ayarlar > Issuer'lar**: kullanacağınız CA'yı ekleyip test edin. CA yoksa hazır gelen "Manuel" issuer ile başlayabilirsiniz.
5. **Bildirimler**: en az bir kanal ve bir kural tanımlayın.
6. **Politikalar**: önce "Kuru çalıştırma" modunda bir politika yazın, etkisini önizleyin ve plan çıktılarını inceleyin. Sonra modu "Otomatik" yapın.

## 2. Kümeye erişim yöntemleri

**ServiceAccount token (önerilir).** Hedef kümede sınırlı yetkili bir hesap oluşturun:

```bash
oc apply -f deploy/openshift.yaml            # rolleri ve hesabı oluşturur
oc create token certrotate -n certrotate-system --duration=8760h
```

API adresini, token'ı ve API sunucusunun CA sertifikasını forma girin. TLS doğrulaması kapatılamaz.

**Kubeconfig.** İçeriği yapıştırın ya da dosyadan yükleyin. Sertifika ve token gömülü olmalıdır. `exec`, `auth-provider`, dosya yolu ve `insecure-skip-tls-verify` içeren kubeconfig sunucuda komut çalıştırma ve doğrulamayı atlama riski taşıdığı için reddedilir.

**Pod içi.** CertRotate hedef kümede çalışıyorsa seçilir.

Yalnızca izleme yapmak istiyorsanız okuma rolünü (`certrotate-discovery`) verip yazma rolünü (`certrotate-rotate`) vermeyin.

## 3. Günlük kullanım

**Dashboard.** Sağlık durumu, kalan süre dağılımı, 12 aylık bitiş takvimi, yönetim kapsamı, açık talepler ve son işlemler. Üstteki küme seçicisi tüm sayfaları tek kümeye daraltır.

**Sertifikalar.** Tüm envanter. Satıra tıklayınca konu, SAN, veren, seri, anahtar, zincir durumu, kullanım yeri, sahip ve geçmiş görünür. "Yalnızca izlenen" etiketi OpenShift'in kendisinin yönettiği sertifikaları gösterir.

**Sahiplik.** Sırasıyla `certrotate.io/owner` annotation'ı, namespace'in `owner` etiketi, Route'un `openshift.io/requester` annotation'ı. Bulunamazsa "unknown". Sahibi bilinmeyenleri Dashboard'da görürsünüz.

**Hariç tutma.** Bir nesneye `certrotate.io/ignore=true` annotation'ı ekleyin; CertRotate ona hiçbir değişiklik yapmaz.

### Sistem ve sistem dışı sertifikalar

Sertifika seçtiğiniz ya da listelediğiniz her yerde (Sertifikalar, Pano, yenileme sihirbazı, yenileme kuyruğu, politika önizlemesi, zamanlama) "Sistem dışı (n)" düğmesi bulunur. Basılıyken OpenShift ve Kubernetes'in kendi sertifikaları gizlenir, yalnızca uygulama ve kullanıcı sertifikaları kalır. Sertifikalar ve Pano'da Tümü / Sistem dışı / Sistem seçenekleri vardır. Seçiminiz tarayıcıda hatırlanır ve adres satırında `sys=user` (ya da `sys=system`) olarak yer alır; bağlantıyı paylaşırsanız karşı taraf aynı görünümü görür. Varsayılan "Tümü"dür.

Bir sertifika şu durumlarda "Sistem" sayılır ve rozet taşır (nedeni rozetin üzerine gelince ve sertifika sayfasında yazar):
- Ad alanı Ayarlar > Sistem sertifikaları listesindeki bir ada uyuyorsa (varsayılan `openshift`, `openshift-*`, `kube-*`; `default` kullanıcı ad alanıdır).
- Platform kaydıysa: API sunucusu, konsol/OAuth, image registry, IngressController varsayılan sertifikası, güven paketi.
- Route, Ingress, Secret ya da ad alanı üzerinde `certrotate.io/system: "true"` etiketi ya da ek açıklaması varsa. `"false"` değeri, `openshift-*` içindeki bir sertifikayı bile sistem dışı sayar; nesnedeki değer ad alanındakinden önceliklidir.

Liste yöneticiler tarafından Ayarlar > Sistem sertifikaları sekmesinden düzenlenir (ya da `SYSTEM_NAMESPACE_PREFIXES` ortam değişkeniyle başlangıçta verilir). Kaydetmeden önce önizleme kaç sertifikanın sistem, kaçının sistem dışı olacağını gösterir. API'de aynı ayırım `scope=user|system|all` parametresiyle yapılır.

### Arama (komut paleti)

Her sayfada **Ctrl+K** (macOS'ta Cmd+K) ya da üst çubuktaki arama düğmesi (dokunmatik cihazlar için) bir arama penceresi açar. Sertifikaları (ad, ad alanı, ana makine adı, seri numarası, sahip, etiket), yenileme taleplerini (talep kimliği, sertifika), politikaları, sertifika vericileri ve kümeleri arar; sayfalara ve eylemlere ("Ayarlar'a git", "Yeni yenileme") götürür. Sonuçlar gruplanır ve her grupta en çok 5 kayıt gösterilir. Yukarı/Aşağı ile gezilir, Enter açar, Esc kapatır; yazarken 180 ms beklenir ve en az 2 karakter gerekir. Yalnızca rolünüzün görebildiği öğeler çıkar: "Ayarlar" ve ayar sekmeleri yönetici, "Yeni yenileme" ve "Kümeleri yeniden tara" operatör ve üstü içindir. Seçtiğiniz son 6 kayıt tarayıcınızda (`localStorage`) saklanır ve pencere boşken "Son kullanılanlar" altında görünür; tarayıcı depolamayı engelliyorsa arama yine çalışır. API: `GET /api/search?q=&limit=` (grup başına en çok `limit` kayıt ve `total`; yalnızca okuma yetkisi gerekir, sertifika vericilerde gizli alan dönmez).

### Bitiş takvimi

**Sertifikalar > Takvim** sekmesi (ya da `#/calendar`) sertifikaların hangi gün biteceğini gösterir. **Ay** görünümünde her gün için sayı ve aciliyet rengi vardır (kırmızı: süresi dolmuş, turuncu: 7 gün ve altı, sarı: uyarı eşiği içinde, yeşil: sağlıklı; renk tek başına değil sayı ve okunur etiketle birlikte verilir), **Hafta** görünümü günleri sütun olarak, **Yıl** görünümü ayları sayılarıyla listeler. Bir güne tıklayınca (ya da klavyede Enter/Boşluk) o gün biten sertifikalar altta listelenir. Izgara klavyeyle gezilir: ok tuşları günler arasında, Home/End hafta başı-sonu, Page Up/Down ay değiştirir. Telefonda ızgara yerine yalnızca dolu günleri gösteren bir gündem listesi çıkar. Politikalardaki **bakım pencereleri** ("W"), **değişiklik dondurma** aralıkları ("F") ve zamanı belli **bekleyen yenileme talepleri** ("R") üstüne bindirilir; onay kutularıyla gizlenir. Gün, Profil'deki saat diliminize göre hesaplanır. `certrotate.io/ignore` ile dışlanan sertifikalar takvimde yer almaz.

**iCal çıkışı.** "`.ics` olarak indir" görüntülenen aralığı (ve arama/küme süzgecini) indirir. API: `GET /api/calendar.ics?from=2026-11-01&to=2026-11-30&tz=Europe/Istanbul&cluster=&q=&include=windows,renewals`. Normal kimlik doğrulama geçerlidir (oturum çerezi ya da `Authorization: Bearer`); aralık en çok 400 gün olabilir. Her sertifika tüm gün olayıdır; bakım pencereleri ve yenilemeler saatli olaylardır. Metinler RFC 5545'e göre kaçışlanır (ters eğik çizgi, `;`, `,` ve satır sonları), satırlar 75 sekizliye katlanır ve olay kimlikleri sabittir; takvim istemcisi yenileyince olaylar çoğalmaz. Veri `GET /api/calendar` ile JSON olarak da alınır (`group=day|week|month`).

### Kayıtlı görünümler

Sertifikalar, Yenilemeler (kuyruk) ve Denetim sayfalarının başındaki **Görünümler** menüsü o sayfanın süzgeç kümesini adla kaydeder. Menüden: geçerli süzgeçleri yeni görünüm olarak kaydet, görünümü uygula, geçerli süzgeçlerle güncelle, yeniden adlandır, sil, **varsayılanım yap** (sayfayı süzgeçsiz açınca otomatik uygulanır) ve **bağlantıyı kopyala**. Süzgeçler adres satırında da durduğundan (`#/certificates?status=critical&view=vw-...`) bağlantı paylaşılabilir; `view` parametresi görünümü adıyla seçili açar. Görünümler sunucuda saklanır (cihazlar arasında aynıdır); varsayılan görünüm kullanıcıya özeldir.

- Görünüm varsayılan olarak **yalnızca sizindir**. **Yönetici**, "Herkesle paylaş" ile görünümü tüm kullanıcılara açabilir; paylaşılan görünümü herkes kullanır ve kendi varsayılanı yapabilir, ama yalnızca sahibi ya da bir yönetici değiştirir veya siler (API 403 döner). Başkasının özel görünümü hiç görünmez.
- Ad 1-60 karakterdir ve sayfa başına sizde tekil olmalıdır; kullanıcı başına en çok 50 görünüm; yalnızca o sayfanın bilinen süzgeç anahtarları kabul edilir. API: `GET/POST /api/views`, `PUT/DELETE /api/views/{id}`, `POST /api/views-default`. Oluşturma, güncelleme ve silme denetim kaydına yazılır.

### Etiketler, notlar ve sahip ataması

Sertifika sayfasındaki **Etiketler, notlar ve sahip** kutusu CertRotate'in kendi veritabanında tutulur; **kümeye hiçbir şey yazılmaz**. Okumak her role açıktır, değiştirmek **operatör** ve üstü içindir (izleyici ve onaylayıcı salt okur görür).

- **Etiketler:** en çok 10; küçük harf, rakam ve `. _ : -` (1-32 karakter, harf/rakamla başlar). Daha önce kullanılan etiketler yazarken önerilir. Sertifikalar listesinde Etiketler sütunu ve **Etiket** süzgeci (`GET /api/certificates?tag=`) vardır; etiketler aramaya ve `inventory.csv` dışa aktarımına (`tags`, `owner_emails`, `owner_team` sütunları) girer.
- **Notlar:** serbest düz metin (en çok 1000 karakter, sertifika başına 200 not), yazarı ve zamanıyla geçmiş olarak listelenir. Biçimlendirme yorumlanmaz; `<script>` gibi içerik olduğu gibi metin olarak gösterilir. Notu yazarı ya da yönetici siler. Denetim kaydına yalnızca not kimliği ve uzunluğu yazılır, metin yazılmaz.
- **Sahip ataması:** e-posta adresleri (en çok 10) ve ekip. Kümedeki ek açıklamalarda sahip yoksa bildirimlerde ve envanterde kullanılır.

**Sahip önceliği.** Alan alan uygulanır: (1) Route/Ingress/Secret üzerindeki `certrotate.io/owner` ve `certrotate.io/owner-team` ek açıklaması ya da etiketi **kazanır**; (2) o alan kümede boşsa CertRotate'te atanan değer devreye girer; (3) atamadaki **"Kümede bulunan sahibin yerine geçsin"** kutusu işaretliyse atanan değer kümedekinin yerine geçer. Sertifika sayfası sahibin kaynağını gösterir (küme ek açıklaması, kümeden, CertRotate'te atanmış) ve atamanın uygulanıp uygulanmadığını söyler. Etkin sahip, süre eşiği ve yenileme sonucu bildirimlerinde, sahip süzgecinde ve Pano'daki "sahibi bilinmeyen" sayısında kullanılır. Etiket, not ve sahip değişiklikleri denetim kaydına yazılır (`annotation.*`).

### Sertifika sağlığı

**Sağlık** sayfası her sertifikayı statik olarak inceler (kümeye ek istek yapılmaz): zayıf anahtar (RSA < 2048, EC < P-256), zayıf imza (SHA-1/MD5), serverAuth olmayan genişletilmiş kullanım, joker karakter, kendinden imzalı, yalnızca CN olan (SAN'sız), Route/Ingress ana makinesini kapsamayan, sırasız veya eksik zincirli, herkese açık görünen verende 398 günden uzun, süresi dolmuş veya dolmak üzere olan ve anahtar kullanımı hatalı sertifikalar. Bulgular önem derecesine göre (kritik, yüksek, orta, düşük, bilgi) gruplanır, her birinin yanında çözüm önerisi vardır. Sertifikalar listesinde Bulgular sütunu ve süzgeci, sertifika sayfasında Bulgular sekmesi, panoda özet kartı bulunur. API: `GET /api/findings`. Not: EKU hiç yoksa kısıtsız sayılır ve bulgu üretilmez; zincir "eksik" bulgusu, yaprağı veren ara sertifika ne sertifikada ne de `CA_BUNDLE_FILE` içinde yoksa çıkar (sunucu ara sertifikayı kendisi gönderiyorsa yanlış alarm olabilir, bu yüzden önem derecesi düşüktür).

### Yenileme operasyonları

Panodaki **Yenileme operasyonları** son 30 veya 90 günde biten yenilemeleri (Etkin, Başarısız, Geri alındı) özetler: başarı ve geri alma oranı, talepten sertifikanın üretilmesine ve etkinleşmesine kadar geçen sürenin medyanı ve p95'i, başarısızlıktan sonra aynı sertifikanın sonraki başarılı yenilemesine kadar ortalama süre. Verene, kümeye ve politikaya göre kırılım vardır. Aynı değerler `GET /api/metrics/renewals` ve Prometheus'ta `certrotate_renewal_*` ölçümleriyle alınır.

### Politika simülasyonu

Politika düzenleyicideki **Simüle et** (kaydedilmemiş değişiklikler dahil) ve politika listesindeki **Tümünü simüle et**, seçilen 7/30/90 günde ne olacağını gösterir: hangi sertifikalar eşleşir, talep ne zaman açılır (yenileme eşiği), bakım penceresi ve dondurma dönemleri (saat dilimiyle) yüzünden ne zaman uygulanır, onay gerekir mi, mod nedir. "Birden çok politika" sekmesi öncelik gölgelemesini, "Çakışma ve riskler" eşit öncelik, verensiz politika ve uygulanamadan dolacak sertifikaları, "Kapsanmayan" hiçbir politikaya uymayanları gösterir. Hiçbir talep oluşturulmaz, kümeye bağlanılmaz. Kendiliğinden işlemeyi yalnızca etkin Otomatik ve Deneme politikaları yapar (motorla aynı kural); Elle politikalar operatör talep başlatınca geçerlidir.

### Politika dışa ve içe aktarma

Politikalar sayfasında **Dışa aktar** tüm politikaları ya da işaretlenenleri YAML veya JSON olarak indirir. Verenler adıyla anılır; sır veya iç kimlik yazılmaz. **İçe aktar** (yalnızca yönetici) dosyayı önce doğrular ve ne olacağını gösterir (oluştur, güncelle, değişmedi, atla, geçersiz; alan farklarıyla). Aynı adlı politika için atla, güncelle veya yeni adla ekle seçilir. Bir politika bile geçersizse hiçbir şey yazılmaz. Verenin burada bulunmadığı Otomatik/Deneme politikası geçersizdir. Dışa ve içe aktarma denetim kaydına yazılır. Kümeler kimliğiyle anıldığı için başka kuruluma taşırken `selector.clusters` değerlerini gözden geçirin (bilinmeyen küme uyarı verir).

### Envanter dışa aktarma

Sertifikalar sayfasındaki **Dışa aktar** menüsü sayfadaki süzgeçlerle eşleşen envanteri CSV (Excel için BOM'lu veya BOM'suz) ya da JSON olarak indirir; **Sütun ve biçim seç** penceresi sütunları seçtirir. `openpyxl` kuruluysa (imajda kuruludur) XLSX de sunulur. CSV'de `=`, `+`, `-`, `@` ile başlayan metinlerin başına `'` eklenir; XLSX'te bu metinler metin hücresi olarak saklanır (Excel'in tırnak öneki bayrağıyla, veriye `'` eklenmez), böylece e-tablo bunları formül saymaz; JSON değerleri olduğu gibi verir. API: `GET /api/inventory/export`.

### Yardım sayfası, kısayollar ve ilk kurulum listesi

- **Yardım** (`#/help`, kullanıcı menüsü ya da Ctrl+K > Yardım): yenileme aşamalarının anlamı, sertifika durumlarının eşikleri (7 gün ve altı Kritik, uyarı eşiğine kadar Süresi yaklaşıyor), sözlük ve kısayollar.
- **Klavye**: `/` arama kutusuna gider, `?` kısayol listesini açar, `g` ardından `d` Pano, `c` Sertifikalar, `h` Sağlık, `r` Yenilemeler, `a` Onaylar, `p` Politikalar, `u` Denetim, `y` Yardım. Bir yazı alanındayken ya da pencere açıkken çalışmaz. Esc açık pencereyi kapatır.
- **İlk kurulum listesi**: hiç küme, veren CA ya da politika tanımlı değilse Pano'nun en üstünde, tamamlananları işaretli üç adım görünür. Yönetici olmayan kullanıcı adımları göremez ama kimin tamamlaması gerektiği yazılır.
- **Süzgeç çipleri**: Sertifikalar listesinde etkin süzgeçler listenin üstünde çip olarak görünür; × ile tek tek kaldırılır. Süzgeçler adres satırında durur, bağlantı olduğu gibi paylaşılabilir.
- **Kaydedilmemiş değişiklik**: Ayarlar'da bir alanı değiştirip kaydetmeden başka sayfaya geçmeye çalışırsanız onay sorulur.
- **Bağlantı kesilirse**: sayfanın üstünde "Sunucuya ulaşılamıyor" bandı çıkar; Yeniden dene sunucuyu yoklar ve sayfayı yeniler.

## 4. Yenileme

### Elle (Manuel issuer)

1. Sertifika sayfasından ya da Yenileme sayfasından talep başlatın. Yeni anahtar ve CSR üretilir.
2. CSR'ı kurumsal CA portalına yükleyin.
3. CA'nın verdiği sertifikayı ve zincirini talep sayfasında "içe aktar" alanına yapıştırın. Sunucu anahtar eşleşmesini, SAN'ları, süreyi ve zinciri denetler; hata varsa nedenini aynen gösterir ve talep açık kalır.
4. Kritik sertifikalar için ikinci bir kişinin onayı gerekir.
5. "Uygula" ile değişiklik yapılır, el sıkışma doğrulanır. Başarısızsa önceki sertifika geri yüklenir.

### Otomatik (politika)

Politika eşleşen ve yenileme penceresine giren sertifika için talebi kendisi açar, CA'dan sertifikayı alır, onay gerekiyorsa bekler, bakım penceresi açılınca uygular.

| Mod | Davranış |
|---|---|
| Otomatik | Pencere açılınca uygular |
| Kuru çalıştırma | Sertifika alınır ve plan üretilir, hiçbir şey değiştirilmez |
| Manuel | Talep açılmaz; operatör başlatır |

Birden fazla politika eşleşirse öncelik değeri yüksek olan geçerlidir.

### Bakım penceresi

Cron ifadesi, süre ve saat dilimiyle tanımlanır; dondurma tarihleri pencereleri kapatır. Politika sayfasında "sonraki pencereler" önizlenir. Yönetici acil durumda pencereyi aşarak uygulayabilir; bu işlem denetim kaydına yazılır.

### Onay

Kritik noktalar (API sunucusu, IngressController, registry, konsol/OAuth) her zaman onay ister. Politika ek olarak onay ve onay sayısı isteyebilir. Talebi açan kişi onaylayamaz. Onay süresi dolarsa talep iptal edilir.

### Toplu işlemler

Yenileme kuyruğunda satırları işaretleyince seçim çubuğu çıkar (telefonda ekranın üstünde sabit kalır). **Başlat**, **Onayla**, **Ertele** ve **İptal** seçilen taleplere uygulanır. Her talep ayrı denetlenir: kendi açtığınız talebi toplu işlemle de onaylayamazsınız, durumu uygun olmayan talep atlanır. Sonuç penceresi her talep için "Tamamlandı" ya da "Yapılamadı" ve nedenini gösterir; hiçbir şey tümüyle geri alınmaz, tamamlananlar kalır. Ertelemede yeni tarih/saat ve gerekçe zorunludur. Her talep için denetim kaydı yazılır (`bulk.approve`, `bulk.postpone`, `bulk.cancel`). İzleyici rolü seçim ve toplu düğmelerini görmez; onay yetkisi olmayan kullanıcı **Onayla**'yı görmez.

### Geri alma

Her uygulamadan önce mevcut paket kaydedilir ve 7 gün saklanır. Doğrulama ya da operatör sağlığı başarısız olursa geri alma kendiliğinden yapılır. Saklama süresi içinde sertifika sayfasından elle de geri alınabilir.

## 5. Platform sertifikaları için uyarılar

- API sunucusu sertifikası yanlışsa küme erişilemez olabilir. Bu yüzden onay ve bakım penceresi zorunludur, uygulamadan sonra `kube-apiserver` operatörünün sakinleşmesi beklenir (yaklaşık 10-25 dakika).
- CertRotate yalnızca mevcut `APIServer`, `Ingress` ve `imageregistry` nesnelerinin işaret ettiği Secret'ı günceller; bu nesnelerin kendisini değiştirmez. Önce özel sertifikayı OpenShift'e tanıtmanız gerekir.
- Trust bundle yalnızca izlenir.

## 6. Bildirimler

| Olay | Ne zaman |
|---|---|
| Süre eşiği | 30, 14, 7 ve 1 gün (ayarlanabilir); her sertifika ve eşik için bir kez |
| Yenileme başarılı, başarısız, geri alındı | Talep sonuçlanınca |
| Onay istendi, onay kararı | Talep onaya girince ve karar verilince |
| Tarama hatası | Bir küme taranamaz hale gelince |

Kanallar: Slack, Teams, genel webhook, e-posta (SMTP). Kurallar olayı, kapsamı (küme, tür, sahip), kanalı ve sessiz saatleri belirler. Başarısız ve geri alınan yenilemeler sessiz saatlerde de gönderilir. "Sahibe yönlendirme" tablosu belirli bir sahibin uyarılarını belirli bir kanala yollar.

### Sertifika sahibine bildirim

Route, Ingress veya Secret üzerine ek açıklama (ya da etiket) koyun:

```
certrotate.io/owner: ayse@example.com, ops@example.com
certrotate.io/owner-team: payments
```

CertRotate bunları sertifika kaydına işler; sertifika sayfasında "Sahip e-postası" ve "Sahip ekibi", envanterde sahip sütunu ve süzgeci görünür. Secret bir Ingress'in TLS'i ise Ingress'teki değer de kullanılır. Etiket değerleri `@` içeremeyeceğinden e-posta için ek açıklama kullanın. Geçersiz adresler yok sayılır (satır sonu gibi denetim karakteri içeren değer tümden reddedilir).

**Ayarlar > Bildirimler > Ayarlar > Sertifika sahibi bildirimleri** bölümünde **Sertifika sahiplerine bildir** anahtarı varsayılan olarak kapalıdır. Açıldığında süre eşiği ve yenileme sonuçları (başarılı, başarısız, geri alındı) kurallara ek olarak:
- her sahip adresine ayrı bir e-posta olarak (SMTP için seçtiğiniz e-posta kanalı, boşsa ilk etkin e-posta kanalı),
- `owner-team` değeri için tanımladığınız eşlemeye göre bir kanala (örneğin Slack) ve/veya ek adreslere

gönderilir. Aynı olay bir adrese yalnızca bir kez gider. Eşleşen bir kuralın sessiz saatleri varsa sahip mesajları da bekler (başarısız ve geri alınan yenilemeler beklemez). Sahip mesajlarının dili ayrıca seçilebilir.

### Mesaj şablonları

**Ayarlar > Bildirimler > Ayarlar > Mesaj şablonları**: kanal türü (hepsi, Slack, Teams, webhook, e-posta) ve dil seçip her olay için konu ve mesajı değiştirin. Boş bırakılan alan yerleşik metni kullanır. Kullanılabilir yer tutucular sayfada listelenir: `{kind} {ns} {name} {cluster} {days} {owner} {owner_team} {serial} {detail} {request} {decision} {actor} {event} {link}`. Başka hiçbir ifade çalışmaz; bilinmeyen yer tutucu (`{0.__class__}`, `{cert.__dict__}` dahil) kaydederken reddedilir. Düz süslü parantez için `{{` ve `}}` yazın. Konu en çok 200, mesaj en çok 2000 karakterdir. **Önizleme** örnek verilerle sonucu gösterir (e-postada HTML bölümü de, kaçışlanmış olarak); hiçbir şey gönderilmez. **Varsayılana dön** o olayın özel metnini siler.

## 7. Denetim ve raporlar

Her giriş, ayar değişikliği, talep, onay, uygulama ve geri alma kaydedilir. Kayıtlar hash zincirlidir; **Bütünlüğü doğrula** zincirin bozulup bozulmadığını söyler. Syslog (UDP/TCP), S3/MinIO ve webhook aktarımı Ayarlar'dadır. Envanter, yenileme geçmişi ve denetim CSV olarak, özet rapor PDF olarak indirilir; aylık rapor e-posta ile gönderilebilir.

## 8. Oturum açma yöntemleri ve güvenlik

### LDAP (dizin)

**Ayarlar > LDAP**. Bağlantı için `ldaps://` kullanın ya da StartTLS açın; "Sunucu sertifikasını doğrula" açık kalsın. Özel CA'nız varsa PEM'i **CA sertifikası** alanına yapıştırın. Sertifika ya da ana makine adı uymuyorsa giriş reddedilir; Test, taşıma türünü (`ldaps`, `starttls`, `plain`) adım olarak gösterir. Düz `ldap://` bind parolasını açık gönderir.

- **Kullanıcı filtresi**: `{username}` yazılan metindir, `{local}` `@` öncesi (ya da `DOMAIN\` sonrası), `{domain}` kalan kısmıdır. Hem `ayse` hem `ayse@sirket.local` hem `SIRKET\ayse` ile girişe izin vermek için: `(&(objectClass=user)(|(sAMAccountName={local})(userPrincipalName={username})))`. `{local}` alan adını yok sayar; alan adı da denetlensin istiyorsanız yalnızca `(userPrincipalName={username})` kullanın.
- **İç içe grupları çöz (Active Directory)**: kullanıcı "Yardım Masası" grubunda, o grup da "CertRotate-Yönetici"nin üyesiyse kullanıcı yönetici olur. **Grup arama tabanı** boşsa kullanıcı tabanı kullanılır. Bu özellik gerçek bir AD üzerinde henüz denenmedi; önce Test'te bir kullanıcıyla roller doğru çıkıyor mu bakın.

### Tek oturum açma (OIDC)

**Ayarlar > Tek oturum açma**: kimlik sağlayıcınızda (Keycloak, Entra ID, Okta, ADFS...) gizli bir istemci oluşturun ve sayfada görünen **Yönlendirme URI'sini** aynen kaydedin. Issuer URL'sini (Keycloak için `https://host/realms/ad`), istemci kimliğini ve sırrı girin. Sağlayıcının kimlik belirtecine grupları koyması gerekir (Keycloak'ta "Group Membership" eşleyicisi, talep adı `groups`); farklıysa **Grup talebi** alanını değiştirin. Grup adlarını rollere eşleyin (Keycloak yolları `/ekip/cert-admins` için `cert-admins` yazmanız yeter). **Sağlayıcıyı sına** keşif belgesini, imza anahtarlarını, istemci sırrını ve (isterseniz yazdığınız gruplar için) rolleri kontrol eder. Etkinleştirince giriş sayfasında "... ile oturum aç" düğmesi çıkar; yerel yönetici formu altında durmaya devam eder.

Hiçbir eşlenmiş gruba üye olmayan kullanıcı girişte "izin verilen bir gruba üye değilsiniz" iletisi alır (eşleme hiç tanımlı değilse herkes izleyici olur).

### İki adımlı doğrulama (TOTP)

**Profil ve güvenlik** (sağ üstte kullanıcı menüsü) > **İki adımlı doğrulama** > **Kur**: QR kodu doğrulayıcı uygulamayla (Microsoft Authenticator, Google Authenticator, FreeOTP, parola yöneticisi) okutun; okutamıyorsanız altındaki anahtarı elle girin. Uygulamanın gösterdiği 6 haneli kodu yazıp **Etkinleştir**'e basın. Ekrana gelen 10 **kurtarma kodunu** saklayın: telefon kaybolursa her biri bir kez giriş yapar ve bir daha gösterilmez. Sonraki girişlerde parolanın ardından kod istenir. Aynı kod iki kez kullanılamaz; saat 30 saniye kadar kaysa da kod kabul edilir. Kapatmak ve yeni kurtarma kodu almak için de geçerli bir kod gerekir.

Yönetici olarak **Ayarlar > Güvenlik**'ten "Yöneticiler için iki adımlı doğrulamayı zorunlu kıl"ı açabilirsiniz: kurulumu yapmamış yönetici kuruluma kadar yalnızca profil sayfasını görür. SSO ile girenler bundan etkilenmez, onlar için çok adımlı doğrulamayı kimlik sağlayıcıda zorunlu kılın. Cihazını ve kodlarını kaybeden kullanıcı için aynı sayfadaki **İki adımlı doğrulamayı sıfırla** bölümünü kullanın.

### Oturumlar

**Profil ve güvenlik > Etkin oturumlar**: hesabınızda açık her tarayıcı/araç, IP adresi ve son etkinlik zamanıyla listelenir. Tanımadığınızı **Sonlandır** ile kapatın; **Diğer oturumları kapat** bu oturum dışındakileri, **Her yerden çıkış yap** hepsini (bu dahil) kapatır. Yönetici **Ayarlar > Güvenlik**'te herkesin oturumunu görür, tek tek ya da kullanıcı bazında kapatır ve "hareketsizlik zaman aşımı"nı (dakika, 0 = kapalı) ayarlar: bu süre boyunca hiçbir istek yapılmayan oturum kapanır.

### Kullanıcılar (yönetici)

Üst menüdeki **Kullanıcılar** yalnızca yöneticide görünür (diğer roller API'den de 403 alır).

- **Giriş yapanlar**: CertRotate'in tanıdığı herkes: yerel kırılma camı yöneticisi ve en az bir kez giriş yapan LDAP, OIDC ve yerel hesaplar. Son giriş, giriş sayısı, açık oturum sayısı, iki adımlı doğrulama durumu ve sonuçta oluşan rol görünür. Ad, kullanıcı adı, e-posta veya grupla arayabilir; kaynak, rol ve duruma göre süzebilir; sütun başlığına tıklayıp sıralayabilirsiniz. Dar ekranda satırlar kart olur.
- **Dizin** (yalnızca LDAP açıkken): `user_base` altındaki kullanıcılar sayfa sayfa gezilir ve aranır (ad, uid, e-posta). Her kişi için yapılandırılmış grup eşlemesinden alacağı rol, **Reddedilir** bayrağı (hiçbir izinli gruba üye değil) ve daha önce giriş yapıp yapmadığı görünür. En çok 2000 eşleşme okunur; fazlası varsa uyarı çıkar, aramayı daraltın. Henüz giriş yapmamış birini önceden devre dışı bırakabilirsiniz.
- **Devre dışı bırak / Etkinleştir**: hesap giriş yapamaz (`auth.user_disabled`), açık oturumlar sonlanır, API belirteçleri iptal edilir. Yerel kırılma camı yöneticisi ve etkin son yönetici devre dışı bırakılamaz. Etkinleştirmek belirteçleri geri getirmez.
- **Tüm oturumları iptal et**, **İki adımlıyı sıfırla** ve **Geçerli yetkiler**: yetki penceresi, kişinin hangi rolü hangi gruptan aldığını, role eşlenmiş grup kalıplarını ve eşleme son girişten sonra değiştiyse bunu gösterir. Salt okunurdur.
- Her işlem denetim kaydına yazılır (`users.disabled`, `users.enabled`, `users.sessions_revoked`, `totp.reset_by_admin`, `users.directory_search`).
- **API belirteçleri** sekmesi tüm belirteçleri (sahip, rol, adres kısıtı, son kullanım, durum) listeler ve herhangi birini iptal etmenizi sağlar.

### API belirteçleri

Betikler ve ardışık düzenler için kişisel erişim belirteçleri: **Profil ve güvenlik > API belirteçleri > Belirteç oluştur** (yönetici ve operatör). Ad, rol (kendi rolünüzden yüksek olamaz), geçerlilik gün sayısı (zorunlu, en çok 365) ve isteğe bağlı izinli adresler (CIDR) girilir. `crt_...` ile başlayan belirteç **yalnızca bir kez** gösterilir; sonradan kurtarılamaz, kaybolursa iptal edip yenisini oluşturun.

```bash
curl -H "Authorization: Bearer crt_..." https://certrotate.example/api/certificates
```

Belirteç sahibinin güncel yetkisini aşamaz (sahip devre dışı kalırsa ya da rolü düşerse çalışmaz), belirteçle oturum, iki adımlı doğrulama ya da yeni belirteç yönetilemez, süresi dolunca ya da iptal edilince 401 döner. Hatalı belirteç denemeleri adres başına sınırlanır. Belirteçle yapılan her değişiklik denetim kaydında `token.request` olarak görünür.

## 9. Sorun giderme

| Belirti | Olası neden | Ne yapılır |
|---|---|---|
| Küme "bağlanamadı" | Ağ yolu, DNS, token süresi, CA | Kümeler ekranında Test; hata iletisi nedeni söyler |
| Sertifika "yalnızca izleniyor" | OpenShift yönetiyor ya da özel anahtar yok | Beklenen davranış |
| Talep PendingCA'da bekliyor | CA onayı bekleniyor ya da manuel issuer | CA portalını kontrol edin; issuer zaman aşımı sonrası talep Failed olur |
| Talep Waiting'de duruyor | Bakım penceresi kapalı ya da mod Manuel | Politika penceresine bakın, gerekirse yönetici pencereyi aşar |
| RolledBack | El sıkışmada beklenen seri görülmedi ya da operatör bozuldu | Talebin zaman çizgisindeki nedene bakın |
| LDAP girişi reddediliyor | Filtre, bind hesabı, grup eşlemesi, TLS sertifikası/ana makine adı | LDAP ekranında "test" ile adım adım bakın; sertifika hatalarında "dizine ulaşılamadı" iletisi çıkar, nedeni denetim kaydındaki `login.failed` satırı söyler |
| SSO'dan dönünce giriş sayfasında hata | Grup eşlemesi, `state` çerezi (başka tarayıcı/süre), belirteç doğrulaması | Ayarlar > Tek oturum açma'da "Sağlayıcıyı sına"; ayrıntı denetim kaydında `login.failed` (`sso: ...`) |
| "Kod hatalı ya da daha önce kullanılmış" | Telefon saati 30 sn'den fazla kaymış ya da kod zaten kullanılmış | Saati otomatiğe alın, bir sonraki kodu bekleyin; olmazsa kurtarma kodu |
| Oturum "sona erdi" uyarısı | Hareketsizlik zaman aşımı ya da başka yerden iptal | Yeniden giriş yapın; Ayarlar > Güvenlik'te süreyi kontrol edin |
| Giriş sürekli 429 | 5 hatalı denemeden sonra 5 dakika kilit | Bekleyin |

Ayrıntılı işletme adımları için `docs/runbook.md`.
