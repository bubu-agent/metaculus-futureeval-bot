# COST_GUARD — Batas Biaya Bot

- **Cap musim (Spring 2027): $850–$1.600.** Belanja bertahap per pertanyaan selama
  musim berjalan, BUKAN upfront sekaligus.
- **JANGAN isi saldo API** (OpenRouter / provider LLM / Exa / AskNews) tanpa perintah
  eksplisit pemilik (febri) per pengisian.
- **Semua test harus dry-run tanpa paid LLM call** — pakai `publish_reports_to_metaculus=False`
  dan mode test / bot-testing-area; jangan jalankan workflow yang memanggil API berbayar
  tanpa anggaran yang sudah disetujui.
- Biaya per pertanyaan ditargetkan ~$2,60–$5,00 (jangkar terukur nostreambot/laertes);
  pantau pemakaian nyata lewat MonetaryCostManager forecasting-tools dan hentikan bila
  mendekati cap.
- Tidak ada deposit / stake / modal lain selain anggaran compute di atas.
- Repo ini PUBLIK dan hosting GitHub Actions $0 — jangan pindahkan ke privat
  (menit Actions privat berbayar di luar kuota gratis).
