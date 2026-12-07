-- Sajilo Pack database schema (PostgreSQL 16)
-- Run by scripts/init_db.py inside ONE transaction: if anything fails,
-- nothing is created. "IF NOT EXISTS" makes it safe to run again.
-- Money is whole rupees (INTEGER). Times are TIMESTAMPTZ (stored in UTC).

-- ---------- Catalog ----------

CREATE TABLE IF NOT EXISTS categories (
    id          INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug        TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]{1,60}$'),
    name_en     TEXT NOT NULL CHECK (length(name_en) BETWEEN 1 AND 80),
    name_ne     TEXT NOT NULL DEFAULT '' CHECK (length(name_ne) <= 80),
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS products (
    id                   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug                 TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]{1,80}$'),
    category_id          INTEGER NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
    name_en              TEXT NOT NULL CHECK (length(name_en) BETWEEN 1 AND 120),
    name_ne              TEXT NOT NULL DEFAULT '' CHECK (length(name_ne) <= 120),
    description_en       TEXT NOT NULL DEFAULT '' CHECK (length(description_en) <= 2000),
    description_ne       TEXT NOT NULL DEFAULT '' CHECK (length(description_ne) <= 2000),
    -- "Use" filters; a product can fit more than one (e.g. kitchen and hotel)
    uses                 TEXT[] NOT NULL DEFAULT '{}'
                         CHECK (uses <@ ARRAY['kitchen','packaging','hotel','storage','cleaning']::TEXT[]),
    size                 TEXT NOT NULL DEFAULT '' CHECK (length(size) <= 80),
    material             TEXT NOT NULL DEFAULT '' CHECK (length(material) <= 80),
    unit                 TEXT NOT NULL DEFAULT 'piece' CHECK (length(unit) BETWEEN 1 AND 40),
    min_qty              INTEGER NOT NULL DEFAULT 1 CHECK (min_qty BETWEEN 1 AND 10000),
    price                INTEGER NOT NULL CHECK (price >= 0),          -- whole rupees
    price_updated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    stock_qty            INTEGER NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),
    low_stock_threshold  INTEGER NOT NULL DEFAULT 5 CHECK (low_stock_threshold >= 0),
    image_path           TEXT,                                          -- random filename only
    is_visible           BOOLEAN NOT NULL DEFAULT TRUE,
    bulk_only            BOOLEAN NOT NULL DEFAULT FALSE,
    is_sample            BOOLEAN NOT NULL DEFAULT FALSE,                -- TRUE = fake demo data
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_products_category ON products (category_id);
CREATE INDEX IF NOT EXISTS idx_products_visible  ON products (is_visible);
CREATE INDEX IF NOT EXISTS idx_products_uses     ON products USING GIN (uses);

-- Privacy friendly: one counter per product per day. No IP, no cookie id.
CREATE TABLE IF NOT EXISTS product_views (
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    view_date   DATE NOT NULL,
    view_count  INTEGER NOT NULL DEFAULT 0 CHECK (view_count >= 0),
    PRIMARY KEY (product_id, view_date)
);

-- ---------- Starter kits ----------

CREATE TABLE IF NOT EXISTS kits (
    id              INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    slug            TEXT NOT NULL UNIQUE CHECK (slug ~ '^[a-z0-9-]{1,80}$'),
    name_en         TEXT NOT NULL CHECK (length(name_en) BETWEEN 1 AND 120),
    name_ne         TEXT NOT NULL DEFAULT '' CHECK (length(name_ne) <= 120),
    description_en  TEXT NOT NULL DEFAULT '' CHECK (length(description_en) <= 2000),
    description_ne  TEXT NOT NULL DEFAULT '' CHECK (length(description_ne) <= 2000),
    is_visible      BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order      INTEGER NOT NULL DEFAULT 0,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS kit_items (
    kit_id      INTEGER NOT NULL REFERENCES kits(id) ON DELETE CASCADE,
    product_id  INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    quantity    INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    PRIMARY KEY (kit_id, product_id)
);
CREATE INDEX IF NOT EXISTS idx_kit_items_product ON kit_items (product_id);

-- ---------- Delivery and settings ----------

CREATE TABLE IF NOT EXISTS delivery_areas (
    id          INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name_en     TEXT NOT NULL UNIQUE CHECK (length(name_en) BETWEEN 1 AND 80),
    name_ne     TEXT NOT NULL DEFAULT '' CHECK (length(name_ne) <= 80),
    fee         INTEGER NOT NULL CHECK (fee >= 0),                      -- whole rupees
    is_active   BOOLEAN NOT NULL DEFAULT TRUE,
    sort_order  INTEGER NOT NULL DEFAULT 0
);

-- Simple key/value settings editable from the admin panel
-- (minimum order, free-delivery limit, and so on).
CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY CHECK (key ~ '^[a-z0-9_]{1,60}$'),
    value       TEXT NOT NULL CHECK (length(value) <= 2000),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- Orders ----------

CREATE TABLE IF NOT EXISTS orders (
    id                  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code                TEXT NOT NULL UNIQUE CHECK (code ~ '^[A-Z0-9-]{6,20}$'),
    customer_name       TEXT NOT NULL CHECK (length(customer_name) BETWEEN 1 AND 80),
    phone               TEXT NOT NULL CHECK (phone ~ '^9[678][0-9]{8}$'),
    address             TEXT NOT NULL CHECK (length(address) BETWEEN 1 AND 300),
    landmark            TEXT NOT NULL DEFAULT '' CHECK (length(landmark) <= 150),
    delivery_area_id    INTEGER REFERENCES delivery_areas(id) ON DELETE SET NULL,
    delivery_area_name  TEXT NOT NULL,                                  -- copy at order time
    note                TEXT NOT NULL DEFAULT '' CHECK (length(note) <= 500),
    subtotal            INTEGER NOT NULL CHECK (subtotal >= 0),
    delivery_fee        INTEGER NOT NULL CHECK (delivery_fee >= 0),
    total               INTEGER NOT NULL CHECK (total >= 0),
    payment_method      TEXT NOT NULL DEFAULT 'cod' CHECK (payment_method IN ('cod')),
    status              TEXT NOT NULL DEFAULT 'new'
                        CHECK (status IN ('new','confirmed','out_for_delivery','delivered','cancelled')),
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (total = subtotal + delivery_fee)
);
CREATE INDEX IF NOT EXISTS idx_orders_created ON orders (created_at);
CREATE INDEX IF NOT EXISTS idx_orders_status  ON orders (status);
CREATE INDEX IF NOT EXISTS idx_orders_area    ON orders (delivery_area_id);

-- Name, unit and price are copied at order time, so later price
-- changes never alter an old order.
CREATE TABLE IF NOT EXISTS order_items (
    id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id      INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id    INTEGER REFERENCES products(id) ON DELETE SET NULL,
    product_name  TEXT NOT NULL,
    unit          TEXT NOT NULL,
    unit_price    INTEGER NOT NULL CHECK (unit_price >= 0),
    quantity      INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    line_total    INTEGER NOT NULL CHECK (line_total >= 0),
    CHECK (line_total = unit_price * quantity)
);
CREATE INDEX IF NOT EXISTS idx_order_items_order   ON order_items (order_id);
CREATE INDEX IF NOT EXISTS idx_order_items_product ON order_items (product_id);

-- ---------- Hotel and bulk inquiries ----------

CREATE TABLE IF NOT EXISTS inquiries (
    id                INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name              TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    business_name     TEXT NOT NULL DEFAULT '' CHECK (length(business_name) <= 120),
    phone             TEXT NOT NULL CHECK (phone ~ '^9[678][0-9]{8}$'),
    needs             TEXT NOT NULL CHECK (length(needs) BETWEEN 1 AND 1000),
    rough_quantity    TEXT NOT NULL DEFAULT '' CHECK (length(rough_quantity) <= 200),
    preferred_time    TEXT NOT NULL DEFAULT 'any'
                      CHECK (preferred_time IN ('morning','afternoon','evening','any')),
    status            TEXT NOT NULL DEFAULT 'new'
                      CHECK (status IN ('new','called','quoted','closed')),
    admin_notes       TEXT NOT NULL DEFAULT '' CHECK (length(admin_notes) <= 2000),
    quotation_amount  INTEGER CHECK (quotation_amount >= 0),
    called_at         TIMESTAMPTZ,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_inquiries_status ON inquiries (status);

-- ---------- Admin accounts ----------

CREATE TABLE IF NOT EXISTS admins (
    id                   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    username             TEXT NOT NULL UNIQUE CHECK (username ~ '^[a-z0-9_.-]{3,40}$'),
    password_hash        TEXT NOT NULL,
    failed_logins        INTEGER NOT NULL DEFAULT 0 CHECK (failed_logins >= 0),
    locked_until         TIMESTAMPTZ,
    password_changed_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    last_login_at        TIMESTAMPTZ,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ---------- Later additions (safe to re-run) ----------

-- Raising session_version logs the admin out everywhere (logout, password change).
ALTER TABLE admins ADD COLUMN IF NOT EXISTS session_version INTEGER NOT NULL DEFAULT 1;

-- Order status lookup uses code + phone together.
CREATE INDEX IF NOT EXISTS idx_orders_code_phone ON orders (code, phone);
CREATE INDEX IF NOT EXISTS idx_orders_phone ON orders (phone);

-- Inquiries: when the status last changed.
ALTER TABLE inquiries ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ NOT NULL DEFAULT now();

-- ---------- Customer accounts ----------

-- Customers log in with their mobile number and a password.
CREATE TABLE IF NOT EXISTS customers (
    id               INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name             TEXT NOT NULL CHECK (length(name) BETWEEN 2 AND 80),
    phone            TEXT NOT NULL UNIQUE CHECK (phone ~ '^9[678][0-9]{8}$'),
    email            TEXT NOT NULL DEFAULT '' CHECK (length(email) <= 120),
    business_name    TEXT NOT NULL DEFAULT '' CHECK (length(business_name) <= 120),
    password_hash    TEXT NOT NULL,
    is_active        BOOLEAN NOT NULL DEFAULT TRUE,          -- the shop can block an account
    must_change_password BOOLEAN NOT NULL DEFAULT FALSE,     -- after the shop resets it
    failed_logins    INTEGER NOT NULL DEFAULT 0 CHECK (failed_logins >= 0),
    locked_until     TIMESTAMPTZ,
    session_version  INTEGER NOT NULL DEFAULT 1,
    last_login_at    TIMESTAMPTZ,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Saved delivery addresses (a customer can keep several: home, shop, hotel).
CREATE TABLE IF NOT EXISTS customer_addresses (
    id           INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    label        TEXT NOT NULL DEFAULT '' CHECK (length(label) <= 40),
    recipient    TEXT NOT NULL CHECK (length(recipient) BETWEEN 2 AND 80),
    phone        TEXT NOT NULL CHECK (phone ~ '^9[678][0-9]{8}$'),
    area_id      INTEGER REFERENCES delivery_areas(id) ON DELETE SET NULL,
    address      TEXT NOT NULL CHECK (length(address) BETWEEN 5 AND 300),
    landmark     TEXT NOT NULL DEFAULT '' CHECK (length(landmark) <= 150),
    is_default   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_addresses_customer ON customer_addresses (customer_id);

-- "Saved for later" list.
CREATE TABLE IF NOT EXISTS saved_items (
    customer_id  INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    product_id   INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (customer_id, product_id)
);

-- Orders belong to the customer who placed them. Deleting an account keeps
-- the order (the shop needs it for its books) but unlinks it.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS customer_id INTEGER REFERENCES customers(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders (customer_id);
-- Notes the shop keeps about an order (not shown to the customer).
ALTER TABLE orders ADD COLUMN IF NOT EXISTS admin_note TEXT NOT NULL DEFAULT '' CHECK (length(admin_note) <= 1000);
-- When the customer cancelled it themselves.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS cancelled_by_customer BOOLEAN NOT NULL DEFAULT FALSE;

-- Account activity: what happened to an account, and who did it. Shown to the
-- customer ("was that me?") and to the shop. No IP addresses, no phone numbers,
-- no passwords: only the kind of event. Rows older than a year are removed.
CREATE TABLE IF NOT EXISTS account_events (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id  INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
    event        TEXT NOT NULL CHECK (event IN ('signup', 'login', 'login_failed', 'locked',
                     'password_changed', 'password_reset', 'blocked', 'unblocked',
                     'logout_everywhere', 'data_download', 'profile_updated')),
    by_shop      TEXT NOT NULL DEFAULT '' CHECK (length(by_shop) <= 40),  -- admin username, '' = the customer
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_account_events_customer ON account_events (customer_id, created_at DESC);

-- A one-time key from the checkout page: a double click or a refresh after
-- "Place order" can never create the same order twice.
ALTER TABLE orders ADD COLUMN IF NOT EXISTS order_key TEXT CHECK (length(order_key) <= 64);
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_customer_key ON orders (customer_id, order_key)
    WHERE order_key IS NOT NULL;
