# Operations & Recovery Runbook

## 1. Automated Scheduled Jobs

Configure via `cron` (least-privilege service user, BKP-8) or Celery Beat:

```cron
# Refresh live FX rates every hour (FX-2)
5 * * * *  cd /app && ./venv/bin/python manage.py refresh_rates

# Daily encrypted + verified DB and media backup at 03:00 (BKP-1..5)
0 3 * * *  cd /app && ./venv/bin/python manage.py run_backup

# Daily payment reminders (throttled to max 1 per debt per 3 days, NOT-4)
0 9 * * *  cd /app && ./venv/bin/python manage.py send_reminders

# Daily recurring expenses check at 07:00
0 7 * * *  cd /app && ./venv/bin/python manage.py run_recurring_expenses

# Monthly reports on the 1st of each month at 06:00 (REP-1)
0 6 1 * *  cd /app && ./venv/bin/python manage.py generate_monthly_reports

# Nightly badge reconciliation safety net (GAM-2)
30 3 * * * cd /app && ./venv/bin/python manage.py award_badges
```

For PostgreSQL in production (BKP-1, BKP-7: RPO <= 1h, RTO <= 4h), enable WAL archiving (`archive_mode = on`) to an off-region encrypted bucket in addition to `run_backup`. Sync `BACKUP_DIR` off-site (e.g., S3/GCS with TLS + SSE-KMS) after each run.

## 2. Backup Verification & Monthly Restore Drill (BKP-6)

`run_backup` automatically decrypts and verifies SHA-256 + SQLite/pg_dump/tar integrity on every run and emails `ALERT_EMAIL` on any error.

Monthly staging restore drill:

1. Copy the latest `db-*.enc` and `media-*.enc` from off-site storage to staging.
2. Decrypt database backup:
   ```bash
   ./venv/bin/python manage.py restore_backup /path/to/db-YYYYMMDD-HHMMSS.pgdump.enc /tmp/restore.dump
   ```
3. Restore into staging PostgreSQL:
   ```bash
   pg_restore --clean --if-exists -d expense_splitter_staging /tmp/restore.dump
   ```
   (For SQLite dev backups: decrypt directly to a `.sqlite3` file and verify with `sqlite3 <file> "PRAGMA integrity_check;"`.)
4. Decrypt and extract media archive:
   ```bash
   ./venv/bin/python manage.py restore_backup /path/to/media-YYYYMMDD-HHMMSS.media.enc /tmp/media.tar.gz
   tar -xzf /tmp/media.tar.gz -C /staging/storage/
   ```
5. Run `./venv/bin/python manage.py check` and log in to staging to verify recent groups, expenses, and balances.
6. Record drill date, elapsed RTO, and result in the ops log; delete `/tmp/restore.dump` and `/tmp/media.tar.gz`.

## 3. Identity Correction Process (PROF-1)

Full legal name and FIN are read-only in forms, models, and Django Admin. After verifying a user's support ticket and ID evidence:

```bash
./venv/bin/python manage.py correct_identity user@gmail.com \
  --full-name "Corrected Name" \
  --fin "ABC1234" \
  --actor staff@gmail.com \
  --reason "Support ticket #1234 — verified national ID"
```

Every correction is written to `AuditLog` (`action="identity.correction"`) without logging the plaintext FIN.

## 4. Web Push (VAPID) Setup (NOT-1)

```bash
./venv/bin/python manage.py generate_vapid_keys
```

Copy `VAPID_PUBLIC_KEY` and `VAPID_PRIVATE_KEY` into `.env` / secrets manager and restart the app.
