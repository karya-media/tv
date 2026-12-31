# Validasi Stream: HTTP dan FFprobe

Dokumen ini menjelaskan cara `iptv-manager report` memeriksa apakah sebuah channel
benar-benar bisa diputar, apa arti setiap status, dan cara mengatur perilakunya.

Dokumen ini mencakup dua tahap: pemeriksaan stream yang akurat (HTTP dan FFprobe) dan
pengeluaran channel yang benar-benar mati dari playlist (karantina, lihat bagian
"Channel offline dikeluarkan").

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

## Channel offline dikeluarkan (karantina)

Channel yang **terbukti mati** dikeluarkan dari semua playlist yang diterbitkan, tetapi hanya
setelah bukti yang cukup, dan kembali otomatis begitu hidup lagi.

**Aturannya**

1. **Hanya bukti pasti yang dihitung.** Satu "hitungan mati" diberikan hanya untuk hasil
   `offline` atau `dns_error` (kesehatan `inactive`). Timeout, blokir wilayah, error SSL,
   error 5xx, dan stream yang lolos HTTP tapi tidak terbaca FFprobe (kesehatan `recheck`)
   **tidak menambah dan tidak menghapus hitungan**. Channel yang belum sempat diperiksa karena
   batas waktu juga tidak dihitung.
2. **Harus dari pemeriksaan terpisah.** Hitungan baru hanya ditambah bila sudah lewat
   `IPTV_QUARANTINE_MIN_INTERVAL_MINUTES` (60) sejak hitungan terakhir, sehingga beberapa run
   beruntun (misalnya run terjadwal lalu run dari push) tidak dihitung sebagai tiga bukti.
3. **Dikeluarkan pada hitungan ke-3** (`IPTV_QUARANTINE_STRIKES`). Dengan jadwal tiap 2 jam itu
   sekitar 4 sampai 6 jam sejak pertama gagal; bisa lebih lama bila GitHub melewati jadwal.
4. **Pulih otomatis.** Satu hasil `active` langsung menghapus catatan channel itu dan
   mengembalikannya ke playlist. Channel yang dikeluarkan tetap diperiksa di setiap run, jadi
   pemulihan tidak perlu campur tangan.
5. **Pengaman gangguan jaringan.** Jika kurang dari 5% stream terbaca dalam satu run (dari
   sedikitnya 50 stream), run itu dianggap tidak dapat dipercaya dan **tidak mengubah riwayat
   sama sekali**. Jaringan runner yang bermasalah tidak bisa mengosongkan playlist.
6. Channel yang sudah tidak ada di sumber dilupakan dari riwayat.
7. **Channel yang dikecualikan tidak pernah diberi hitungan dan tidak pernah dikeluarkan.**
   Pemeriksaan berjalan dari server GitHub di luar negeri, jadi gagal dari sana belum tentu
   berarti channel mati untuk Anda. Dikecualikan otomatis: channel yang namanya bertanda
   `[Geo-blocked]` (atau `[Geo-restricted]`), karena sumbernya sendiri menyatakan channel itu
   hanya bisa dibuka dari wilayah tertentu. Sisanya bisa Anda daftarkan di
   `data/quarantine_exempt.txt` (lihat di bawah).

**Yang dikeluarkan dan yang tidak**

- Dikeluarkan dari **semua** bundle: bundle `*` (`all.m3u`), bundle berbasis `group:`, dan
  bundle berbasis nama file.
- **File sumber di `data/categories/` tidak pernah diubah.** Hanya hasil yang diterbitkan.
- Penomoran `tvg-chno` tetap berurutan tanpa lompatan setelah pengurangan.
- Bundle yang seluruh channel-nya mati ditulis ulang kosong (hanya `#EXTM3U`), bukan dibiarkan
  berisi file lama.
- `iptv-manager merge` dan `report --skip-streams` menghormati karantina yang sudah ada, tetapi
  tidak memperbarui riwayat (tidak ada hasil validasi baru).

**Berkas riwayat:** `data/validation_history.json`, di-commit oleh pipeline agar bertahan antar
run. Isinya hanya channel yang punya hitungan mati, jadi kecil. Entri hanya berubah bila ada hal
berarti (hitungan bertambah atau status berubah), sehingga channel yang tetap mati tidak membuat
file berubah di setiap run.

**Melihat apa yang dikeluarkan:** laporan memuat bagian "Offline Channels Removed" (HTML),
`quarantine` (JSON), dan sheet "Removed (offline)" (XLSX): nama, URL, status terakhir, jumlah
pemeriksaan mati, dan sejak kapan gagal.

**Mengecualikan channel atau penyedia tertentu:** isi `data/quarantine_exempt.txt`, satu entri
per baris (baris `#` diabaikan):

```
host:edge.metrotvnews.com      hostname persis
host:*.dens.tv                 dens.tv beserta semua subdomainnya
name:Metro TV HD               nama channel persis (huruf besar/kecil diabaikan)
```

Cara memastikan channel perlu dikecualikan: buka URL-nya dari HP atau PC di Indonesia. Jika bisa
diputar di sana tetapi muncul di laporan "Offline Channels Removed", daftarkan di berkas itu.
Pengecualian berlaku segera: `merge` langsung menampilkan kembali channel yang sebelumnya
dikeluarkan, dan run penuh berikutnya menghapus catatannya. Berkas yang salah format diabaikan
dengan peringatan (aturan `[Geo-blocked]` tetap berlaku).

**Mengendalikan:**


- Matikan seluruhnya: `IPTV_QUARANTINE_STRIKES=0`.
- Kembalikan satu channel secara manual: hapus entrinya dari `data/validation_history.json`.
- Reset semua: hapus file itu.
- Berkas yang rusak diabaikan dengan peringatan (tidak ada channel yang dihapus).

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
| `IPTV_QUARANTINE_STRIKES` | 3 | Pemeriksaan mati terpisah sebelum channel dikeluarkan (0 = nonaktif) |
| `IPTV_QUARANTINE_MIN_INTERVAL_MINUTES` | 60 | Jarak minimal antar hitungan mati |
| `IPTV_QUARANTINE_MIN_ACTIVE_RATIO` | 0.05 | Di bawah ini, run dianggap tidak dapat dipercaya |
| `IPTV_QUARANTINE_GUARD_MIN_SAMPLE` | 50 | Jumlah stream minimal agar pengaman itu berlaku |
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
- Channel yang terbukti mati kini hilang dari playlist (lihat bagian karantina), sehingga
  jumlah channel di `all.m3u` dan bundle lain bisa turun dari waktu ke waktu.
- Run lebih lama karena ada retry dan FFprobe. Batas waktu di atas menjaga total run
  tetap di bawah batas job.
