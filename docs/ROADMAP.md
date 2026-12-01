# CertRotate geliştirme planı (ilk 10 madde)

1. **CA entegrasyonları:** AD CS (certsrv/NTLM), sonra EJBCA, Vault PKI ve ACME. Şu an CSR üretilip sertifika elle içe aktarılıyor; hedef CSR'ın CA'ya otomatik gitmesi.
2. **Otomatik yenileme:** RotationPolicy kavramı (renewBefore, bakım penceresi cron, onay gerekliliği). Süresi yaklaşan sertifika pencere açılınca kendiliğinden yenilenir.
3. **OpenShift kritik noktaları:** APIServer, OAuth, image registry ve trust bundle adaptörleri; ClusterOperator rollout beklemesi ve Degraded olursa otomatik geri alma.
4. **Onay akışı:** Slack/Teams butonlu onay, çift onay (iki kişi) ve onaylayanın denetim kaydına yazılması.
5. **Bildirimler:** 30/14/7/1 gün uyarıları, e-posta + Slack/Teams + webhook; başarısız ve geri alınan yenilemeler için alarm.
6. **Durumun CRD'ye taşınması:** Şimdiki JSON dosyası yerine Issuer / RotationPolicy / ManagedCertificate CRD'leri; çok kopya (HA) çalışabilme ve GitOps uyumu.
7. **Kapsam ve yetki daraltma:** Namespace etiketiyle kapsam, secret erişimini azaltan RBAC profilleri, kümeye göre ayrı roller (küme bazlı admin/izleyici) ve LDAP grup eşlemesi.
8. **Denetim ve raporlama:** Denetim kaydını S3/MinIO'ya veya SIEM'e (syslog) aktarma, değiştirilemez kayıt, denetçiye PDF/CSV envanter ve yenileme raporu.
9. **Prometheus ve gözlemlenebilirlik:** certrotate_certificate_expiry_seconds, rotation_total{result}, Grafana panosu ve ServiceMonitor; ayrıca Kubernetes Event üretimi.
10. **Kalite ve dağıtım:** OpenShift'te e2e testi (CRC), arayüz testleri (Playwright), Helm chart + OLM bundle, imzalı imaj, oturum için HttpOnly çerez ve parola/secret yönetimi (Vault/External Secrets).
