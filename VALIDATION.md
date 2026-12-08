# Validasi Stream: HTTP dan FFprobe

Dokumen ini menjelaskan cara `iptv-manager report` memeriksa apakah sebuah channel
benar-benar bisa diputar, apa arti setiap status, dan cara mengatur perilakunya.

Ini **tahap 1**. Yang belum ada (tahap berikutnya): riwayat validasi lintas run,
karantina, dan pengeluaran channel yang terbukti mati dari playlist. Saat ini hasil
validasi hanya tampil di laporan dan dipakai untuk memilih varian terbaik; **tidak ada
channel yang dihapus dari playlist hanya karena hasil validasi**.

## Cara kerja

1. **Pemeriksaan HTTP.** Untuk setiap channel dikirim satu `GET` dan satu potongan kecil
   awal isi stream dibaca (koneksi lalu ditutup; stream tidak diunduh). Status 200 saja
   tidak cukup. Channel dianggap `online` hanya jika isi yang diterima:
   - tidak kosong,
   - bukan halaman HTML dan bukan dokumen JSON (halaman error yang dikirim dengan status 200),
   - untuk HLS (`.m3u8` atau content-type `mpegurl`): diawali `#EXTM3U`.
2. **Pemeriksaan FFprobe** (selektif). Stream yang lolos HTTP diperiksa dengan FFprobe untuk
   memastikan benar-benar bisa dibaca dan untuk mencatat resolusi serta codec. Channel yang
   ada di `data/channel_order.txt` diperiksa lebih dulu, sampai batas jumlah per run.
3. **Laporan** (JSON, CSV, XLSX, HTML) memuat status, kesehatan, hasil FFprobe, resolusi,
   dan codec.

## Status dan kesehatan

| Status | Artinya | Contoh | Kesehatan |
|---|---|---|---|
| `online` | Isi stream diterima dan valid | TS atau HLS sehat | `active` |
| `offline` | Stream jelas tidak ada | 404/410, koneksi ditolak, halaman HTML/JSON, HLS tanpa `#EXTM3U` | `inactive` |
| `dns_error` | Domain tidak ditemukan | Penyedia sudah hilang | `inactive` |
| `timeout` | Tidak ada data sebelum batas waktu | Server lambat | `recheck` |
| `ssl_error` | Masalah sertifikat | Sertifikat kedaluwarsa | `recheck` |
| `geo_restricted` | Diblokir (403/451) | Pembatasan wilayah | `recheck` |
| `error` | Tidak meyakinkan | 5xx, 429, isi kosong | `recheck` |

Kesehatan menyederhanakan status jadi tiga keputusan:

- `active`: aman dipakai.
- `inactive`: tampaknya benar-benar mati.
- `recheck`: belum pasti. **Kegagalan sementara atau blokir wilayah tidak pernah dianggap
  channel mati.** Channel seperti ini dipertahankan dan diperiksa lagi.

Stream yang lolos HTTP tetapi gagal dibaca FFprobe juga berstatus `recheck`.
Jika FFprobe sendiri tidak bisa dijalankan (misalnya binary tidak terpasang), hasil
channel dibiarkan apa adanya; itu masalah lingkungan, bukan bukti tentang channel.

## Retry

Hanya kegagalan yang mungkin sementara (`timeout`, `error`) yang diulang, dengan jeda,
bukan langsung beruntun. Hasil yang sudah pasti (404, 403, koneksi ditolak) tidak diulang.

## Batas waktu

Seluruh fase validasi dibatasi (`IPTV_VALIDATION_DEADLINE_SECONDS`). Channel yang belum
sempat diperiksa saat batas tercapai dicatat sebagai `error` ("not validated: validation
deadline reached"), sehingga berkesehatan `recheck`, bukan `inactive`. Dengan begitu satu
run yang lambat tidak melewati batas job GitHub Actions (90 menit) dan tidak membuat
channel yang hanya belum terjangkau tersingkir.

## Pengaturan

Semua bisa diatur lewat environment variable berawalan `IPTV_`.

| Variabel | Bawaan | Fungsi |
|---|---|---|
| `IPTV_VALIDATION_TIMEOUT_SECONDS` | 10 | Batas waktu satu percobaan |
| `IPTV_VALIDATION_RETRIES` | 2 | Total percobaan per stream (2 = satu kali ulang) |
| `IPTV_VALIDATION_RETRY_DELAY_SECONDS` | 2 | Jeda antar percobaan |
| `IPTV_VALIDATION_MAX_CONCURRENCY` | 50 | Pemeriksaan HTTP bersamaan |
| `IPTV_VALIDATION_DEADLINE_SECONDS` | 2400 | Batas total fase validasi |
| `IPTV_FFPROBE_MAX_STREAMS` | 300 | Jumlah stream yang di-FFprobe per run (0 = nonaktif) |
| `IPTV_FFPROBE_MAX_CONCURRENCY` | 8 | FFprobe bersamaan |
| `IPTV_FFPROBE_TIMEOUT_SECONDS` | 15 | Batas waktu satu FFprobe |
| `IPTV_FFPROBE_DEADLINE_SECONDS` | 600 | Batas total fase FFprobe |

Opsi CLI: `iptv-manager report --ffprobe-limit N` menimpa `IPTV_FFPROBE_MAX_STREAMS`
untuk satu kali jalan (`0` mematikan FFprobe). `--skip-streams` melewati validasi dan FFprobe.

## Kolom baru di laporan

- **JSON**: `streams.timeout`, `streams.geo_restricted`, `streams.health`
  (`active`/`inactive`/`recheck`), `streams.ffprobe` (`probed`/`readable`); tiap stream
  mendapat `health`, `ffprobe`, dan `media_info`.
- **CSV** (kolom ditambahkan di akhir): `health`, `ffprobe`, `resolution`, `video_codec`,
  `audio_codec`.
- **XLSX**: ringkasan baru di sheet Summary, serta kolom Health, FFprobe, Resolution,
  Video Codec, Audio Codec di sheet Streams.
- **HTML**: kartu ringkasan baru dan kolom Health, FFprobe, Media.

Nilai `ffprobe`: `readable`, `unreadable`, atau `not_probed`.

## Perubahan perilaku yang perlu diketahui

- Validator memakai `GET` (bukan `HEAD`), jadi sedikit lebih berat dan lebih lama per
  channel, tetapi jauh lebih akurat.
- Channel yang menjawab 200 dengan halaman HTML atau JSON sekarang `offline`; sebelumnya
  lolos sebagai online.
- 404/410 sekarang `offline` (sebelumnya `error`); 451 sekarang `geo_restricted`.
- Pemilihan varian terbaik (`--max-variants`) kini mengutamakan channel berkesehatan
  `active`. Batas varian tetap nonaktif secara bawaan.
- Run lebih lama karena ada retry dan FFprobe. Batas waktu di atas menjaga total run
  tetap di bawah batas job.
