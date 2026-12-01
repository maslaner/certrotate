# CertRotate: İşletme el kitabı (runbook)

Bu belge nöbetçi mühendis içindedir. Komutlarda uygulama `certrotate-system` namespace'inde, Deployment adı `certrotate` varsayılmıştır. Helm ile kurulumda adlar `<release>-certrotate` olabilir (`oc -n certrotate-system get deploy`).

Sınır: Aşağıdaki adımlar uygulamanın davranış sözleşmesine (faz makinesi, `certrotate-pending-*` ve `certrotate-prev-*` Secret'ları, metrik adları) dayanır. Secret içindeki anahtar adları gibi ayrıntılar sürüme göre değişebilir; komutlardan önce `oc get secret ... -o yaml` ile doğrulayın.

## 0. İlk bilgi toplama

```bash
NS=certrotate-system
oc -n $NS get pods
oc -n $NS logs deploy/certrotate --tail=200
oc -n $NS get events --sort-by=.lastTimestamp | tail -20
```

- Arayüz: Yenileme sayfasında talebin fazı ve `error` alanı; Denetim kaydında ilgili olaylar.
- Metrik: `certrotate_rotation_requests{phase="Failed"}`, `certrotate_rotation_total{result=~"failed|rolled_back"}`, `certrotate_cluster_up`.
- Günlükte özel anahtar ve token bulunmaz. Şüphelenirseniz `LOG_LEVEL=DEBUG` açmayın, önce güvenlik ekibine bildirin.

## 1. Yenileme başarısız oldu (Failed)

Alarm: `CertRotateRotationFailed`.

1. Talebin hangi fazda düştüğünü bulun (Yenileme sayfası, `error` alanı).
2. Faza göre:
   - PendingCA / Issued: CA tarafı sorunu, bkz. bölüm 4.
   - Doğrulama hatası (açık anahtar uyuşmazlığı, SAN farkı, zincir, kalan süre): CA'dan dönen sertifika CSR ile eşleşmiyor. Doğru CSR'ın imzalandığını doğrulayın:
     ```bash
     openssl req -in talep.csr -noout -modulus | openssl md5
     openssl x509 -in sertifika.pem -noout -modulus | openssl md5
     ```
     Çıktılar aynı olmalı. Değilse CA'dan yeniden imzalama isteyin ve yeniden içe aktarın.
   - Applying: hedef nesne yazılamadı. `oc auth can-i patch routes.route.openshift.io --as=system:serviceaccount:$NS:certrotate -n <hedef-ns>` ile yetkiyi kontrol edin. Salt okunur kurulumda (`rbac.write=false`) bu beklenen davranıştır.
   - Verifying: bölüm 2.
3. Hedef nesne değişmediyse (Applying öncesi hata) hiçbir şey geri alınmaz; nedeni giderip yeni talep açın.
4. Hedef nesne yarım kaldıysa önceki paketi elle geri yükleyin (bölüm 6).

## 2. Geri alındı (RolledBack)

Alarm: `CertRotateRotationRolledBack`. Uygulama yeni sertifikayı yazdı, TLS el sıkışmasında beklenen seri numarasını göremedi ve önceki paketi geri yükledi. Hizmet eski sertifikayla sürüyor; sertifikanın süresi dolmadan çözülmesi gerekir.

Olası nedenler:
- Router/uygulama yeni sertifikayı henüz yüklemedi (Ingress/Secret için Deployment yeniden başlatması uzun sürdü). Sertifikanın yüklenme süresini ve `readinessProbe`'ları kontrol edin.
- Doğrulama bağlantısı hedefe ulaşamadı (CertRotate'ten router'a ağ yolu yok). `VERIFY_CONNECT_HOST` ile router adresi verin ve NetworkPolicy'de `cas` çıkışını kontrol edin.
- Uygulama sertifikayı başka bir katmanda (harici yük dengeleyici, reencrypt hedef) sonlandırıyor; el sıkışmada görülen seri farklı.

Düzelttikten sonra yeni talep açın. Eski talebi yeniden çalıştırmayın.

## 3. Küme erişilemiyor (`CertRotateClusterDown`)

```bash
oc -n $NS logs deploy/certrotate | grep -i cluster | tail
```
- Token süresi dolmuş ya da ServiceAccount silinmiş: Ayarlar > Kümeler'den token'ı yenileyin.
- API sunucusu sertifikası değişti ve kaydedilen CA artık doğrulamıyor: yeni CA paketini kümeye ekleyin. TLS doğrulaması kapatılmaz.
- NetworkPolicy: `networkPolicy.egress.kubeApi.cidrs` içinde ilgili API sunucusu yok.
- `CertRotateDiscoveryStale` birlikte geliyorsa aynı neden çoğu zaman geçerlidir.

## 4. CA'ya ulaşılamıyor

Belirti: talepler PendingCA fazında bekliyor ya da Failed.

1. Pod'dan CA adresine bağlantıyı deneyin (imajda `curl` olmayabilir; Python kullanın):
   ```bash
   oc -n $NS exec deploy/certrotate -- python -c "import socket;socket.create_connection(('ca.corp.local',443),5);print('ok')"
   ```
2. Başarısızsa NetworkPolicy (`networkPolicy.egress.cas`), DNS ve güvenlik duvarını kontrol edin.
3. CA tarafı uzun süre kapalıysa: sertifika bitişine kalan süreye bakın. 7 günden azsa CSR'ı elle CA'ya iletin ve "manual" issuer ile içe aktarın.
4. Kimlik bilgisi (şablon, hizmet hesabı parolası) süresi dolduysa Ayarlar > Issuer'dan güncelleyin.

## 5. API sunucusu sertifikası yenilemesi takıldı

Önemli: Bu sürümün RBAC sözleşmesi `apiservers.config.openshift.io` için yalnızca `get` verir ve `openshift-config` içinde Secret oluşturma yetkisi içermez. Platform sertifikalarını yazmak için ek yetki gerekir (`rbac.extraClusterRules` ile bilinçli olarak eklenmelidir). Yetki yoksa uygulama yalnızca izler, yenileme elle yapılır.

Takıldıysa:

```bash
oc get co kube-apiserver openshift-apiserver
oc get apiserver cluster -o jsonpath='{.spec.servingCerts}'
oc -n openshift-kube-apiserver get pods
oc get nodes
```
1. `kube-apiserver` operatörü `Progressing=True` ise rollout sürüyor; düğüm başına birkaç dakika sürer. Bitmesini bekleyin, tekrar Secret değiştirmeyin.
2. `Degraded` ise ve yeni sertifika bozuksa (yanlış SAN, eksik zincir) `servingCerts` içindeki `namedCertificates` kaydını kaldırarak varsayılan sertifikaya dönün:
   ```bash
   oc patch apiserver cluster --type=json -p '[{"op":"remove","path":"/spec/servingCerts"}]'
   ```
3. Rollout bitince `oc get co` ile tüm operatörlerin `Available=True, Degraded=False` olduğunu doğrulayın.
4. CertRotate'te küme `cluster_up=0` görünebilir: API sunucusunu kullandığı sertifika zinciri değiştiği için kayıtlı CA'yı güncelleyin (bölüm 3).

## 6. Önceki sertifikayı elle geri yükleme

Uygulama eski paketi 7 gün `certrotate-prev-*` Secret'ında tutar.

```bash
oc -n $NS get secret | grep certrotate-prev
oc -n $NS get secret certrotate-prev-XXXX -o jsonpath='{.data}' | jq 'keys'
```

Route için (anahtar adlarını yukarıdaki çıktıya göre uyarlayın):
```bash
get() { oc -n $NS get secret certrotate-prev-XXXX -o jsonpath="{.data.$1}" | base64 -d; }
oc -n <hedef-ns> patch route <ad> --type=merge -p "$(jq -n \
  --arg c "$(get tls.crt)" --arg k "$(get tls.key)" --arg ca "$(get ca.crt)" \
  '{spec:{tls:{certificate:$c,key:$k,caCertificate:$ca}}}')"
```
Kontrol:
```bash
openssl s_client -connect <router>:443 -servername <host> </dev/null 2>/dev/null | openssl x509 -noout -serial -dates
```

Secret (Ingress / `kubernetes.io/tls`) için:
```bash
oc -n <hedef-ns> create secret tls <ad> --cert=<(get tls.crt) --key=<(get tls.key) --dry-run=client -o yaml | oc apply -f -
oc -n <hedef-ns> rollout restart deploy/<tüketen>
```
Elle geri yükledikten sonra CertRotate envanterinde nesne bir sonraki keşifte güncellenir. Ardından otomasyonun aynı sertifikayı yeniden yenilemeye çalışmaması için ilgili talebi iptal edin ya da nesneye geçici olarak `certrotate.io/ignore=true` annotation'ı ekleyin.

## 7. Gizli değerlerin döndürülmesi

### SESSION_SECRET

Etkisi: tüm oturumlar düşer, kullanıcılar yeniden giriş yapar. Veri kaybı yoktur.

```bash
oc -n $NS patch secret certrotate --type=merge -p "{\"stringData\":{\"SESSION_SECRET\":\"$(openssl rand -base64 48 | tr -d '\n')\"}}"
oc -n $NS rollout restart deploy/certrotate
```
(Secret adı Helm kurulumunda `<release>-certrotate`, `deploy/openshift.yaml` ile `certrotate-config`.) Harici Secret kullanıyorsanız (External Secrets) değeri kaynak depoda değiştirin.

### CERTROTATE_SECRET_KEY

Bu anahtar veritabanındaki küme token'larını, issuer ve bildirim kimlik bilgilerini şifreler. Anahtarı değiştirmek, eski anahtarla şifrelenmiş kayıtları okunamaz yapar. Bu sürümde "çift anahtarlı yeniden şifreleme" komutu sözleşmede yoktur; aşağıdaki yöntem güvenlidir ama manuel çalışma gerektirir:

1. Bölüm 8'e göre veritabanı yedeği alın. Eski anahtarı yedeğin yanında saklayın.
2. Yeni Fernet anahtarı üretin:
   ```bash
   python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
   ```
3. Secret'ı güncelleyip yeniden başlatın.
4. Küme, issuer, LDAP ve bildirim kimlik bilgilerini arayüzden yeniden girin (kayıtlar okunamayacağı için uygulama hata verir).
5. Doğrulayın: kümeler `cluster_up=1`, test bildirimi başarılı.
6. Geri dönüş: eski anahtarı Secret'a koyup yedeği geri yükleyin.

Anahtar kaybedilirse (yedek yoksa) şifreli ayarlar kurtarılamaz; kümeler ve issuer yeniden tanımlanır. Zincirli denetim kaydı etkilenmez.

## 8. SQLite yedekleme ve geri yükleme

Veritabanı: `$DATA_DIR/certrotate.db` (WAL kipi; `-wal` ve `-shm` dosyaları olabilir). Tek kopya çalışır.

Yedek (çalışırken, tutarlı):
```bash
oc -n $NS exec deploy/certrotate -- python -c "
import sqlite3
s=sqlite3.connect('/data/certrotate.db'); d=sqlite3.connect('/tmp/backup.db'); s.backup(d); d.close()"
oc -n $NS cp $(oc -n $NS get pod -l app.kubernetes.io/name=certrotate -o name | head -1 | cut -d/ -f2):/tmp/backup.db ./certrotate-$(date +%F).db
```
(`deploy/openshift.yaml` ile kurulumda pod seçici `app=certrotate`.) Yedek dosyası şifreli kimlik bilgileri ve denetim kaydı içerir; `CERTROTATE_SECRET_KEY` ile birlikte ama ayrı kasada saklayın. Günlük yedek önerilir (CronJob ya da PVC anlık görüntüsü).

Geri yükleme:
```bash
oc -n $NS scale deploy/certrotate --replicas=0
oc -n $NS debug deploy/certrotate --as-root=false -- sleep 3600     # PVC'yi bağlayan geçici pod
# başka terminalde:
oc -n $NS cp ./certrotate-YYYY-MM-DD.db <debug-pod>:/data/certrotate.db
oc -n $NS exec <debug-pod> -- rm -f /data/certrotate.db-wal /data/certrotate.db-shm
# debug pod'unu kapatın
oc -n $NS scale deploy/certrotate --replicas=1
```
Sonra `/api/ready` ve Denetim kaydı bütünlük doğrulamasını (hash zinciri) çalıştırın. Yedekten sonraki yenilemeler veritabanında yoktur; hedef nesnelerin gerçek durumu bir sonraki keşifte okunur, yarım kalmış talepleri elle kontrol edin.

## 9. Yükseltme

1. Yedek alın (bölüm 8), `CERTROTATE_SECRET_KEY` yedeğini doğrulayın.
2. Devam eden yenileme yoksa (`certrotate_rotation_requests{phase=~"Applying|Verifying"} == 0`) yükseltin. Strateji Recreate olduğundan kısa kesinti olur; yenileme motoru kaldığı yerden devam eder.
3. ```bash
   helm upgrade certrotate charts/certrotate -n certrotate-system --reuse-values --set image.tag=X.Y.Z
   oc -n certrotate-system rollout status deploy/certrotate
   ```
   `deploy/openshift.yaml` ile kurulumda imaj etiketini düzenleyip `oc apply -f` çalıştırın. RBAC değişikliği olan sürümlerde ClusterRole'ler de güncellenir; sürüm notlarını okuyun.
4. Doğrulama: `/api/ready`, Prometheus'ta `certrotate_cluster_up == 1`, yeni bir keşif turu.
5. Geri dönüş: `helm rollback` yalnızca şema değişmediyse güvenlidir. Şema geçişi içeren bir sürümden dönüşte uygulama sürümünü ve bölüm 8 yedeğini birlikte geri yükleyin.
