# Geliştirilecek ekranlar ve iş listesi

Sıra, bağımlılığa göre verilmiştir. Her iş için "bitti" ölçütü sonda yazılıdır. Efor: S (1-2 gün), M (3-5 gün), L (1-2 hafta).

## A. Temel (diğer her şeyin ön koşulu)

| No | İş | Efor |
|---|---|---|
| A1 | SQLite durum deposu ve depo arayüzü; mevcut JSON verisinin içe aktarılması | M |
| A2 | Ayarlarda gizli alanların şifrelenmesi (token, kubeconfig, LDAP parolası, bildirim anahtarları) | S |
| A3 | Çerez oturumu, CSRF başlığı, dört rol (izleyici, operatör, onaylayıcı, yönetici), LDAP grup eşleme | M |
| A4 | Arka plan zamanlayıcı (tarama, yenileme motoru, bildirim kontrolü) ve iş durumu görünümü | M |
| A5 | Arayüz iskeleti: modüler dosyalar, Türkçe/İngilizce sözlük, tutarlı bileşenler | M |

Bitti ölçütü: sunucu yeniden başlayınca durum kaybolmaz, rol matrisi testi geçer, arayüz dili yeniden yükleme olmadan değişir.

## B. Yenileme ekranı

Amaç: bir sertifikanın baştan sona yenilenmesini tek yerden yönetmek.

Ekran bölümleri:
1. **Yenileme kuyruğu**: sekmeler Planlı, Onay bekleyen, Sırada (pencere bekliyor), Çalışan, Tamamlanan, Sorunlu. Her satırda sertifika, küme, kalan gün, politika, issuer, planlanan zaman, faz.
2. **Talep ayrıntısı**: zaman çizgisi (CSR, CA'ya gönderildi, sertifika alındı, onay, uygulama, doğrulama), her adımın süresi, hata nedeni, CSR ve zincir görüntüleme.
3. **Yenileme sihirbazı** (elle başlatma): sertifika seç, issuer ve anahtar algoritması seç, kuru çalıştırma planını gör, onaya gönder veya hemen uygula.
4. **Toplu işlem**: seçilenler için yenileme başlat, ertele, iptal et, CSR indir.
5. **Geri alma**: önceki sertifikanın kalan saklama süresi ve tek tıkla geri alma.

| No | İş | Efor |
|---|---|---|
| B1 | Yenileme talebi modeli ve API (oluştur, listele, iptal, ertele, yeniden dene) | M |
| B2 | Kuyruk ekranı ve filtreler | M |
| B3 | Talep ayrıntısı ve zaman çizgisi | M |
| B4 | Yenileme sihirbazı (kuru çalıştırma planı dahil) | M |
| B5 | Toplu işlemler | S |
| B6 | Geri alma ekranı ve saklama süresi gösterimi | S |

Bitti ölçütü: bir sertifika arayüzden başlatılıp (manuel CA ile) Aktif olana kadar izlenebilir; hata durumunda nedeni ekranda görülür.

## C. Zamanlama ve politika ekranları

Amaç: yenilemenin ne zaman, hangi koşulla otomatik başlayacağını tanımlamak.

Ekranlar:
1. **Politikalar listesi**: ad, kapsam, issuer, mod (Otomatik, Kuru çalıştırma, Manuel), kaç sertifikayı kapsıyor, son çalışma.
2. **Politika düzenleme**: seçici (tür, namespace, küme, veren CN deseni), issuer, renewBefore, anahtar algoritması, onay (gerekli mi, hangi grup), yenileme sonrası ayarlar (tüketenleri yeniden başlat, doğrulama süresi ve deneme sayısı).
3. **Bakım pencereleri**: cron ifadesi için görsel kurucu (gün, saat, süre), saat dilimi, "sonraki 5 pencere" önizlemesi, tatil/dondurma tarihleri.
4. **Etki önizleme**: politikayı kaydetmeden "şu sertifikaları kapsayacak" listesi.
5. **Zamanlama takvimi**: önümüzdeki 90 gün için planlı yenilemeler (takvim ve liste görünümü), çakışma ve yoğunluk uyarısı.
6. **Zamanlayıcı durumu**: son tarama, sonraki tarama, çalışan işler, hata veren işler.

| No | İş | Efor |
|---|---|---|
| C1 | Politika modeli, eşleme ve öncelik kuralları (birden çok politika eşleşirse hangisi) | M |
| C2 | Cron ve saat dilimi ile pencere hesabı, sonraki pencere önizlemesi | S |
| C3 | Politika CRUD API ve yönetici yetkisi | S |
| C4 | Politikalar ekranı ve düzenleme formu | M |
| C5 | Etki önizleme | S |
| C6 | Takvim ekranı | M |
| C7 | Zamanlayıcı durum ekranı | S |

Bitti ölçütü: politika kaydedilir, pencere açılınca eşleşen sertifika kendiliğinden yenilenir, pencere dışında bekler.

## D. Onay ekranları

| No | İş | Efor |
|---|---|---|
| D1 | Onay talebi modeli, karar kaydı; talep eden kişi kendi talebini onaylayamaz | M |
| D2 | **Onaylarım** ekranı: bekleyen talepler, etki özeti (ne değişecek, hangi pencerede), onayla/reddet ve gerekçe | M |
| D3 | Kritik noktalar (API sunucusu, IngressController, registry, konsol/OAuth) için zorunlu onay kuralı | S |
| D4 | Onay süresi dolması ve hatırlatma | S |

| D5 | Kuyrukta toplu onay, erteleme (tarih/saat + gerekçe) ve iptal; talep başına sonuç, kısmi başarısızlık, talep başına denetim kaydı, kendi talebini toplu da onaylayamama | M |

Bitti ölçütü: ikinci bir kullanıcı onaylamadan kritik sertifika uygulanmaz.

## E. Bildirim ekranları

Amaç: doğru kişiye doğru olayda, tekrar etmeden haber vermek.

Ekranlar:
1. **Kanallar**: Slack, Teams, genel webhook, e-posta (SMTP). Ekle, düzenle, "test gönder", durum (son başarılı gönderim).
2. **Kurallar**: olay türü (süre eşiği 30/14/7/1 gün, yenileme başarısız, geri alındı, onay istendi, tarama hatası, küme erişilemiyor) ve kapsam (küme, tür, sahip) seçimi; hangi kanala gideceği; sessiz saatler.
3. **Sahibe yönlendirme**: sertifikanın `owner` bilgisine göre e-posta veya kanal eşleme tablosu.
4. **Bildirim geçmişi**: gönderilen, başarısız olan, bastırılan (tekrar); yeniden gönder.
5. **Şablonlar**: Türkçe ve İngilizce, kanal türü başına konu ve mesaj; yalnızca izinli yer tutucular (sertifika adı, kalan gün, küme, bağlantı...), önizleme ve varsayılana dön.

| No | İş | Efor |
|---|---|---|
| E1 | Kanal arayüzü ve Slack, Teams, webhook, SMTP gerçeklemeleri | M |
| E2 | Kural motoru ve tekrar bastırma (aynı sertifika, aynı eşik bir kez) | M |
| E3 | Kanallar ve kurallar ekranları, test gönderimi | M |
| E4 | Sahibe yönlendirme tablosu | S |
| E5 | Bildirim geçmişi ekranı | S |
| E6 | Şablonlar ve dil seçimi | S |
| E7 | Sertifika sahibinden e-posta/ekip okuma (`certrotate.io/owner`, `owner-team`), sahibe e-posta ve ekip-kanal eşlemesi (varsayılan kapalı) | M |
| E8 | Olay, dil ve kanal türü başına konu/mesaj şablonu; güvenli yer tutucu alt kümesi, önizleme, varsayılana dön | M |

Bitti ölçütü: 30 günlük eşik bir sertifika için bir kez bildirilir; test gönderimi her kanalda çalışır.

## F. Entegrasyon ayarları (mevcut ekranların genişletilmesi)

| No | İş | Efor |
|---|---|---|
| F1 | **Issuer** ekranı: AD CS, EJBCA, Vault, ACME, Manuel; bağlantı testi, şablon seçimi | M |
| F2 | AD CS, Vault, EJBCA, ACME adaptörleri (sahte sunucu testleriyle) | L |
| F3 | Küme ekranında kapsam etiketi, yetki raporu, bağlantı geçmişi | S |
| F4 | LDAP ekranında rol-grup eşleme tablosu (dört rol) | S |
| F5 | Platform sertifikaları: API sunucusu, konsol/OAuth, registry; operatör rollout beklemesi | L |

## G. Denetim ve rapor ekranları

| No | İş | Efor |
|---|---|---|
| G1 | Hash zincirli denetim kaydı ve "bütünlüğü doğrula" düğmesi | M |
| G2 | Denetim ekranı: tarih, kullanıcı, olay, sertifika filtreleri | S |
| G3 | CSV ve PDF rapor (envanter, yenileme geçmişi, süresi dolacaklar) | M |
| G4 | SIEM (syslog) ve S3/MinIO dışa aktarma ayarları | M |
| G5 | Zamanlanmış rapor e-postası (aylık) | S |

## H. Genel ayarlar ve kalite

| No | İş | Efor |
|---|---|---|
| H1 | **Genel** ayar sayfası: dil (Türkçe/İngilizce), saat dilimi, tarih biçimi, varsayılan sayfa | S |
| H2 | Sade ve tutarlı tasarım sistemi; erişilebilirlik (klavye, kontrast); mobil düzen | M |
| H3 | Prometheus metrikleri, Grafana panosu, ServiceMonitor, Kubernetes Event | M |
| H4 | Otomatik testler: birim, adaptör, motor, API rol matrisi, tarayıcı testi | L |
| H5 | Helm chart, OLM paketi, CI hattı, imzalı imaj | M |
| H6 | Kullanıcı ve yönetici kılavuzu, runbook (sertifika yenileme başarısız olursa ne yapılır) | M |
| H7 | Telefon düzeni (<720 px): tablolar kart, 44 px dokunma hedefi, yapışık eylem çubukları, PEM/kubeconfig alanları; 390x844 tarayıcı testi | M |

## Önerilen sürüm kesiti

| Sürüm | İçerik |
|---|---|
| 0.3 | A1-A5, B1-B3, C1-C4, D1-D3, E1-E3, H1-H2 |
| 0.4 | B4-B6, C5-C7, D4, E4-E6, F1-F3, G1-G3 |
| 0.5 | F2, F4, F5, G4-G5, H3, D5, E7-E8, H7 |
| 1.0 | H4-H6 ve gerçek ortam kabul testleri |

## Kararlar (iş birimi sahibi tarafından onaylandı, 2026-10-23)

Aşağıdaki varsayılanlar geliştirme ekibince önerildi, proje sahibi tarafından olduğu gibi onaylandı ve uygulamaya yansıtıldı. Hepsi ayardan değiştirilebilir; farklı karar verilirse kod değişikliği gerekmez.

| # | Soru | Karar | Gerekçe ve uygulamadaki yeri |
|---|---|---|---|
| 1 | Birinci öncelikli CA | Kabul testi Vault PKI ile yapıldı ve gerçek OpenShift Route üzerinde geçti. Kurumsal hedef AD CS olarak kalır; gerçek AD CS'de kabul testi yapılana kadar "doğrulanmadı" sayılır. | AD CS, EJBCA ve ACME adaptörleri sahte sunucularla test edildi, gerçek hizmetle denenmedi. |
| 2 | Onay sayısı | Varsayılan tek onaylayıcı; politika başına `min_approvals` ile iki kişiye çıkarılır. Talep eden kendi talebini hiçbir durumda onaylayamaz. | `domain/policy.py`, politika ekranı. Kritik küme (API sunucusu, ingress) politikalarında 2 önerilir. |
| 3 | Bakım penceresi | Politika bazında (küme ve ad alanı seçicisiyle birlikte). Kurum geneli için tüm kümeleri kapsayan düşük öncelikli bir politika tanımlanır. | Pencere ve dondurma dönemleri politikada tutulur; yönetici gerekçeyle geçersiz kılabilir ve bu denetim kaydına yazılır. |
| 4 | Bildirim kanalı | Slack, Teams, webhook ve SMTP kanalları; olay türüne göre yönlendirme. Sertifika sahibine otomatik e-posta varsayılan kapalı, kanal bazında açılır. | `certrotate.io/owner` ve `certrotate.io/owner-team` ek açıklaması/etiketinden okunur; Ayarlar > Bildirimler'de anahtar varsayılan kapalıdır (0.5). |
| 5 | Denetim saklama süresi | Veritabanında silinmez (zincir bütünlüğü için); dışa aktarım (syslog/S3/webhook) kurumun saklama politikasını uygular. Öneri: 1 yıl çevrimiçi, 7 yıl arşiv. | Zincir kesilmesin diye satır silme yoktur; arşiv süresi dışa aktarım hedefinde ayarlanır. |
| 6 | Yeniden başlatma yetkisi | Politikada `restart_consumers` varsayılan açık; yalnızca Secret'ı bağlayan Deployment/StatefulSet için ve yalnızca kapsamdaki ad alanlarında. Sahip ekip ad alanında `certrotate.io/ignore` ile dışarıda kalabilir. | `certrotate-rotate` rolünde `patch` yetkisi var; kapatmak için politikada seçenek kaldırılır. |

Not: 1, 5 ve 6 numaralı kararlar kurumsal politika gerektirir; kurum farklı bir saklama süresi veya yeniden başlatma kuralı belirlerse yalnızca ayar değişir.
