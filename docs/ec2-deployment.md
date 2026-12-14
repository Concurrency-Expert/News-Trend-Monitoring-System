# Deploy ke AWS Learner Lab EC2

Workflow ada di `.github/workflows/cicd.yml` pada branch konfigurasi `deploy-conf`. CI berjalan pada push dan pull request di semua branch. Tes aplikasi dijalankan bila branch sudah memiliki stack aplikasi (`Dockerfile`, `src/dashboard/`, dan `docker-compose.yml`); pada branch konfigurasi yang belum memilikinya, tes aplikasi dilewati. Deploy hanya berjalan dari `main` setelah CI lulus, baik melalui push maupun pemicu manual di tab **Actions** yang memilih branch `main`.

## 1. Siapkan EC2 Ubuntu

Gunakan instance Ubuntu dengan Docker Engine dan plugin Docker Compose. Untuk mode `fallback`, siapkan RAM sekitar 2 GB atau lebih; mode `full` yang mencakup Airflow membutuhkan sekitar 4 GB atau lebih. Instance harus dapat mengakses GitHub, PyPI, Docker Hub, dan registry image Airflow untuk build pertama.

- Buka TCP 22 pada security group hanya dari IP yang diperlukan. GitHub hosted runner memakai IP yang dapat berubah, sehingga pembatasan IP untuk SSH memerlukan runner sendiri atau jaringan yang sesuai.
- Buka TCP 8000 untuk dashboard. Buka TCP 8001 hanya bila API memang perlu diakses dari luar. Port MongoDB pada Compose hanya terikat ke `127.0.0.1`.
- Login sebagai user Ubuntu yang akan dipakai workflow (misalnya `ubuntu`). Pastikan user itu dapat menjalankan `docker compose` tanpa `sudo`, dapat menulis ke home directory, dan `rsync` terpasang.
- Tempatkan public key dari pasangan key khusus deploy di `~/.ssh/authorized_keys` user tersebut. Private key pasang sebagai GitHub Secret, bukan di repo.

Contoh setup setelah Docker Engine dan Compose plugin terpasang:

```bash
sudo apt-get update
sudo apt-get install -y rsync
sudo usermod -aG docker ubuntu
# Logout lalu login kembali agar keanggotaan grup docker aktif.
docker compose version
```

Docker memberikan hak setara root kepada anggota grup `docker`; gunakan user dan key khusus untuk deployment.

## 2. Isi GitHub Variables dan Secrets

Di repository GitHub, buka **Settings â†’ Secrets and variables â†’ Actions**. Tambahkan:

| Jenis | Nama | Isi |
| --- | --- | --- |
| Variable | `EC2_HOST` | Public IPv4 atau DNS instance EC2 |
| Variable | `EC2_USER` | User SSH, biasanya `ubuntu` |
| Variable | `EC2_SSH_PORT` | Opsional; default `22` |
| Variable | `DEPLOY_MODE` | Opsional; `fallback` (default) atau `full` |
| Secret | `EC2_SSH_PRIVATE_KEY` | Seluruh isi private key SSH khusus deploy, termasuk baris BEGIN/END |
| Secret | `EC2_SSH_KNOWN_HOSTS` | Baris host key EC2 yang sudah diverifikasi, format OpenSSH `known_hosts` |
| Secret | `APP_ENV_FILE` | Seluruh isi file `.env` untuk Docker Compose, dalam format `KEY=value` per baris; workflow menambahkan `EC2_HOST` ke `DJANGO_ALLOWED_HOSTS` |

Untuk `EC2_SSH_KNOWN_HOSTS`, ambil host key melalui saluran yang dipercaya. Contoh, lihat fingerprint di instance (`sudo ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) dan cocokkan dengan hasil `ssh-keyscan -t ed25519 <EC2_HOST>` di komputer lokal. Simpan seluruh baris hasil `ssh-keyscan` yang sudah dicocokkan sebagai secret. Jika port SSH bukan 22, gunakan `ssh-keyscan -p <PORT> ...` sehingga baris berawalan `[host]:port`.

Isi `APP_ENV_FILE` berdasarkan `.env.example` di branch aplikasi. Minimal:

```dotenv
DJANGO_SECRET_KEY=<random-strong-secret>
DJANGO_DEBUG=0
DJANGO_ALLOWED_HOSTS=localhost,127.0.0.1
MONGO_DB_NAME=news_monitoring_db
DASHBOARD_PORT=8000
API_PORT=8001
AIRFLOW_POSTGRES_PASSWORD=<random-strong-secret>
AIRFLOW_JWT_SECRET=<random-strong-secret>
```

Gunakan nilai asli tanpa tanda `<` dan `>`. Workflow menambahkan `EC2_HOST` ke `DJANGO_ALLOWED_HOSTS`; jika dashboard diakses melalui alamat lain, tambahkan alamat itu ke daftar host dalam `APP_ENV_FILE`. Pada mode `fallback`, variabel Airflow tidak dipakai. Hindari password contoh dari `.env.example` saat memakai mode `full`. File `.env` dibuat di runner, dikirim ke EC2, dan disimpan dengan izin terbatas di `~/news-trend-monitoring-system/.env`; tidak masuk ke Git.

## 3. Gabungkan branch lalu jalankan deployment

Push branch `deploy-conf` ke GitHub untuk menyimpan konfigurasi. Push ke branch ini menjalankan CI, tetapi tidak memicu deployment. Bila branch belum ada di remote:

```bash
git push -u origin deploy-conf
```

Setelah kode `dev` digabung ke `main`, gabungkan `deploy-conf` ke `main` juga. Hasil akhir `main` harus berisi kode aplikasi dan workflow ini. Merge workflow ke `main` akan memicu CI/CD jika GitHub Variables/Secrets dan EC2 sudah siap. Jika workflow lebih dulu masuk ke `main` sebelum kode aplikasi, CI akan gagal karena berkas Docker dan dashboard belum tersedia.

Workflow menyinkronkan kode ke `~/news-trend-monitoring-system` lewat `rsync --delete`, kemudian menjalankan `docker compose up --build --wait` dan memeriksa `/health` pada API. Semua file lain dalam direktori tersebut bisa terhapus saat sinkronisasi, kecuali `.env`; jangan simpan data manual di sana. Data MongoDB dan PostgreSQL disimpan di Docker named volumes.

Alamat aplikasi: `http://<EC2_PUBLIC_IP>:8000/`. Saat AWS Learner Lab mereset atau mengganti instance/IP, perbarui `EC2_HOST`, `DJANGO_ALLOWED_HOSTS`, dan host key bila instance baru memiliki key berbeda. Jalankan lagi workflow dari tab **Actions**.
