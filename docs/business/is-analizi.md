# CertRotate: İş analizi

Sürüm 0.3 taslağı. Hedef okuyucu: BT yönetimi, platform ekibi, bilgi güvenliği, uyum/denetim, proje yönetimi.

## 1. Amaç ve problem

OpenShift kümelerinde TLS sertifikaları (Route, Ingress, IngressController, API sunucusu, OAuth/konsol, registry, uygulama Secret'ları) dağınık yerlerde ve farklı biçimlerde durur. Bugün yenileme bir Excel takvimi, kurumsal CA portalı ve elle `oc patch` ile yapılıyor.

Sonuçları:
- Yılda birkaç kez beklenmedik sertifika bitişi, ödeme ve müşteri kanallarında kesinti.
- Nöbetçi ekibin mesai dışı müdahalesi.
- Denetimde "bu sertifikanın sahibi kim, ne zaman, kim yeniledi" sorusuna kanıt üretememe.
- Sertifika sahipliğinin ve zayıf algoritmaların (RSA-1024, SHA-1) görünmemesi.

## 2. İş hedefleri ve ölçütler

| Hedef | Ölçüt | Hedef değer (12 ay) |
|---|---|---|
| Sertifika kaynaklı kesintiyi bitirmek | Sertifika bitişinden doğan olay sayısı | 0 |
| Envanteri tek yerde toplamak | Envanterde görünen / gerçekte var olan sertifika oranı | %98 ve üzeri |
| Yenileme emeğini azaltmak | Sertifika başına ortalama insan süresi | 45 dk'dan 5 dk'ya |
| Sahipliği kanıtlamak | Sahibi "unknown" olan sertifika oranı | %2 altı |
| Denetime hazır olmak | Yenileme olaylarının denetim kaydı kapsaması | %100 |
| Zayıf kriptografiyi kaldırmak | RSA < 2048 veya SHA-1 sertifika sayısı | 0 |

## 3. Paydaşlar ve ihtiyaçları

| Paydaş | Ne istiyor | CertRotate'in cevabı |
|---|---|---|
| Platform / OpenShift ekibi | Elle iş yükünü azaltmak, kümeyi bozmadan yenilemek | Otomatik yenileme, bakım penceresi, doğrulama ve geri alma |
| Bilgi güvenliği (SOC) | Zayıf algoritma, süresi geçen veya sahipsiz sertifika görünürlüğü; anahtarların korunması | Dashboard, uyarılar, anahtarın yalnızca hedefte tutulması, şifreli ayarlar |
| Uyum ve iç denetim | Kim, ne zaman, neyi, kimin onayıyla değiştirdi kanıtı | Değiştirilemez denetim kaydı, rapor ve SIEM aktarımı |
| Uygulama sahipleri | Sertifikasının ne zaman biteceğini önceden bilmek, kesinti yaşamamak | Sahibe özel bildirim, yeniden başlatma yönetimi |
| BT operasyon / NOC | Alarm ve izleme | Prometheus metrikleri, Slack/Teams/e-posta |
| BT yönetimi | Risk özeti, ölçülebilir fayda | Dashboard KPI'ları, aylık rapor |
| Kurumsal PKI ekibi | CA'ya kontrolsüz yük binmemesi, standart şablon kullanımı | Issuer başına şablon, oran sınırı, tek kimlik |

## 4. Kapsam

Kapsam içi: OpenShift 4.14+ kümeleri; Route, Ingress, IngressController varsayılan sertifikası, API sunucusu, konsol/OAuth (`componentRoutes`), image registry, `kubernetes.io/tls` Secret'ları; trust bundle için izleme.
Kapsam dışı: vanilla Kubernetes, küme dışı sunucular (VM, F5), OpenShift'in kendi döndürdüğü iç sertifikalar (yalnızca izlenir), HSM üzerinde anahtar üretimi.

## 5. Kullanıcı rolleri

| Rol | Yetki |
|---|---|
| İzleyici | Dashboard, envanter, denetim kaydı |
| Operatör | CSR üretme, sertifika içe aktarma, kuru çalıştırma |
| Onaylayıcı | Yenileme taleplerini onaylama veya reddetme (talep eden kişi kendi talebini onaylayamaz) |
| Yönetici | Politika, Issuer, LDAP, küme ve bildirim ayarları |

Roller LDAP gruplarına eşlenir. Bir kullanıcı birden fazla gruptaysa en yüksek rol geçerlidir.

## 6. Gereksinimler (MoSCoW)

Sıra, geliştirme sırasıdır ve ürün yol haritasının 10 maddesine karşılık gelir.

| No | Gereksinim | Öncelik |
|---|---|---|
| G1 | Kurumsal CA entegrasyonu: Microsoft AD CS, EJBCA, Vault PKI, ACME; olmayanlar için manuel köprü | Must |
| G2 | Politika tabanlı otomatik yenileme: renewBefore, bakım penceresi (cron + saat dilimi), mod (Otomatik, Kuru çalıştırma, Manuel) | Must |
| G3 | OpenShift platform sertifikaları: API sunucusu, konsol/OAuth, registry; rollout bitişini bekleme ve bozulursa geri alma. Trust bundle yalnızca izleme | Must |
| G4 | Onay akışı: kritik noktalar her zaman onay ister; talep eden onaylayamaz (iki kişi kuralı) | Must |
| G5 | Bildirim: 30/14/7/1 gün uyarıları, hata ve geri alma alarmı; Slack, Teams, webhook, e-posta | Must |
| G6 | Durum saklama: işlem günlüğü, çoklu kopya ve yedek alınabilir veri katmanı | Must |
| G7 | Yetkilendirme: dört rol, LDAP grup eşleme, küme bazında kapsam | Must |
| G8 | Denetim: değiştirilemez kayıt, SIEM/S3 aktarımı, CSV ve PDF rapor | Must |
| G9 | Gözlemlenebilirlik: Prometheus metrikleri, Grafana panosu, Kubernetes Event | Should |
| G10 | Kalite ve dağıtım: otomatik test, Helm, OLM paketi, imzalı imaj | Should |
| G11 | Arayüz Türkçe ve İngilizce | Must |
| G12 | HSM, çoklu küme merkezi (hub), self servis portalı | Won't (bu sürümde) |

## 7. Kabul ölçütleri (özet)

1. Test kümesinde, 20 gün kalmış bir Route sertifikası politika ile otomatik yenilenir; sunulan seri numarası beklenenle eşleşir.
2. El sıkışma başarısız olursa önceki sertifika kendiliğinden geri yüklenir ve alarm gider.
3. API sunucusu sertifikası onay ve bakım penceresi olmadan uygulanamaz; rollout sırasında operatör Degraded olursa geri alınır.
4. Talep eden kişi kendi talebini onaylayamaz.
5. Her yenileme için kim istedi, kim onayladı, hangi CA, eski ve yeni seri, doğrulama sonucu kayıtta vardır; kayıt zinciri doğrulanabilir.
6. Parola, token ve kubeconfig diskte şifreli, arayüzde ve günlükte görünmez.
7. Arayüz telefon ekranında kullanılabilir; Türkçe/İngilizce arasında yeniden başlatmadan geçilir.

## 8. Varsayımlar, riskler, bağımlılıklar

| Risk | Etki | Azaltma |
|---|---|---|
| Hatalı sertifika API sunucusunu erişilemez yapar | Yüksek | Onay + pencere, ön doğrulama, operatör sağlık beklemesi, otomatik geri alma |
| CA'ya ulaşılamaz veya geç yanıt verir | Orta | Asenkron durum (PendingCA), zaman aşımı, yeniden deneme, bildirim |
| Yanlış nesnenin yönetilmesi | Yüksek | Politika eşleşmeden yazma yok, `certrotate.io/ignore` ile hariç tutma |
| Servis hesabı ele geçirilir | Yüksek | En az yetki, ayrı RBAC, şifreli saklama, ağ kısıtı |
| CA entegrasyonlarının gerçek ortamda doğrulanmaması | Orta | Her adaptör için sözleşme testi; üretim öncesi test CA'sında kabul testi şart |
| Kurumda tek kişiye bağımlılık | Orta | Belge, test ve runbook |

Bağımlılıklar: LDAP/AD erişimi ve servis hesabı, CA servis hesabı ve şablon yetkisi, kümeye ağ erişimi (6443) ve ServiceAccount, Slack/Teams/SMTP uç noktaları.

## 9. Sürümler

| Sürüm | İçerik |
|---|---|
| 0.3 | Mimari düzeltmeler, rol modeli, politika, otomatik yenileme, onay, bildirim, Türkçe/İngilizce arayüz |
| 0.4 | AD CS ve Vault adaptörleri, platform sertifikaları, denetim aktarımı ve raporlar |
| 0.5 | EJBCA, ACME, Prometheus/Grafana, Helm, OLM paketi |
| 1.0 | OpenShift test kümesinde kabul testlerinin geçmesi, güvenlik incelemesi, belgeler |

## 10. Kapsam notu: durum depolama

Ürün tanımı başlangıçta CRD ile durum saklamayı öngörüyordu. Uygulama küme dışında da çalışabildiği ve birden fazla kümeyi yönettiği için durum tek bir veri katmanında (SQLite, sonra PostgreSQL) tutulur. Gerekçe `docs/architecture/adr-0002-durum-depolama.md` dosyasındadır. CRD, ileride salt okunur yansıma olarak sunulabilir.
