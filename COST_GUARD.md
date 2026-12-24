# COST_GUARD — Batas Biaya Bot

## Status keputusan (24 Des 2026)

- **Tier KUAT ($850–$1.600/musim) BATAL** — keputusan febri 24 Des 12:29 WIB
  ("gua gapunya duit sebanyak itu"). Opsi `kuat` di `config.yaml`
  dipertahankan hanya sebagai konfigurasi NONAKTIF (`enabled: false`),
  bukan default dan tidak bisa dijalankan.
- **Cap musim: TBD.** Keputusan akhir tier **MASIH MENUNGGU jawaban febri**:
  Hemat (~$50–$100/musim) vs $0 (free tier). **JANGAN asumsikan Hemat.**
  Sampai ada keputusan, default config adalah tier `free` ($0).
- Estimasi dari kode (`python ensemble_bot.py --plan`, tanpa API call):
  free $0/pertanyaan; Hemat ~$0,055/pertanyaan (~$17,88/musim untuk
  325 pertanyaan, di bawah cap $100); Tengah ~$0,59/pertanyaan
  (~$190,55/musim, di bawah cap $350); Kuat ~$2,67/pertanyaan
  (~$866,61/musim, di bawah cap $1.600 — jangkar terukur $2,60–$5,00).
  Estimasi ini dari profil token, BUKAN pemakaian nyata — hitung ulang
  dari pemakaian nyata saat bot jalan.

## Aturan yang tetap berlaku

- **JANGAN isi saldo API** (OpenRouter / provider LLM / Exa / AskNews) tanpa perintah
  eksplisit pemilik (febri) per pengisian.
- **Semua test harus dry-run tanpa paid LLM call** — pakai
  `publish_reports_to_metaculus=False` (default di `ensemble_bot.py`)
  dan mode test / bot-testing-area; jangan jalankan workflow yang memanggil
  API berbayar tanpa anggaran yang sudah disetujui.
- Biaya per pertanyaan dipantau lewat ledger di `ensemble/cost.py`
  (gaya MonetaryCostManager forecasting-tools); **hard stop** bila belanja
  mendekati cap tier — bot berhenti sebelum mengeluarkan biaya lagi.
- Langkah `plan` GRATIS (`python ensemble_bot.py --plan [--tier X]`)
  menghitung estimasi biaya sebelum jalan, tanpa API call.
- Tier gratis dibatasi **kuota request/hari model gratis** (bukan uang) —
  lihat `FREE_TIER.md`. Tier gratis tidak boleh membelanjakan uang sama sekali.
- Tidak ada deposit / stake / modal lain selain anggaran compute di atas.
- Repo ini PUBLIK dan hosting GitHub Actions $0 — jangan pindahkan ke privat
  (menit Actions privat berbayar di luar kuota gratis).
