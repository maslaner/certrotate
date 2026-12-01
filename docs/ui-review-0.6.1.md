# Arayüz incelemesi 0.6.1

Kapsam: tüm sayfalar ve akışlar demo sunucuda gerçek Chromium ile açıldı (masaüstü 1440x900 ve 1280/1366, tablet 820, telefon 390; TR ve EN; açık ve koyu tema; yönetici ve izleyici). Ekran görüntüleri tek tek incelendi. Aşağıda bulgular önem sırasıyla, yapılan değişiklikle birlikte.

Genel durum: görünüm zaten ağırbaşlı (tek vurgu rengi, düz yüzeyler, gradyan/parıltı/emoji yok, dil kuru ve yönetici tonunda). Bu sürümde ağırlık görünümün değiştirilmesinde değil, taşma/kırpılma hatalarında, eksik yardımda ve klavye/çevrimdışı davranışında.

## Yüksek

| Bulgu | Değişiklik |
|---|---|
| 1280-1439 px genişlikte üst çubuk taşıyor, kullanıcı menüsü ekranın dışına düşüyor (gövde `overflow-x: hidden` olduğu için fark edilmiyordu). | Çekmece menü eşiği 1279 px'e çıkarıldı; 1280-1439 px arasında düğme boşlukları ve küme seçici daraltıldı, kullanıcı adı gizlendi. Test: `test_topbar_fits_common_laptop_widths`. |
| Sağlık sayfasında tablolar her grupta farklı sütun genişliğine sahip, "Kalan gün" başlığı ve bulgu metni kırpılıyor. | Sabit tablo düzeni, sütun genişlikleri, bulgu metni satıra sarılıyor. Test: `test_health_table_headers_not_clipped`. |
| Telefonda süzgeç alanları dikey esneyip yüzlerce piksellik boşluk bırakıyor (Sertifikalar, Sağlık). | Süzgeçler iki sütunlu ızgara. |
| "Sistem dışı" düğmesi komut paletinde ve Sağlık sayfasında yok. | İkisine de `scopeFilter` eklendi; seçim hatırlanıyor, arama isteğine `scope` gidiyor, Sağlık'ta `sys` adres parametresi var. Testler: `test_scope`/`test_polish`. |
| Sunucu yanıt vermediğinde yalnızca boş/hatalı bölümler görünüyor. | Üstte "Sunucuya ulaşılamıyor" bandı ve Yeniden dene düğmesi (`/api/health` yoklaması, sonra sayfa yenilenir). |

## Orta

| Bulgu | Değişiklik |
|---|---|
| Sertifikalar tablosu 1440 px'te bile yatay kaydırıyor; Sahip sütunu satır yüksekliğini bozuyor. | Etiketler ad hücresinin altına alındı (sütun kalktı), kısaltma uzunlukları düşürüldü, sahip hücresi tek satır. Bulgular ve Aşama sütunları hâlâ kaydırmayla görünür (sütun sayısı 10; ayrıntı için "Kalan sorunlar"). |
| Süzgeç seçicilerinde "Etiket", "Herhangi bir bulgu" gibi tutarsız ilk seçenek adları. | "Tüm etiketler", "Tüm bulgular". |
| Etkin süzgeçler yalnızca seçicilerde görünüyor; tek tek kaldırılamıyor. | Sertifikalar'da kaldırılabilir süzgeç çipleri. |
| Pano'da "Günlük tamamlanan yenileme" grafiğinin gün etiketleri üst üste biniyor. | Her beşinci gün etiketi; tam tarih ipucunda. |
| Yardım yok; terimler ve yaşam döngüsü yalnızca kılavuzda. | Yardım sayfası (`#/help`, kullanıcı menüsü, komut paleti, `g y`): yaşam döngüsü aşamaları, durum açıklamaları, sözlük, kısayollar. |
| İlk kurulumda Pano boş durum metniyle bitiyor. | Gerçek duruma göre üç adımlı kurulum listesi (küme, veren CA, politika). Yönetici olmayanlara kimin tamamlayacağı yazılır. |
| Klavye kısayolu yok. | `/` aramaya odaklanır, `?` kısayol listesi, `g` + harf sayfaya gider; yazı alanındayken ve pencere açıkken çalışmaz. |
| Ayarlar formlarında kaydedilmemiş değişiklik uyarısı yok. | Ayarlar'da uygulama içi bağlantıdan ayrılırken onay penceresi, sekme kapatma/yenilemede tarayıcı uyarısı; başarı bildirimi bayrağı temizler. |
| Politika içe aktarma penceresinde tarayıcının yerleşik dosya düğmesi (İngilizce, uyumsuz görünüm). | Kılavuzdaki düğme biçimiyle dosya seçici, seçilen dosya adı gösterilir. |
| İskelet yükleme animasyonu gradyan kullanıyor. | Düz renkli, opaklık animasyonu; `prefers-reduced-motion` altında durur. |

## Düşük / yargıya bağlı

- Kullanıcılar sayfası (yönetici, TR) incelendi: sorun yok.
- LDAP, SSO, Güvenlik, Kümeler, Veren CA ve Sistem ayarları sekmeleri incelendi; ipuçları zaten alan altında (LDAP süzgeci, veren türleri, politika seçicileri, geri alma davranışı). Ek metin yazılmadı.
- Koyu tema: kontrast testleri geçiyor, görsel olarak sorun görülmedi.
- Sertifika sayfası, talep sayfası, onaylar, takvim, denetim, bildirimler: yerleşim sorunu yok.

## Değerlendirilip yapılmayanlar

- Sütun sıralama, yapışkan tablo başlığı, adres senkronlu süzgeçler, kayıtlı görünümler, göreli+mutlak zaman ipucu, hata kodu çevirisi, oturum süresi dolunca aynı sayfaya dönüş zaten vardı.
- Sayfa başına satır seçici eklenmedi: liste 50 satırlık sabit sayfalarla ve istemci tarafı süzgeçle 5000 kayıtta da kullanılabilir kalıyor (yalnızca 50 satır çizilir); ölçüm yapılmadı, bkz. "Doğrulanmayanlar".
- Her silme için yazarak onay istenmedi: onay pencereleri nesnenin adını söylüyor; yazarak onay yalnızca zaten kullanılan tehlikeli işlemlerde kaldı.

## Doğrulanmayanlar

- Gerçek ekran okuyucu (NVDA/VoiceOver) ile denenmedi; erişilebilirlik testleri el yazımı DOM denetimleridir.
- Yalnızca Chromium; Firefox ve Safari denenmedi.
- 5000 sertifikalık envanterle ölçüm yapılmadı (demo veri 70 kayıt).
- Sunucu tarafı sayfalama kullanılmıyor; liste tüm kaydı bir kerede çekip istemcide süzüyor. 5000 kayıtta bu yük ve JSON boyutu artırır; gerekirse `limit/offset` ve `X-Total-Count` kullanan sunucu tarafı süzgece geçmek ayrı iştir.
