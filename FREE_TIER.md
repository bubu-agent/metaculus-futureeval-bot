# Opsi $0 — test run bot GRATIS (tanpa keluar uang)

**Status riset:** 24 Des 2026, dari dokumentasi publik + pembacaan kuota
pihak ketiga yang dicek terhadap halaman resmi provider. Angka kuota
**berubah tanpa pemberitahuan** — cek ulang di console masing-masing
provider saat febri membuat akun. **Tidak ada akun yang dibuat dan tidak
ada API key yang dibuat dalam riset ini** — semua langkah signup di bawah
adalah "langkah butuh febri".

## Kesimpulan singkat

**Ya, template bisa jalan end-to-end GRATIS untuk test run** — tapi TIDAK
untuk satu musim penuh. Bot Testing Area (1 pertanyaan per tipe) dan
MiniBench selektif sangat bisa di $0. Satu musim penuh (325 pertanyaan)
di $0 rapuh: kuota harian habis di hari ramai (5–10 pertanyaan terbuka
bersamaan), dan model gratis lebih lemah dari frontier.

Jalur $0 yang paling masuk akal: **Gemini 3 Flash-Lite gratis sebagai
forecaster utama (500 request/hari)**, cadangan OpenRouter `:free`
(50/hari) + Groq `gpt-oss-120b` (100/hari). Riset dari API publik gratis
(Polymarket/Manifold/Kalshi — tanpa kunci). Itu persis yang dikonfigurasi
tier `free` di `config.yaml`.

## 1. Gemini API free tier (Google AI Studio)

| Model | Model ID persis (API) | RPM | RPD | TPM | Keterangan |
|---|---|---|---|---|---|
| Gemini 3.5 Flash-Lite | `gemini-3.5-flash-lite` | 15 | 500 | 250.000 | **Paling longgar — pilihan utama $0** |
| Gemini 3.1 Flash-Lite | `gemini-3.1-flash-lite` | 15 | 500 | 250.000 | Cadangan 1:1 |
| Gemini 3.6 Flash | `gemini-3.6-flash` | 5 | 20 | 250.000 | Kuota harian kecil — darurat |
| Gemini 3 Pro / 2.5 Pro | 0 | 0 | — | TIDAK ada di free tier |

> **KOREKSI ID (24 Des 2026, terverifikasi halaman resmi Google):** ID model
> resmi adalah `gemini-3.5-flash-lite` dan `gemini-3.1-flash-lite`
> (https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite).
> ID lama tanpa versi (`gemini-3-flash-lite`) TIDAK ADA di daftar resmi.
> `gemini-3.5-flash` SUDAH DEPRECATED — request otomatis di-route ke
> `gemini-3.6-flash`, jadi config memakai `gemini-3.6-flash` langsung.
> Rantai fallback tier free di `config.yaml`: 3.5 Flash-Lite → 3.1
> Flash-Lite → Groq gpt-oss-120b → Groq Qwen 3.8-27B → OpenRouter `free`
> → Nemotron 3 Ultra `:free` → GLM-5.3 `:free` → Z.ai GLM-4.7-Flash
> → Gemini 3.6 Flash (darurat). Throttle RPM + penghitung kuota harian
> aktif (ensemble/quota.py + ensemble/fallback.py).

- **Biaya:** $0. **Kartu:** tidak perlu. **Signup:** akun Google → buat
  API key di Google AI Studio — *langkah butuh febri*.
- Kuota **per project, bukan per key** (key kedua tidak menambah kuota);
  reset harian **00:00 Pacific**.
- **Grounding Google Search TIDAK tersedia di free tier** untuk Gemini 3
  (butuh proyek berbayar) — riset web native tidak bisa di $0 lewat Gemini.
- Data free tier **boleh dipakai Google untuk melatih model** (syarat layanan).
- Angka di atas adalah pembacaan proyek gratis di AI Studio, Okt–Des 2026
  (sumber lama menyebut 15 RPM / 1.500 RPD untuk Flash — sudah turun).
- **Kapasitas bot:** 1 forecast = 1 call. Flash-Lite 500 RPD ≈ 250
  pertanyaan/hari (bila 2 call/pertanyaan: forecast + ringkas riset).
  Rata-rata musim: ~2,7 pertanyaan/hari — cukup. Hari ramai (10
  pertanyaan sekaligus, masing-masing 1 call): 10 call — cukup. Yang
  tidak cukup: riset berat multi-call per pertanyaan.

## 2. OpenRouter model gratis (`:free`)

| Batas | Akun baru (belum pernah beli kredit) | Setelah pernah beli $10 kredit |
|---|---|---|
| Request/menit | 20 | 20 |
| Request/hari | 50 | 1.000 |

- **Biaya:** $0 per token untuk model ber-ID akhiran `:free` (dan router
  `openrouter/free`). **Kartu:** tidak perlu untuk model gratis.
  **Signup:** email/GitHub di openrouter.ai — *langkah butuh febri*.
- Reset harian **00:00 UTC**. Request gagal tetap dihitung ke kuota harian.
- **Daftar model berputar** (Des 2026: ~12–14 ID `:free`, mis. Google
  Gemma 4 31B, NVIDIA Nemotron, Z.ai, Liquid — tidak ada model frontier
  Claude/GPT/Gemini Pro). Jangan pin satu ID `:free` di config; pakai
  `openrouter/free` (router) atau cek katalog saat jalan.
- **Kapasitas bot:** 50 RPD ≈ 25 pertanyaan/hari (2 call/pertanyaan).
  Cukup untuk test run + MiniBench selektif, bukan musim penuh.
- Catatan: beli $10 kredit sekali menaikkan batas ke 1.000/hari — tapi
  itu **uang keluar ($10)**, di luar jalur $0, dan butuh keputusan febri.

## 3. Groq free tier

| Model | RPM | RPD | TPM | TPD |
|---|---|---|---|---|
| `openai/gpt-oss-120b` | 10 | 100 | 8.000 | 200.000 |
| `openai/gpt-oss-20b` | 10 | 100 | 8.000 | 200.000 |
| `qwen/qwen3.8-27b` | 10 | 100 | 8.000 | 200.000 |

- **Biaya:** $0. **Kartu:** tidak perlu. **Signup:** akun GroqCloud →
  API key — *langkah butuh febri*.
- Limit **per organisasi**, bukan per key. Dipotong 14 Des 2026 dari
  30 RPM / 1.000 RPD → 10 / 100; token tidak berubah.
- **TPD 200.000 yang membatasi:** 1 call forecast (~4.000 token
  prompt+output) → ~50 call/hari, sebelum RPD 100 tercapai.
- Modelnya open-weight (gpt-oss, Qwen) — di bawah frontier, tapi punya
  reasoning; cukup untuk test run.
- **Kapasitas bot:** ~25–50 pertanyaan/hari (2 call/pertanyaan @ ~4rb token).

## 4. Opsi gratis lain (dinilai, tidak dipakai)

| Opsi | Penilaian |
|---|---|
| AskNews Pro gratis | **Jendela daftar 1–14 Jan 2027** (email ke metaculus@asknews.app + LinkedIn terverifikasi). Akses Pro 4 bulan, 75 slot. Ini riset berita gratis terbaik — tapi butuh langkah febri (LinkedIn + email). Tanpa ini, riset berita $0 hanya dari API publik. |
| Exa / Tavily | **SUDAH DI-WIRING (24 Des 2026).** Exa free tier $10 kredit/bulan (~2.500 Lite search) + Tavily gratis 1.000 kredit/bulan, keduanya TANPA kartu. Provider `exa` + `tavily` di tier free; di-skip anggun bila kunci belum ada (secret `EXA_API_KEY` / `TAVILY_API_KEY`). |
| GitHub Actions (hosting) | **$0 untuk repo publik** (menit Actions gratis). Sudah dipakai repo ini. |
| cron-job.org | Gratis, pemicu eksternal 2x/jam (cron GitHub tidak bisa diandalkan ~22%). |

## 5. Bisa jalan apa di $0?

| Skenario | $0 bisa? | Catatan |
|---|---|---|
| `python ensemble_bot.py --plan` | ✅ Ya | Tanpa kunci, tanpa API call — sudah dites. |
| Unit test (`python -m unittest discover -s tests`) | ✅ Ya | 85 test lulus tanpa kunci — sudah dites. |
| Bot Testing Area (dry-run, `publish=False`) | ✅ Ya, setelah `uv sync` + 1 kunci gratis | Butuh 1 kunci gratis (Gemini/ OpenRouter/Groq) + `METACULUS_TOKEN` (akun bot, dibuat febri). |
| Bot Testing Area (publish nyata) | ✅ Ya, $0 | Sama seperti di atas, dengan `--publish`. 1 pertanyaan per tipe. |
| MiniBench selektif (ronde awal) | ⚠️ Sebagian | ~60 pertanyaan/ronde; kuota harian Flash-Lite (500) cukup untuk 1 ronde bila disebar, tapi model gratis lebih lemah — skor untuk feedback, bukan untuk menang. |
| Spring 2027 penuh (325 pertanyaan) | ❌ Rapuh | Kuota harian + kualitas model gratis tidak cukup untuk bersaing di ~900 bot; hari ramai bisa kehabisan kuota di tengah jendela 3 jam. |

## 6. Kualitas yang diharapkan vs tier Hemat (~$50–$100/musim)

- **Tier free ($0):** 1 model gratis (Flash-Lite / Gemma / gpt-oss),
  riset ringan (market publik + sumber resolusi, tanpa AskNews/native
  search). Perkiraan: skor di bawah rata-rata bot berbayar; berguna
  sebagai **test run + latihan + bukti pipeline jalan end-to-end**,
  bukan sebagai penantang zona bayar (~134 besar dari ~900 bot).
- **Tier Hemat (~$50–$100):** 1 model murah berbayar (Gemini 3 Flash
  $0,50/$3 per 1 jt token) + riset sedang (AskNews bila ada slot Pro
  gratis, Exa ~3 search/pertanyaan). Estimasi kode: **$0,055/pertanyaan,
  $17,88/musim (325 pertanyaan)** — jauh di bawah cap $100. Template
  resmi saja (1 model) finis 21st Summer 2026 — bot sederhana bisa
  masuk papan tengah.
- **Keputusan akhir tier (Hemat vs $0) masih menunggu febri** — kedua
  jalur bisa jalan lewat `config.yaml` tanpa ubah kode.

## 7. Langkah butuh febri (JANGAN dilakukan bubu)

1. Buat API key gratis di **satu** provider: Google AI Studio (Gemini)
   atau OpenRouter atau Groq — pilih satu, jangan ketiganya sekaligus.
2. (Opsional, sebelum 14 Jan 2027) Daftar AskNews Pro gratis — butuh
   LinkedIn terverifikasi + email ke metaculus@asknews.app.
3. Daftar akun Metaculus + buat bot primary (awal Jan 2027) untuk
   `METACULUS_TOKEN`.
4. Isi kunci sebagai **GitHub secret** (bukan di repo, bukan di chat).
