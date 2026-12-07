# Sajilo Pack

Online shop for a family packaging and plastics shop in Kathmandu. Built by Nexora AI.

- FastAPI, Jinja2 templates, PostgreSQL (psycopg 3, plain SQL), no JavaScript framework
- English and Nepali. The visitor picks the language, and the choice is remembered in a cookie.
- Cash on delivery only, delivery inside Kathmandu valley
- **Runs locally only. It is not deployed yet.** See section 10 before going live.

## What the site does

**Customers**
- Browse products by category and use, search, filter by "in stock", and sort.
- See each product's size, material, unit, minimum order quantity and stock status.
- Use the cart. Prices always come from the database, never from the browser.
- Choose a delivery area. The cart shows the minimum order, the delivery fee and the free-delivery limit.
- **An account is needed to order.** Sign up with name, mobile number and password (business name and email are optional). Anyone can browse and fill the cart without one; checkout asks them to log in and then brings them back.
- Checkout: pick a saved address or type a new one (optionally saved for next time). Payment is cash on delivery.
- My account:
  - overview (orders, on the way, saved items, total spent)
  - my orders with status steps, reorder, and cancel while the order is still "new"
  - up to 10 saved addresses with a default
  - saved items (heart button on every product)
  - profile, change password, delete account (order history is kept without the name link)
- Forgot password: there is no SMS or email service, so the customer calls or WhatsApps the shop and the shop sets a temporary password from the admin. The customer must change it at the next login.
- After ordering: a confirmation page with a "send my order on WhatsApp" button and a printable order slip (not a tax invoice).
- Track an order without logging in: the lookup needs both the order code and the phone number.
- Starter kits for restaurants, shops and homes, with one-click "add whole kit".
- A bulk / wholesale request form. The shop calls back.
- Pages: About, Delivery, Privacy, Terms, Contact, a FAQ on the home page, and a floating WhatsApp button.
- SEO:
  - Open Graph tags
  - JSON-LD (Store, Product)
  - `robots.txt` and `sitemap.xml`
  - a canonical link on every page

**Shop owner (`/admin`, English only)**
- Sidebar with counts (new orders, new inquiries, low stock) and a search box that finds orders, customers and products. Works on phones (menu button).
- Dashboard: sales today / 30 days with change, a 14-day chart, a "getting the shop ready" checklist, latest orders, stock alerts, top products and new inquiries.
- Orders:
  - tabs by status with counts, date filter, search, CSV export
  - detail page: status steps with a one-click "next step" button, call and WhatsApp buttons, the customer's order history, shop-only notes, a printable delivery slip, and previous/next order
  - cancelling puts the stock back
- Customers: list with orders and total spent, a detail page (orders, addresses, saved items), reset a forgotten password, block or unblock.
- Products: tabs (all, visible, hidden, low stock, out of stock), category filter, quick stock update and show/hide from the list, photo upload.
- Bulk inquiries: notes, quotation amount and status.
- Kits: create, edit and delete.
- Analytics: orders, revenue, top products and most-viewed products (7, 30, 90 or 365 days).
- Settings:
  - shop legal details and contact links
  - minimum order and free-delivery limit
  - delivery areas and fees
  - category names
- Team logins: add another admin (a one-time password is shown once) or remove one.
- Change password. This logs out every session.

## 1. One-time database setup (Ubuntu, PostgreSQL 16)

```bash
sudo -u postgres psql
```
```sql
CREATE ROLE sajilo LOGIN PASSWORD 'choose-a-strong-password';  -- NOT a superuser
CREATE DATABASE sajilopack      OWNER sajilo;
CREATE DATABASE sajilopack_test OWNER sajilo;
\q
```
The app refuses to start if `DB_USER` is a superuser.

To change the password later, run `sudo -u postgres psql -c "\password sajilo"`, then update `DB_PASSWORD` in `.env`.

## 2. Install

```bash
cd "Sajilo Pack"
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
chmod 600 .env
```

Edit `.env` yourself:
- `DB_PASSWORD`: the database password.
- `SECRET_KEY`: a long random string. Make one with `python3 -c "import secrets; print(secrets.token_urlsafe(48))"`.
- `ADMIN_USERNAME` and `ADMIN_PASSWORD`: the first admin. You can leave the password empty, and a one-time password is printed instead.
- Shop details (`SHOP_LEGAL_NAME`, `SHOP_PAN`, `SHOP_ADDRESS`, `SHOP_PHONE`, `WHATSAPP_NUMBER`, and so on). These are only the starting values; you can change them later in **Admin > Settings**.

`.env` is in `.gitignore`. **Never commit it, and never paste it anywhere.**

## 3. Run

```bash
.venv/bin/python run.py
```
`run.py` then:
1. checks the database connection
2. creates or updates the tables
3. creates the first admin if there is none (and prints a generated password once, if you left `ADMIN_PASSWORD` empty)
4. serves the site at http://127.0.0.1:8000

Admin: http://127.0.0.1:8000/admin

## 4. Sample data (for trying the site)

```bash
.venv/bin/python -m scripts.sample_data           # add sample products, areas, rules and kits
.venv/bin/python -m scripts.sample_data --remove  # delete sample products and kits
```
Sample products are named "(Sample)" and use obviously fake round prices. They are **not** real prices or stock. The admin dashboard warns you while they exist. Delivery areas and fees are also samples, so edit them in Admin > Settings.

## 5. Tests

```bash
.venv/bin/python -m pytest
```
- The tests use the separate `sajilopack_test` database. They empty it on every run and refuse to touch any other database.
- They cover:
  - every page in both languages
  - security headers
  - CSRF and cross-site checks
  - price tampering
  - the minimum order and delivery-fee rules
  - phone validation
  - XSS escaping
  - login lockout and session expiry
  - image upload checks
  - CSV formula injection
  - order lookup, reorder and returning stock on cancel
  - rate limits and body size limits
  - the language switch
  - SEO files and JSON-LD
  - every admin feature

## 6. Adding real products

1. Log in to `/admin`, then go to **Products > Add product**.
2. Fill in the name (English, and Nepali if you have it), category, size, material, unit, minimum quantity, price (whole rupees), stock and low-stock alert.
3. Add a photo. JPEG, PNG or WebP up to 5 MB. Square photos on a plain background look best.
   - Every photo is checked and re-encoded to WebP.
   - Hidden data such as the camera model or GPS location is removed.
4. Tick **Bulk only** for items sold by quotation; they cannot be added to the cart.
5. When your real products are in, run `python -m scripts.sample_data --remove`.

## 7. Backups

```bash
.venv/bin/python -m scripts.backup
```
This makes a compressed `pg_dump` in `~/sajilopack-backups/` and keeps the 14 newest backups. It reads the password from `.env` and never prints it.

To make a backup every night at 2:00 (`crontab -e`):
```
0 2 * * * cd "/path/to/Sajilo Pack" && .venv/bin/python -m scripts.backup >> ~/sajilopack-backups/backup.log 2>&1
```

Restore a backup into an empty database:
```bash
pg_restore --clean --if-exists -h localhost -U sajilo -d sajilopack ~/sajilopack-backups/<file>.dump
```
Copy backups to a second place as well, such as a USB drive or cloud storage. A backup kept on the same computer is lost with it.

## 8. Privacy: deleting old orders

Orders hold customers' names, phones and addresses. Delete them once you no longer need them (keep what tax rules require):
```bash
.venv/bin/python -m scripts.delete_old_orders --days 730
```
It asks before deleting; add `--yes` for cron. The minimum is 30 days. Phone numbers and addresses are never written to application logs.

## 9. Admin password

- Change it in **Admin > Change password**: at least 12 characters, with letters and numbers.
- If you forget it: `.venv/bin/python -m scripts.create_admin --reset` prints a new one-time password.
- After 5 wrong attempts the login is locked for 15 minutes.

Customer passwords: at least 8 characters. After 5 wrong attempts the account is locked for 15 minutes. Resetting or blocking a customer logs them out everywhere.

## 10. Before going live (checklist)

- [ ] Add real products, prices, stock and photos. Remove the sample data.
- [ ] Set real delivery areas and fees, the minimum order and the free-delivery limit (Admin > Settings).
- [ ] Fill in the shop legal name, PAN, address, phone, email and WhatsApp number (Admin > Settings or `.env`).
- [ ] Fill every `[placeholder]` on the About, Delivery, Privacy, Terms and Contact pages (highlighted in yellow).
- [ ] Ask a native Nepali speaker to review `locales/ne.json` and the Nepali text on those pages.
- [ ] Check the current e-commerce rules in Nepal: registration with the Department of Commerce, and the PAN/VAT bill rules.
- [ ] Hosting:
  - run it behind HTTPS (nginx or Caddy)
  - set `COOKIE_SECURE=true` and `SITE_URL=https://your-domain`
  - use a new `SECRET_KEY`
- [ ] Run uvicorn with one worker, or move the rate limiter to a shared store. The limits are kept in memory per process.
- [ ] Set up nightly backups (section 7), copy them off the machine, and test one restore.
- [ ] Register the site on Google Search Console and submit `/sitemap.xml`.
- [ ] Link the Google Business Profile and Facebook page in Settings.

## Project layout

```
app/            main.py (middleware, errors), config, db, schema.sql, security, auth,
                catalog, cart, orders, kits, images, i18n, site_settings, templating
app/routes/     public.py (pages, SEO), shop.py (cart, checkout, orders, bulk), admin.py
templates/      customer pages, partials/, pages/ (info pages), admin/, errors/
static/         css/main.css, js/main.js, img/, fonts/, uploads/ (photos, not in git)
locales/        en.json, ne.json
scripts/        init_db, sample_data, create_admin, backup, delete_old_orders
tests/          pytest suite (uses sajilopack_test)
```

## Security notes

- Passwords are hashed with scrypt. Login is locked after 5 failures, and every failure shows the same error message.
- Admin sessions:
  - expire after 2 hours
  - logout or a password change ends every session
- Every form has a CSRF token, and posts from other sites are refused (Origin check).
- Prices, totals and fees are always calculated on the server.
- All SQL is parameterized.
- Templates auto-escape, and a strict Content-Security-Policy blocks inline scripts.
- Rate limits and a honeypot protect checkout, the bulk form, order lookup and login.
- Uploaded photos are checked, size-limited and re-encoded.
- CSV exports are protected against formula injection.
- API docs are turned off.
- Session cookies are signed, not encrypted. They hold only the cart, the CSRF token and the admin id, never personal details.
