# TFF Fantezi Taktik: veri ve sayfalar

TFF Fantezi Taktik uygulamasının okuduğu maç verisi ile destek ve gizlilik sayfaları.

- `build_data.py` Süper Lig maç istatistiklerini çeker, fantezi puanını hesaplar ve `public/season.json` dosyasını yazar.
- `.github/workflows/update.yml` bunu maç günlerinde saatte bir, diğer günlerde günde iki kez çalıştırır ve `public/` klasörünü yayınlar.
- `turkce_adlar.json` oyuncu adlarının Türkçe yazımı, `resmi_mevki.json` oyundaki mevkiler.

Resmi bir proje değildir; Türkiye Futbol Federasyonu ve TFF Fantezi Lig ile bağlantısı yoktur.
