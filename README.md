# Expense Splitter

Server-rendered Django web application for splitting shared expenses equally, handling multi-currency conversion with frozen exchange rates, confirming settlements, generating monthly reports (HTML/CSV/PDF), and encouraging timely repayments via a leaderboard and badges.

## Quick Start (Local)

```bash
source venv/bin/activate
cp .env.example .env
python manage.py migrate
python manage.py runserver
```

Open `http://127.0.0.1:8000/`. In development (`DEBUG=True`), verification and password-reset emails are printed to the terminal console.

To fetch live exchange rates (CBAR primary, ExchangeRate-API fallback):
```bash
python manage.py refresh_rates
```

To run the full test suite:
```bash
python manage.py test apps
```

## Architecture & Apps

| App | Responsibility |
| --- | --- |
| `apps.core` | Dashboard (KPIs, quick add, recent activity), Privacy/Terms, PWA `/manifest.json`, strict CSP middleware, rate limiting, FIN crypto/HMAC, `AuditLog`, encrypted backups (`run_backup`, `restore_backup`), `test_email`, audited `correct_identity` |
| `apps.accounts` | Custom `User` model (Gmail + password, Argon2, immutable legal name & encrypted/hashed 7-char FIN, 6-digit code + link verification, optional TOTP 2FA with recovery codes, avatar resize/EXIF-strip, theme preference, export & anonymization) |
| `apps.groups` | Groups, memberships, admin controls, invite links + scannable SVG QR codes, activity feed, archiving, custom categories |
| `apps.expenses` | Expenses (equal, exact-amount, and percentage integer-cent splits), 11 default categories, recurring schedules (`run_recurring_expenses`), expense comments, frozen FX, audit trail, settlements with recipient confirmation, simplified repayment plan |
| `apps.fx` | Pluggable exchange-rate service (`CbarProvider`, `ErApiProvider`), DB/cache storage, live rate API widget, manual-rate fallback |
| `apps.notifications` | In-app notification center, preferences & quiet hours, Web Push (VAPID + `/sw.js`), throttled debt reminders |
| `apps.gamification` | Confirmed-settlement leaderboard (group & global with opt-out, month/year/all time) and 7 achievement badges with celebrations |
| `apps.reports` | Per-group and per-user monthly reports, MoM comparisons, CSV & PDF exports, automatic monthly generator |
| `apps.helpdesk` | FAQ, how-to guides, glossary, and support contact form |

## Production Operations

See [docs/RUNBOOK.md](docs/RUNBOOK.md) for scheduled jobs (`cron`/Celery Beat), AES-256 backup/restore drills, VAPID key generation, and audited identity corrections. Container deployment config is in `Dockerfile` and `docker-compose.yml`.
