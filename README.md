# Sajilo Pack

Online shop for a Kathmandu packaging and plastics shop. Built by Nexora AI.
FastAPI + Jinja2 + PostgreSQL. Runs locally only (not deployed yet).

> This README grows each phase. The full version (adding products, going live,
> backups) is written in phase 7.

## 1. One-time database setup (Ubuntu, PostgreSQL 16)

If the `sajilo` user and databases do not exist yet:

```bash
sudo -u postgres psql
```
```sql
CREATE ROLE sajilo LOGIN PASSWORD 'choose-a-strong-password';  -- NOT a superuser
CREATE DATABASE sajilopack      OWNER sajilo;
CREATE DATABASE sajilopack_test OWNER sajilo;
\q
```

To change the password later:
```bash
sudo -u postgres psql -c "\password sajilo"
```
Then update `DB_PASSWORD` in `.env`.

## 2. Install

```bash
cd "Sajilo Pack"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # only if .env does not exist yet
```

Open `.env` and fill in:
- `DB_PASSWORD`: the `sajilo` database password
- `SECRET_KEY`: a long random string (`python3 -c "import secrets; print(secrets.token_urlsafe(48))"`)
- Shop details: `SHOP_LEGAL_NAME`, `SHOP_PAN`, `SHOP_ADDRESS`, `SHOP_PHONE`, `WHATSAPP_NUMBER`

`.env` is in `.gitignore` and must never be committed.

## 3. Run

```bash
source .venv/bin/activate
python run.py
```
This checks the database connection, creates the tables, and starts the site at
http://127.0.0.1:8000

## Sample data (for trying the site)

```bash
python -m scripts.sample_data            # add 12 SAMPLE products (fake round prices)
python -m scripts.sample_data --remove   # delete all sample products
```
Sample products show an orange "Sample" badge. Remove them before going live.

## 4. Test

```bash
source .venv/bin/activate
pytest
```
Tests always use the `sajilopack_test` database, never the real one.
Database tests are skipped (with a message) if the test database cannot be reached.

## Folder map

| Path | What it is |
|---|---|
| `run.py` | Start everything with one command |
| `app/config.py` | Reads `.env` |
| `app/db.py` | Database connection pool and table setup |
| `app/schema.sql` | All tables |
| `app/main.py` | The web app, security headers, error pages |
| `app/routes/` | Page handlers |
| `locales/` | All site text (English; Nepali in phase 6) |
| `templates/` | HTML templates |
| `static/` | CSS, fonts, logo, uploaded photos |
| `tests/` | Automated tests |

## Changing the look

Colours and fonts are CSS variables at the top of `static/css/main.css`.
The logo is `static/img/logo.svg` (a placeholder); its path is set once in
`app/templating.py` (`LOGO_URL`).
