# Blocker: push workflow ditolak — token OAuth tanpa scope `workflow`

**Status: BLOKIR — 24 Des 2026, ~12:47 WIB. Tidak ada yang berubah di repo
remote; semua commit workflow masih lokal.**

## Pesan error persis (dari `git push origin main`, 24 Des 2026)

```
To https://github.com/bubu-agent/metaculus-futureeval-bot.git
 ! [remote rejected] main -> main (refusing to allow an OAuth App to create or update workflow `.github/workflows/test_ensemble.yaml` without `workflow` scope)
error: failed to push some refs to 'https://github.com/bubu-agent/metaculus-futureeval-bot.git'
```

## Penyebab

Token OAuth yang dipakai credential helper git di VM ini **tidak punya scope
`workflow`**. GitHub menolak pembuatan/pembaruan file apa pun di bawah
`.github/workflows/` oleh OAuth App tanpa scope itu — ini aturan GitHub,
bukan masalah isi file atau koneksi. Push file non-workflow dengan token
yang sama kemungkinan tetap jalan; yang diblokir khusus file workflow.

## Scope yang dibutuhkan

- **`workflow`** (pada token yang dipakai untuk push — OAuth App / PAT /
  GitHub App yang mendorong ke repo ini), selain akses tulis repo yang
  sudah ada.
- Bila memakai **classic PAT**: centang scope `workflow` saat membuat token.
- Bila memakai **fine-grained PAT**: permission **Actions: Read and write**
  (atau Administration) pada repo `bubu-agent/metaculus-futureeval-bot`.
- Bila memakai **GitHub App**: permission **Actions: write**.

## Yang tertahan di lokal (belum sampai ke GitHub)

Per 24 Des 2026, branch `main` lokal mendahului `origin/main` (HEAD remote:
`3d57efd`). Commit yang menunggu push:

1. **`b302acb`** — `CI: unit test ensemble bot` — file baru
   `.github/workflows/test_ensemble.yaml` (CI unit test, tanpa secret).
2. **(belum di-commit saat file ini ditulis — commit lokal berikutnya)**
   - `.github/workflows/run_bot_on_tournament.yaml` — dialihkan dari
     `main.py` (template) ke `ensemble_bot.py`, tier dari `config.yaml`
     (default `free`), dry-run terjadwal, publish hanya via dispatch manual.
   - `ensemble_bot.py` — guard token: tanpa `METACULUS_TOKEN`, berhenti
     dengan pesan jelas (exit 2), bukan traceback.
   - `uv.lock` — diregenerasi (`uv lock`): tambah `pyyaml`, supaya
     `uv sync --locked` di workflow tidak gagal.
   - `docs/external-trigger.md` — langkah cron-job.org.
   - File ini (`docs/workflow-push-blocker.md`).

**Dampak selama blokir ini belum selesai:**
- Workflow terjadwal ensemble bot **belum aktif di GitHub** (file workflow
  baru hanya ada lokal). Cron GitHub + pemicu eksternal belum bisa jalan
  sampai file workflow sampai ke remote.
- CI unit test (`test_ensemble.yaml`) juga belum jalan di GitHub — tapi
  unit test sudah terbukti lulus lokal (85/85, lihat laporan smoke test).
- Tidak ada yang rusak: repo remote tetap di HEAD `3d57efd` (template
  `main.py` masih yang terjadwal di sana — JANGAN andalkan; itu workflow
  lama yang akan diganti setelah push berhasil).

## Siapa yang bisa memperbaikinya (langkah parent)

1. **Parent / pemilik akun GitHub `bubu-agent`** — perbarui kredensial push
   di VM ini dengan token yang punya scope `workflow` (PAT baru dengan
   scope `workflow`, atau perbarui otorisasi OAuth App), lalu jalankan:
   `cd ~/workspace/metaculus-bot/repo && git push origin main`.
   - **JANGAN** tulis nilai token apa pun di repo, file, atau chat.
   - **JANGAN** pakai kredensial akun lain / token pinjaman.
2. Alternatif tanpa ganti token VM: push dari mesin lain yang sudah punya
   token berscope `workflow` (mis. laptop/HP pemilik via GitHub web —
   upload file workflow lewat web UI juga butuh izin workflow pada akun
   itu, tapi tidak kena batas OAuth App ini).
3. Setelah push berhasil, verifikasi di GitHub: tab **Actions** repo
   menampilkan workflow "Forecast on new AI tournament questions
   (ensemble bot)" + "Test ensemble bot"; jalankan sekali
   `Test ensemble bot` via **Run workflow** untuk bukti CI hijau.

## Yang JANGAN dilakukan (dilarang)

- Jangan buat token baru dari builder ini, jangan pakai kredensial lain,
  jangan memutar lewat force-push / bypass / API lain untuk menyelundupkan
  file workflow — semua itu butuh otorisasi pemilik dan tetap butuh scope
  yang sama.
- Jangan hapus proteksi / ubah setting repo untuk menghindari scope.
