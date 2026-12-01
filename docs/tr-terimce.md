# Türkçe terimce

Arayüzde (`frontend/js/i18n/tr.js`) ve belgelerde aşağıdaki karşılıklar tutarlı kullanılır.

| İngilizce | Türkçe | Not |
|---|---|---|
| certificate | sertifika | |
| renewal / rotation | yenileme | "rotate" fiili için "yenile" |
| renewal request | yenileme talebi, talep | "istek" kullanılmaz |
| CSR | CSR (sertifika imzalama isteği) | ilk geçtiği yerde açılımı verilir |
| issuer | veren CA | tek başına "Veren" yalnızca sertifika alanı için |
| issued (CA signed) | imzalandı | "düzenlendi" kullanılmaz (düzenle = edit ile karışır) |
| policy | politika | |
| cluster | küme | |
| approval / approver | onay / onaylayıcı | |
| roll back / rollback | geri al / geri alma | |
| maintenance window | bakım penceresi | kısa biçim: "pencere" yalnızca bağlam açıkken |
| freeze period | dondurma dönemi | |
| dry run | kuru çalıştırma | |
| manual / automatic | manuel / otomatik | "elle" yalnızca cümle içinde zarf olarak |
| enabled / disabled | etkin / devre dışı | "aktif" kullanılmaz |
| expired | süresi dolmuş | |
| expiry | sona erme, bitiş tarihi | |
| audit | denetim | |
| owner | sahip | |
| workload | iş yükü | |
| sign in / sign out | oturum aç / oturumu kapat | |
| password | parola | "şifre" kullanılmaz (encrypted = şifreli ayrı kavram) |
| address (URL) | adres | |
| namespace, Route, Secret, Ingress, token | olduğu gibi | Kubernetes/OpenShift nesne adları çevrilmez |
| target | hedef | Yeni sertifikanın yazıldığı nesne (Route, Secret, platform ayarı) |
| finding | bulgu | Sertifika sağlık denetiminin sonucu |
| system certificate | sistem sertifikası | "Sistem dışı" süzgeci bunları gizler |
| setup checklist | ilk kurulum listesi | |

Yazım kuralları: cümle düzeni, sonda ünlem yok, resmî "siz" kipi (emir kipi: "girin", "seçin"), "lütfen" ve "hoş geldiniz" kullanılmaz, hata iletisi ne olduğunu ve ne yapılacağını söyler. Kural `tests/ui/test_i18n.py` içinde otomatik denetlenir (ünlem, emoji, pazarlama sözcükleri).

