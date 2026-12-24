# Pemicu eksternal — cron-job.org (gratis)

## Kenapa perlu pemicu eksternal

GitHub Actions `schedule` (cron) tidak bisa diandalkan untuk bot ini:
pengukuran nostreambot menunjukkan cron GitHub hanya menjalankan **~22%**
jadwal dalam satu jendela ukur. Pertanyaan FutureEval terbuka hanya **3 jam**,
jadi bot yang telat bangun = pertanyaan terlewat = skor hilang.

Solusi: **cron-job.org (gratis)** memanggil GitHub API `workflow_dispatch`
2x/jam, di luar cron GitHub. Repo ini sudah siap: workflow
`run_bot_on_tournament.yaml` punya trigger `workflow_dispatch`.

## Yang sudah siap di repo (tidak perlu diubah)

- Workflow: `.github/workflows/run_bot_on_tournament.yaml`
  - `on.workflow_dispatch` (dengan input `publish` + `mode`)
  - `on.schedule`: cron `7,27,47 * * * *` (tiap 20 menit, tetap aktif
    sebagai cadangan)
  - `concurrency.group: ${{ github.workflow }}`, `cancel-in-progress: false`
    — dispatch yang datang saat run sedang jalan akan **antre**, tidak
    menimpa run yang sedang forecast.

## Langkah yang DIBLOKIR (untuk parent — JANGAN dilakukan builder)

1. **Buat akun cron-job.org** (gratis, di https://cron-job.org) — butuh
   email yang bisa diakses manusia. **Belum dibuat.**
2. **Buat Personal Access Token (PAT) GitHub** untuk akun yang punya akses
   tulis ke repo `bubu-agent/metaculus-futureeval-bot` — **belum dibuat,
   dan JANGAN tulis nilai token apa pun di file ini, di repo, atau di chat.**
   - Jenis: classic PAT, atau fine-grained PAT.
   - Scope classic yang dibutuhkan: **`repo` + `workflow`**
     (`repo` untuk akses repo, `workflow` untuk memicu workflow).
   - Fine-grained (bila dipakai): permission **Actions: Read and write**
     pada repo ini (plus Contents: Read).
   - Simpan PAT **hanya** di kolom password/header cron-job.org, bukan di
     mana pun.

## Langkah persis di cron-job.org (setelah akun + PAT ada)

1. Login cron-job.org → **Create cronjob**.
2. **Title:** mis. `metaculus-bot dispatch 2x/jam`.
3. **URL (endpoint dispatch GitHub API):**

   ```
   https://api.github.com/repos/bubu-agent/metaculus-futureeval-bot/actions/workflows/run_bot_on_tournament.yaml/dispatches
   ```

4. **Method:** `POST`.
5. **Request body (JSON)** — dispatch dry-run terjadwal, TANPA publish:

   ```json
   {"ref": "main", "inputs": {"publish": false, "mode": "tournament"}}
   ```

   ⚠️ **Jangan pernah isi `"publish": true` di cron-job ini.** Publish
   hanya lewat dispatch manual dari tab Actions GitHub, oleh manusia,
   setelah ada keputusan + secret. Cron terjadwal harus selalu dry-run.
6. **Headers (custom headers)** — ganti `<PAT>` dengan token dari langkah
   blokir di atas (jangan tulis token di mana pun selain kolom ini):

   ```
   Accept: application/vnd.github+json
   Authorization: Bearer <PAT>
   X-GitHub-Api-Version: 2022-11-28
   ```

   Di cron-job.org: bagian "Request headers" → tambahkan ketiga header di
   atas. (Authorization berisi PAT — cron-job.org menyimpannya terenkripsi
   dan tidak menampilkannya lagi setelah disimpan.)
7. **Schedule — 2x/jam:**
   - Pilihan A (disarankan): **every 30 minutes** — mis. menit `:05` dan
     `:35` tiap jam. Di cron-job.org: "Every 30 minutes" lalu atur offset
     menit bila tersedia; bila tidak ada offset, "every 30 minutes" saja.
   - Pilihan B: dua cronjob terpisah — satu tiap jam di menit `:05`, satu
     tiap jam di menit `:35`.
   - Zona waktu: UTC (default cron-job.org). Menit berapa pun boleh — yang
     penting **2x/jam, tersebar**, supaya jendela 3 jam pertanyaan selalu
     tertangkap walau satu trigger gagal.
   - **Jangan** jadwalkan lebih rapat dari 2x/jam tanpa alasan: tiap
     dispatch = satu run Actions; repo publik gratis, tapi run yang
     menumpuk hanya antre (concurrency group) dan membuang waktu.
8. **Failure handling (opsional, disarankan):** aktifkan notifikasi email
   cron-job.org bila job gagal 2x berturut-turut, supaya parent tahu
   trigger mati sebelum musim jalan.
9. **Save.**

## Cara verifikasi trigger jalan

1. **Di cron-job.org:** buka cronjob → **History / Execution log**.
   - Sukses = **HTTP 204 No Content** (itu respons normal GitHub untuk
     dispatch yang diterima). Bila 401 = PAT salah/kedaluwarsa;
     404 = nama repo/file workflow salah; 422 = body `ref`/`inputs`
     tidak valid (mis. `publish` bukan boolean).
2. **Di GitHub:** repo → tab **Actions** → workflow
   **"Forecast on new AI tournament questions (ensemble bot)"**.
   - Dalam ~1 menit setelah dispatch sukses, muncul run baru dengan
     pemicu "workflow_dispatch" (bukan "schedule").
   - Buka run → langkah **"Cost plan check"** harus hijau (gratis, tanpa
     secret). Bila secret belum ada, langkah bot di-skip — itu normal
     sebelum kunci diisi; run tetap hijau.
3. **Uji coba sekali sebelum musim (25 Jan 2027):** setelah akun + PAT
   dibuat, tekan **"Run now" / "Test run"** di cron-job.org satu kali,
   lalu cek poin 1–2 di atas. Bila run muncul, pemicu eksternal SIAP.

## Bila cron-job.org tidak bisa dipakai

Alternatif pemicu eksternal gratis lain (prinsip sama: POST ke endpoint
dispatch di atas, 2x/jam, header Authorization Bearer PAT):
- **UptimeRobot** (monitor keyword/HTTP POST via webhook — paket gratis
  terbatas; cek kapabilitas POST saat setup).
- **GitHub Actions di repo lain** (cron di repo kedua memicu dispatch —
  tetap kena masalah cron GitHub ~22%, bukan perbaikan).
- **VM sendiri / cron lokal** (`curl` ke endpoint dispatch tiap 30 menit)
  — paling andal, tapi butuh mesin yang selalu hidup.

## Checklist kesiapan (per 24 Des 2026)

- [x] Workflow bisa di-trigger via `workflow_dispatch` (sudah di repo).
- [x] Jadwal cron GitHub tiap 20 menit sebagai cadangan (tetap aktif).
- [x] Endpoint + body + header terdokumentasi di file ini.
- [ ] Akun cron-job.org dibuat — **BLOKIR, langkah parent.**
- [ ] PAT GitHub (scope `repo` + `workflow`) dibuat + dipasang di
      cron-job.org — **BLOKIR, langkah parent.**
- [ ] Uji dispatch sekali + verifikasi run muncul di tab Actions.
- [ ] Secret `METACULUS_TOKEN` + kunci LLM gratis diisi (lihat
      `FREE_TIER.md`) — tanpa ini run hanya jalan sampai langkah plan.
