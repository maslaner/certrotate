# ADR-0002: Durumu CRD yerine veri katmanında saklamak

Durum: kabul edildi (ürün tanımındaki CRD tercihinden sapma).

Bağlam: Başlangıçta durumun Issuer, RotationPolicy ve ManagedCertificate CRD'lerinde tutulması planlandı. Uygulama küme dışında çalışabiliyor ve birden fazla kümeyi yönetiyor. CRD'ler her kümeye kurulmak zorunda olurdu, çok kümeli görünüm için ayrı bir toplayıcı gerekirdi, uzun denetim geçmişi etcd'ye uygun değildir.

Karar: Durum bir depo arayüzü arkasında SQLite (WAL) ile tutulur; PostgreSQL ikinci gerçekleme olarak eklenebilir. Gizli alanlar uygulama anahtarıyla şifrelenir.

Sonuçlar: Tek kopya sınırı vardır (SQLite). Küme içi GitOps isteyenler için ManagedCertificate'in salt okunur CRD yansıması ileride eklenebilir. Yedekleme tek dosya veya veritabanı dökümüdür.
