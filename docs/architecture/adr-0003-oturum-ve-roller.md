# ADR-0003: Çerez oturumu ve dört rol

Durum: kabul edildi.

Bağlam: JWT'nin tarayıcı belleğinde tutulması XSS durumunda çalınmasına açıktır. İki rol (yönetici, izleyici) onay akışı için yetersizdir.

Karar: Oturum HttpOnly, SameSite=Strict çerezdir; değiştirme istekleri `X-CertRotate-CSRF` başlığı ister. API istemcileri için Bearer başlığı da kabul edilir. Roller: izleyici, operatör, onaylayıcı, yönetici; LDAP grupları ile eşlenir, en yüksek rol geçerlidir. Talep eden kişi kendi talebini onaylayamaz.
