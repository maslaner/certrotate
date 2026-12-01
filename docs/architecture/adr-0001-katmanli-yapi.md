# ADR-0001: Katmanlı paket yapısı ve adaptör arayüzleri

Durum: kabul edildi.

Bağlam: Sertifika noktaları (Route, Secret, platform) ve CA'lar (AD CS, EJBCA, Vault, ACME) zamanla artacak. İlk sürümde iş mantığı API ve küme erişimiyle iç içeydi.

Karar: `api → services → domain` ve `services → adapters/infra` yönünde bağımlılık. Adaptörler `typing.Protocol` ile tanımlanır; kayıt defteri (registry) tür adından örnek üretir.

Sonuçlar: Yeni bir CA tek dosya ve bir kayıt satırıdır. Servisler sahte adaptörlerle test edilir. Dosya sayısı artar, ancak değişiklik alanı küçülür.
