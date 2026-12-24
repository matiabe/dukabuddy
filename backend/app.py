"""NyamsComm backend (electronics dealer edition) - Flask + PostgreSQL."""
import os
import re

from flask import Flask, Response, jsonify, request
from werkzeug.middleware.proxy_fix import ProxyFix

import auth
import automation
import debts
import handover
import reviews
import product_import
import reports
import sms
import units
from units import UNITS, QuantityError, parse_qty
from db import LOCAL_NOW_FUNCTION, IntegrityError, close_db, connect, get_db

ANTHROPIC_MODEL = os.getenv("ANTHROPIC_MODEL", "claude-opus-5-5")

app = Flask(__name__)
# Behind the nginx container (and Caddy on a cloud server): trust that many X-Forwarded-For hops so login
# throttling sees the real device IP. docker-compose.cloud.yml sets TRUSTED_PROXIES=2.
TRUSTED_PROXIES = int(os.getenv("TRUSTED_PROXIES", "1"))
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=TRUSTED_PROXIES, x_proto=TRUSTED_PROXIES)
# DEMO_DATA=0 (set in docker-compose.yml) starts a real shop with no sample products/customers/sales
DEMO_DATA = os.getenv("DEMO_DATA", "1") != "0"

SAMPLE_PRODUCTS = [
    # name, category, buying_price, selling_price, quantity, reorder_level
    ("Samsung Galaxy A15 128GB", "Phones", 17500, 21000, 12, 4),
    ("Tecno Spark 20 128GB", "Phones", 13000, 15500, 3, 4),
    ("Infinix Hot 40i 128GB", "Phones", 12000, 14500, 10, 4),
    ("iPhone 13 128GB", "Phones", 72000, 82000, 2, 2),
    ("HP 250 G9 Laptop (Core i5, 8GB, 256GB SSD)", "Laptops", 52000, 60000, 5, 2),
    ("Oraimo FreePods 4 Earbuds", "Audio", 2600, 3500, 18, 6),
    ("JBL Flip 6 Bluetooth Speaker", "Audio", 11500, 14000, 6, 3),
    ('Hisense 43" Smart TV', "TVs", 28000, 33500, 7, 2),
    ("Samsung 25W Fast Charger", "Accessories", 1500, 2200, 4, 8),
    ("Anker USB-C Cable 1.8m", "Accessories", 550, 900, 40, 15),
    ("Oraimo 20000mAh Power Bank", "Accessories", 2300, 3200, 15, 6),
    ("Tempered Glass Screen Protector", "Accessories", 120, 400, 60, 20),
    ("Safaricom Airtime KSh 100", "Airtime", 95, 100, 50, 20),
    ("SanDisk 64GB microSD Card", "Storage", 750, 1200, 3, 6),
    ("Phone Back Cover (assorted)", "Accessories", 200, 500, 45, 15),
    ("Sony PlayStation 5 Slim", "Gaming", 68000, 78000, 2, 1),
]


app.teardown_appcontext(close_db)
app.register_blueprint(auth.bp)
app.register_blueprint(automation.bp)
app.register_blueprint(sms.bp)
app.register_blueprint(reports.bp)
app.register_blueprint(debts.bp)
app.register_blueprint(handover.bp)
app.register_blueprint(reviews.bp)


SCHEMA = [
    LOCAL_NOW_FUNCTION,
    """CREATE TABLE IF NOT EXISTS products (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL UNIQUE,
        category TEXT NOT NULL DEFAULT 'General',
        buying_price DOUBLE PRECISION NOT NULL CHECK (buying_price >= 0),
        selling_price DOUBLE PRECISION NOT NULL CHECK (selling_price >= 0),
        quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
        reorder_level INTEGER NOT NULL DEFAULT 5 CHECK (reorder_level >= 0),
        created_at TEXT NOT NULL DEFAULT local_now()
    )""",
    """CREATE TABLE IF NOT EXISTS customers (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        phone TEXT NOT NULL UNIQUE,
        points INTEGER NOT NULL DEFAULT 0 CHECK (points >= 0),
        created_at TEXT NOT NULL DEFAULT local_now()
    )""",
    """CREATE TABLE IF NOT EXISTS transactions (
        id SERIAL PRIMARY KEY,
        customer_id INTEGER REFERENCES customers(id),
        subtotal DOUBLE PRECISION NOT NULL,
        discount DOUBLE PRECISION NOT NULL DEFAULT 0,
        total DOUBLE PRECISION NOT NULL,
        items_count INTEGER NOT NULL,
        payment_method TEXT NOT NULL DEFAULT 'Cash',
        amount_paid DOUBLE PRECISION NOT NULL,
        change_given DOUBLE PRECISION NOT NULL DEFAULT 0,
        points_earned INTEGER NOT NULL DEFAULT 0,
        points_redeemed INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL DEFAULT local_now()
    )""",
    """CREATE TABLE IF NOT EXISTS sales (
        id SERIAL PRIMARY KEY,
        product_id INTEGER NOT NULL REFERENCES products(id),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        unit_price DOUBLE PRECISION NOT NULL,
        unit_cost DOUBLE PRECISION,  -- buying price at time of sale, for profit tracking
        total DOUBLE PRECISION NOT NULL,
        customer_id INTEGER REFERENCES customers(id),
        discount DOUBLE PRECISION NOT NULL DEFAULT 0,
        points_earned INTEGER NOT NULL DEFAULT 0,
        points_redeemed INTEGER NOT NULL DEFAULT 0,
        transaction_id INTEGER REFERENCES transactions(id),
        created_at TEXT NOT NULL DEFAULT local_now()
    )""",
    """CREATE TABLE IF NOT EXISTS restocks (
        id SERIAL PRIMARY KEY,
        product_id INTEGER NOT NULL REFERENCES products(id),
        quantity INTEGER NOT NULL CHECK (quantity > 0),
        unit_cost DOUBLE PRECISION NOT NULL,
        total_cost DOUBLE PRECISION NOT NULL,
        created_at TEXT NOT NULL DEFAULT local_now()
    )""",
    """CREATE TABLE IF NOT EXISTS loyalty_points (
        id SERIAL PRIMARY KEY,
        customer_id INTEGER NOT NULL REFERENCES customers(id),
        points INTEGER NOT NULL,
        type TEXT NOT NULL CHECK (type IN ('earn', 'redeem', 'bonus')),
        reason TEXT,
        sale_id INTEGER REFERENCES sales(id),
        created_at TEXT NOT NULL DEFAULT local_now()
    )""",
    # indexes for the date filters and joins used by reports
    "CREATE INDEX IF NOT EXISTS idx_sales_created ON sales (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_sales_product ON sales (product_id)",
    "CREATE INDEX IF NOT EXISTS idx_sales_transaction ON sales (transaction_id)",
    "CREATE INDEX IF NOT EXISTS idx_transactions_created ON transactions (created_at)",
    "CREATE INDEX IF NOT EXISTS idx_transactions_customer ON transactions (customer_id)",
    "CREATE INDEX IF NOT EXISTS idx_loyalty_customer ON loyalty_points (customer_id)",
    # price agreed at the till below the marked price (customer paid less): marked total - amount received
    "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS price_cut DOUBLE PRECISION NOT NULL DEFAULT 0",
    # prices edited per item at the till: marked total - total at the edited prices (negative if sold above marked)
    "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS price_edits DOUBLE PRECISION NOT NULL DEFAULT 0",
    # the marked (list) price of the product when it was sold; unit_price is the price actually charged
    "ALTER TABLE sales ADD COLUMN IF NOT EXISTS list_price DOUBLE PRECISION",
    # audit trail of sales the owner removed (the sale itself is deleted so no report counts it)
    """CREATE TABLE IF NOT EXISTS removed_sales (
        id SERIAL PRIMARY KEY,
        transaction_id INTEGER NOT NULL,
        receipt_no TEXT NOT NULL,
        total DOUBLE PRECISION NOT NULL,
        payment_method TEXT,
        items TEXT NOT NULL,
        customer_name TEXT,
        served_by TEXT,
        sold_at TEXT,
        reason TEXT NOT NULL,
        removed_by TEXT NOT NULL,
        removed_at TEXT NOT NULL DEFAULT local_now()
    )""",
    # removed products are hidden, not deleted: past sales, restocks and receipts still point at them
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS active BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS removed_at TEXT",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS removed_by TEXT",
    # a removed product's name can be used again by a new product
    "ALTER TABLE products DROP CONSTRAINT IF EXISTS products_name_key",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_products_active_name ON products (name) WHERE active",
    # sales on credit: credit_amount is what the customer still owes; it is added to debts row debt_id.
    # paid_now_method: how the part paid at the till was paid (Cash / M-Pesa / Card)
    "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS credit_amount DOUBLE PRECISION NOT NULL DEFAULT 0",
    "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS debt_id INTEGER",
    "ALTER TABLE transactions ADD COLUMN IF NOT EXISTS paid_now_method TEXT",
    # how a product is sold: 'piece' (counted) or 'metre' (wire, gas pipe...). Price and stock are per unit.
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS unit TEXT NOT NULL DEFAULT 'piece'",
]


def init_db():
    db = connect()
    try:
        for stmt in SCHEMA:
            db.execute(stmt)
        fresh = db.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0
        if fresh and DEMO_DATA:
            db.executemany(
                "INSERT INTO products (name, category, buying_price, selling_price, quantity, reorder_level)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                SAMPLE_PRODUCTS,
            )
            # A few sample sales so the demo dashboard isn't empty (stock already reflects them)
            ids = {r["name"]: r["id"] for r in db.execute("SELECT id, name FROM products")}
            for idx, qty in [(1, 2), (3, 1), (6, 3), (15, 4), (7, 1), (13, 5)]:
                pid = ids[SAMPLE_PRODUCTS[idx - 1][0]]
                price = db.execute("SELECT selling_price FROM products WHERE id = ?", (pid,)).fetchone()[0]
                db.execute(
                    "INSERT INTO sales (product_id, quantity, unit_price, total) VALUES (?, ?, ?, ?)",
                    (pid, qty, price, price * qty),
                )
            if db.execute("SELECT COUNT(*) FROM customers").fetchone()[0] == 0:
                seed_customers(db)
        automation.init_automation(db)
        units.migrate_quantities(db)  # after purchase_orders exists: quantities can be half metres
        if fresh and DEMO_DATA:
            seed_automation_demo(db)
        auth.init_auth(app, db)
        sms.init_sms(db)  # after users exist: adds users.phone
        debts.init_debts(db)
        handover.init_handover(db)  # after users
        reviews.init_reviews(db)  # after users and products
        backfill_transactions(db)
        fill_missing_costs(db)
        db.commit()
    finally:
        db.close()


def seed_automation_demo(db):
    """One-time demo data for performance tracking: sample stock is 'established' (60 days old),
    plus three genuinely new products for the new-product restock check."""
    if db.execute("SELECT 1 FROM settings WHERE key = 'demo_automation_seeded'").fetchone():
        return
    names = [p[0] for p in SAMPLE_PRODUCTS]
    db.execute(
        f"UPDATE products SET created_at = local_now('-60 days') WHERE name IN ({','.join('?' * len(names))})"
        " AND created_at > local_now('-60 days')", names)
    new_products = [  # name, category, buy, sell, qty, reorder, days ago, [(days ago, qty) sales]
        ("Redmi Note 13 256GB", "Phones", 21000, 25500, 3, 3, 6, [(5, 1), (3, 1), (2, 2), (1, 1)]),
        ("Oraimo Watch 4 Plus Smartwatch", "Wearables", 3800, 5200, 10, 3, 10, []),
        ("TP-Link 4G LTE Router", "Networking", 6500, 8500, 4, 2, 1, []),
    ]
    for name, cat, buy, sell, qty, reorder, age, sales in new_products:
        if db.execute("SELECT 1 FROM products WHERE name = ?", (name,)).fetchone():
            continue
        pid = db.execute(
            "INSERT INTO products (name, category, buying_price, selling_price, quantity, reorder_level, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, local_now(?))",
            (name, cat, buy, sell, qty, reorder, f"-{age} days")).lastrowid
        for days_ago, q in sales:
            db.execute(
                "INSERT INTO sales (product_id, quantity, unit_price, unit_cost, total, created_at)"
                " VALUES (?, ?, ?, ?, ?, local_now(?))",
                (pid, q, sell, buy, sell * q, f"-{days_ago} days -2 hours"))
    db.execute("INSERT INTO settings (key, value) VALUES ('demo_automation_seeded', '1')")


def fill_missing_costs(db):
    """One-time fix: products saved without a buying price (0) made every sale look like 100% profit.
    Apply the shop's 25% markup rule (buying = selling / 1.25) to them and to the past records that copied the 0."""
    if db.execute("SELECT 1 FROM settings WHERE key = 'costs_filled_25pct_markup'").fetchone():
        return
    factor = 1 + product_import.MARKUP
    db.execute("UPDATE products SET buying_price = ROUND((selling_price / ?)::numeric, 2)"
               " WHERE buying_price = 0 AND selling_price > 0", (factor,))
    db.execute("UPDATE sales SET unit_cost = ROUND((unit_price / ?)::numeric, 2)"
               " WHERE COALESCE(unit_cost, 0) = 0 AND unit_price > 0", (factor,))
    db.execute("UPDATE restocks SET unit_cost = p.buying_price, total_cost = p.buying_price * restocks.quantity"
               " FROM products p WHERE p.id = restocks.product_id AND restocks.unit_cost = 0")
    db.execute("UPDATE purchase_orders SET unit_cost = p.buying_price FROM products p"
               " WHERE p.id = purchase_orders.product_id AND purchase_orders.unit_cost = 0"
               " AND purchase_orders.status IN ('pending_review', 'ordered')")
    db.execute("INSERT INTO settings (key, value) VALUES ('costs_filled_25pct_markup', '1')")


def backfill_transactions(db):
    """Older single-item sales get their own receipt so all history shows up in Sales History."""
    db.execute("UPDATE sales SET unit_cost = (SELECT buying_price FROM products WHERE id = sales.product_id)"
               " WHERE unit_cost IS NULL")
    for s in db.execute("SELECT * FROM sales WHERE transaction_id IS NULL ORDER BY created_at, id").fetchall():
        tid = db.execute(
            "INSERT INTO transactions (customer_id, subtotal, discount, total, items_count, payment_method,"
            " amount_paid, points_earned, points_redeemed, created_at) VALUES (?, ?, ?, ?, ?, 'Cash', ?, ?, ?, ?)",
            (s["customer_id"], s["total"] + s["discount"], s["discount"], s["total"], s["quantity"], s["total"],
             s["points_earned"], s["points_redeemed"], s["created_at"]),
        ).lastrowid
        db.execute("UPDATE sales SET transaction_id = ? WHERE id = ?", (tid, s["id"]))


# ---------------- Loyalty rules ----------------
POINTS_PER_KSH = 100  # earn 1 point for every KSh 100 spent (x tier multiplier)
POINT_VALUE_KSH = 1  # 1 point = KSh 1 discount when redeemed
TIERS = [  # (name, minimum total spend in KSh, points multiplier) - highest first
    ("Gold", 150000, 2.0),
    ("Silver", 40000, 1.5),
    ("Bronze", 0, 1.0),
]
AT_RISK_DAYS = 21  # regular customer who hasn't visited in this many days


def tier_for(total_spent):
    for name, minimum, mult in TIERS:
        if total_spent >= minimum:
            return {"name": name, "multiplier": mult, "min_spend": minimum}


def next_tier(total_spent):
    nxt = None
    for name, minimum, _ in TIERS:
        if total_spent < minimum:
            nxt = {"name": name, "min_spend": minimum, "remaining": minimum - total_spent}
    return nxt


def customer_spend(db, customer_id):
    return db.execute("SELECT COALESCE(SUM(total), 0) FROM sales WHERE customer_id = ?", (customer_id,)).fetchone()[0]


def points_for(amount, total_spent_before):
    return int(amount // POINTS_PER_KSH * tier_for(total_spent_before)["multiplier"])


def seed_customers(db):
    """Sample loyal customers with ~6 weeks of shopping history (historical, doesn't touch current stock)."""
    import random
    from datetime import datetime, timedelta

    rng = random.Random(7)
    people = [  # name, phone, visits, favourite product ids
        ("Wanjiru Kamau", "0712345678", 22, [10, 12, 13, 15, 6]),
        ("Brian Otieno", "0723456789", 14, [15, 13, 9, 11]),
        ("Achieng Atieno", "0734567890", 9, [1, 10, 14, 7]),
        ("Kiprotich Kemboi", "0745678901", 6, [5, 8, 12]),
        ("Fatuma Hassan", "0756789012", 4, [16, 3, 12]),
        ("Mutua Musyoka", "0767890123", 3, [13, 15]),
    ]
    prices = {r[0]: r[1] for r in db.execute("SELECT id, selling_price FROM products")}
    now = datetime.now()
    for idx, (name, phone, visits, favs) in enumerate(people):
        cid = db.execute("INSERT INTO customers (name, phone, created_at) VALUES (?, ?, ?)",
                         (name, phone, (now - timedelta(days=50)).strftime("%Y-%m-%d %H:%M:%S"))).lastrowid
        # Last two customers haven't visited recently -> show up as "at risk"
        latest = 30 if idx >= 4 else 1
        days = sorted((rng.randint(latest, 45) for _ in range(visits)), reverse=True)
        spent, points = 0, 0
        for d in days:
            pid = rng.choice(favs)
            qty = 1 if prices[pid] >= 10000 else rng.randint(1, 3)  # big-ticket items sell one at a time
            total = prices[pid] * qty
            earned = points_for(total, spent)
            ts = (now - timedelta(days=d, hours=rng.randint(0, 9))).strftime("%Y-%m-%d %H:%M:%S")
            sid = db.execute(
                "INSERT INTO sales (product_id, quantity, unit_price, total, customer_id, points_earned, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)", (pid, qty, prices[pid], total, cid, earned, ts)).lastrowid
            if earned:
                db.execute("INSERT INTO loyalty_points (customer_id, points, type, reason, sale_id, created_at)"
                           " VALUES (?, ?, 'earn', 'Purchase', ?, ?)", (cid, earned, sid, ts))
            spent += total
            points += earned
        db.execute("UPDATE customers SET points = ? WHERE id = ?", (points, cid))


# Products joined with their sales/restock tallies
PRODUCT_QUERY = """
    SELECT p.*,
        COALESCE(s.sales_count, 0) AS sales_count,
        COALESCE(s.units_sold, 0) AS units_sold,
        COALESCE(s.revenue, 0) AS revenue,
        COALESCE(s.units_sold_7d, 0) AS units_sold_7d,
        s.last_sold_at,
        r.last_restocked_at,
        rv.avg_rating,
        COALESCE(rv.review_count, 0) AS review_count
    FROM products p
    LEFT JOIN (
        SELECT product_id, COUNT(*) AS sales_count, SUM(quantity) AS units_sold, SUM(total) AS revenue,
            SUM(CASE WHEN created_at >= local_now('-7 days') THEN quantity ELSE 0 END) AS units_sold_7d,
            MAX(created_at) AS last_sold_at
        FROM sales GROUP BY product_id
    ) s ON s.product_id = p.id
    LEFT JOIN (
        SELECT product_id, MAX(created_at) AS last_restocked_at FROM restocks GROUP BY product_id
    ) r ON r.product_id = p.id
    LEFT JOIN (
        SELECT product_id, ROUND(AVG(rating)::numeric, 1)::float AS avg_rating, COUNT(*) AS review_count
        FROM product_reviews GROUP BY product_id
    ) rv ON rv.product_id = p.id
"""


def suggested_order(p):
    """Order enough to cover two weeks of recent sales, or double the reorder level."""
    target = max(p["reorder_level"] * 2, p.get("units_sold_7d", 0) * 2)
    return max(target - p["quantity"], 1)


def product_dict(row):
    d = dict(row)
    d["low_stock"] = d["quantity"] <= d["reorder_level"]
    if d["low_stock"]:
        d["suggested_order"] = suggested_order(d)
        d["suggested_cost"] = d["suggested_order"] * d["buying_price"]
    return d


def fetch_product(db, pid):
    row = db.execute(PRODUCT_QUERY + " WHERE p.id = ?", (pid,)).fetchone()
    return product_dict(row) if row else None


def low_stock_products(db):
    rows = db.execute(
        PRODUCT_QUERY
        + " WHERE p.active AND p.quantity <= p.reorder_level ORDER BY (p.quantity * 1.0 / GREATEST(p.reorder_level, 1)), p.name"
    ).fetchall()
    return [product_dict(r) for r in rows]


# ---------------- Products ----------------
@app.get("/api/products")
def list_products():
    rows = get_db().execute(PRODUCT_QUERY + " WHERE p.active ORDER BY p.name").fetchall()
    return jsonify([product_dict(r) for r in rows])


@app.post("/api/products")
def add_product():
    data = request.get_json(silent=True) or {}
    try:
        name = str(data.get("name", "")).strip()
        category = str(data.get("category") or "General").strip()
        selling = float(data["selling_price"])
        # Buying price left blank or 0: work it out from the selling price (25% markup)
        buying = float(data.get("buying_price") or 0) or product_import.cost_from_selling(selling)
        reorder = int(data["reorder_level"])
        unit = str(data.get("unit") or units.default_unit(name))
        if unit not in UNITS:
            return jsonify(error="Sold per must be piece or metre."), 400
        qty = parse_qty(data["quantity"], unit)
    except QuantityError as e:
        return jsonify(error=str(e)), 400
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Please fill in all fields with valid numbers."), 400
    if not name:
        return jsonify(error="Product name is required."), 400
    if min(buying, selling, qty, reorder) < 0:
        return jsonify(error="Values cannot be negative."), 400

    db = get_db()
    try:
        cur = db.execute(
            "INSERT INTO products (name, category, buying_price, selling_price, quantity, reorder_level, unit)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (name, category, buying, selling, qty, reorder, unit),
        )
        db.commit()
    except IntegrityError:
        return jsonify(error=f"A product named '{name}' already exists."), 409
    return jsonify(fetch_product(db, cur.lastrowid)), 201


@app.put("/api/products/<int:pid>/price")
def update_product_price(pid):
    """Change a product's selling price (owner only). Past sales keep the price they were sold at."""
    data = request.get_json(silent=True) or {}
    try:
        selling = round(float(data["selling_price"]), 2)
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Enter a valid selling price."), 400
    if selling != selling or selling < 0 or selling == float("inf"):
        return jsonify(error="Enter a valid selling price."), 400
    db = get_db()
    if db.execute("UPDATE products SET selling_price = ? WHERE id = ? AND active", (selling, pid)).rowcount == 0:
        return jsonify(error="Product not found."), 404
    db.commit()
    return jsonify(fetch_product(db, pid))


@app.put("/api/products/<int:pid>/quantity")
def update_product_quantity(pid):
    """Owner only: set how many are in stock after a stock count (breakage, theft, miscounted stock).
    Use Restock for new stock bought, so its cost is recorded."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    product = db.execute("SELECT unit FROM products WHERE id = ? AND active", (pid,)).fetchone()
    if product is None:
        return jsonify(error="Product not found. It may have been removed."), 404
    try:
        qty = parse_qty(data.get("quantity"), product["unit"])
    except QuantityError as e:
        return jsonify(error=str(e)), 400
    if qty < 0:
        return jsonify(error="Stock cannot be negative."), 400
    db.execute("UPDATE products SET quantity = ? WHERE id = ?", (qty, pid))
    db.commit()
    return jsonify(fetch_product(db, pid))


@app.put("/api/products/<int:pid>/unit")
def update_product_unit(pid):
    """Owner only: sell a product per piece or per metre. The price and stock figures stay as they are
    (they are read as per metre / metres in stock once the unit is metre)."""
    unit = str((request.get_json(silent=True) or {}).get("unit") or "")
    if unit not in UNITS:
        return jsonify(error="Sold per must be piece or metre."), 400
    db = get_db()
    if db.execute("UPDATE products SET unit = ? WHERE id = ? AND active", (unit, pid)).rowcount == 0:
        return jsonify(error="Product not found."), 404
    db.commit()
    return jsonify(fetch_product(db, pid))


@app.delete("/api/products/<int:pid>")
def remove_product(pid):
    """Owner and staff: take a product off the shop's list. It is hidden rather than deleted so past sales,
    receipts, restocks and reports still show it. Any open purchase order for it is cancelled."""
    db = get_db()
    try:
        row = db.execute("UPDATE products SET active = FALSE, removed_at = local_now(), removed_by = ?"
                         " WHERE id = ? AND active RETURNING name", (auth.current_user()["name"], pid)).fetchone()
        if row is None:
            db.rollback()
            return jsonify(error="Product not found. It may already have been removed."), 404
        db.execute("UPDATE purchase_orders SET status = 'cancelled', updated_at = local_now()"
                   " WHERE product_id = ? AND status IN ('pending_review', 'ordered')", (pid,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return jsonify(ok=True, name=row["name"])


@app.get("/api/products/removed")
def list_removed_products():
    rows = get_db().execute(
        "SELECT id, name, category, selling_price, quantity, removed_at, removed_by FROM products"
        " WHERE NOT active ORDER BY removed_at DESC, id DESC").fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/api/products/<int:pid>/restore")
def restore_product(pid):
    """Owner and staff: put a removed product back on the list (with the stock it had when removed)."""
    db = get_db()
    p = db.execute("SELECT name FROM products WHERE id = ? AND NOT active", (pid,)).fetchone()
    if p is None:
        return jsonify(error="Product not found. It may already have been restored."), 404
    try:
        db.execute("UPDATE products SET active = TRUE, removed_at = NULL, removed_by = NULL WHERE id = ?", (pid,))
        db.commit()
    except IntegrityError:
        return jsonify(error=f"Can't restore: another product is already named '{p['name']}'."
                             " Rename or remove that one first."), 409
    return jsonify(fetch_product(db, pid))


@app.post("/api/products/import")
def import_products():
    """Upload an Excel/CSV product list. ?commit=1 saves it; otherwise it's a preview."""
    f = request.files.get("file")
    if f is None or not f.filename:
        return jsonify(error="Choose an Excel (.xlsx) or CSV file to import."), 400
    data = f.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        return jsonify(error="File is too large (max 10 MB)."), 400
    try:
        columns, items, errors = product_import.parse(f.filename, data)
    except product_import.ProductFileError as e:
        return jsonify(error=str(e)), 400
    commit = request.args.get("commit") == "1"
    if commit and not items:
        return jsonify(error="No valid products to import."), 400
    created, updated, unchanged, rejected = product_import.apply(get_db(), items, commit)
    errors = sorted(errors + rejected, key=lambda e: e["row"])
    if commit and not (created or updated) and rejected:
        return jsonify(error="No valid products to import."), 400
    return jsonify(committed=commit, columns=columns, created=created, updated=updated,
                   unchanged=unchanged, errors=errors)


@app.get("/api/products/import/template")
def import_template():
    return Response(
        product_import.template_xlsx(),
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=NyamsComm_Products_Template.xlsx"})


@app.post("/api/products/<int:pid>/restock")
def restock_product(pid):
    data = request.get_json(silent=True) or {}
    db = get_db()
    product = db.execute("SELECT * FROM products WHERE id = ? AND active", (pid,)).fetchone()
    if product is None:
        return jsonify(error="Product not found. It may have been removed."), 404
    try:
        qty = parse_qty(data.get("quantity"), product["unit"])
    except QuantityError as e:
        return jsonify(error=str(e)), 400
    if qty <= 0:
        return jsonify(error="Quantity must be greater than zero."), 400
    # Optional: actual cost paid per unit this time; defaults to the product's buying price
    try:
        unit_cost = float(data.get("unit_cost") or product["buying_price"])
    except (TypeError, ValueError):
        return jsonify(error="Enter a valid unit cost."), 400
    db.execute("UPDATE products SET quantity = quantity + ? WHERE id = ?", (qty, pid))
    db.execute(
        "INSERT INTO restocks (product_id, quantity, unit_cost, total_cost) VALUES (?, ?, ?, ?)",
        (pid, qty, unit_cost, unit_cost * qty),
    )
    db.commit()
    return jsonify(fetch_product(db, pid))


@app.get("/api/restocks")
def list_restocks():
    rows = get_db().execute(
        "SELECT r.*, p.name AS product_name, p.unit FROM restocks r JOIN products p ON p.id = r.product_id"
        " ORDER BY r.id DESC LIMIT 100"
    ).fetchall()
    return jsonify([dict(r) for r in rows])


def _take_back_stock(db, product_id, qty):
    """Remove qty units added by a restock. Returns an error message if some of them are already sold."""
    p = db.execute("SELECT name, quantity FROM products WHERE id = ?", (product_id,)).fetchone()
    if p and p["quantity"] < qty:
        return (f"Can't take back {qty} units of {p['name']}: only {p['quantity']} are left in stock "
                "(the rest have been sold).")
    db.execute("UPDATE products SET quantity = quantity - ? WHERE id = ?", (qty, product_id))
    return None


@app.put("/api/restocks/<int:rid>")
def edit_restock(rid):
    """Owner only (Restocking page): fix a restock entered for the wrong product or wrong quantity.
    Takes the old units back off the old product and adds the new units to the chosen product."""
    data = request.get_json(silent=True) or {}
    db = get_db()
    old = db.execute("SELECT * FROM restocks WHERE id = ?", (rid,)).fetchone()
    if old is None:
        return jsonify(error="Restock not found. It may have been removed."), 404
    try:
        pid = int(data["product_id"] if data.get("product_id") is not None else old["product_id"])
        qty = float(data["quantity"] if data.get("quantity") not in (None, "") else old["quantity"])
    except (TypeError, ValueError):
        return jsonify(error="Enter a valid quantity."), 400
    if qty <= 0:
        return jsonify(error="Quantity must be greater than zero."), 400
    product = db.execute("SELECT * FROM products WHERE id = ? AND (active OR id = ?)",
                         (pid, old["product_id"])).fetchone()
    if product is not None:
        try:
            qty = parse_qty(qty, product["unit"])
        except QuantityError as e:
            return jsonify(error=str(e)), 400
    if product is None:
        return jsonify(error="Product not found. It may have been removed."), 404
    # Same product: keep what was paid per unit. Different product: use that product's buying price.
    unit_cost = old["unit_cost"] if pid == old["product_id"] else product["buying_price"]
    try:
        if pid == old["product_id"]:
            # only the difference moves: 50 -> 45 takes back 5 units, 45 -> 50 adds 5
            err = _take_back_stock(db, pid, old["quantity"] - qty) if qty < old["quantity"] else None
            if qty > old["quantity"]:
                db.execute("UPDATE products SET quantity = quantity + ? WHERE id = ?", (qty - old["quantity"], pid))
        else:
            err = _take_back_stock(db, old["product_id"], old["quantity"])
            if not err:
                db.execute("UPDATE products SET quantity = quantity + ? WHERE id = ?", (qty, pid))
        if err:
            db.rollback()
            return jsonify(error=err), 409
        db.execute("UPDATE restocks SET product_id = ?, quantity = ?, unit_cost = ?, total_cost = ? WHERE id = ?",
                   (pid, qty, unit_cost, unit_cost * qty, rid))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return jsonify(ok=True, product=fetch_product(db, pid))


@app.delete("/api/restocks/<int:rid>")
def delete_restock(rid):
    """Owner only: undo a restock that never happened. Takes its units back off the product."""
    db = get_db()
    old = db.execute("SELECT * FROM restocks WHERE id = ?", (rid,)).fetchone()
    if old is None:
        return jsonify(error="Restock not found. It may have been removed."), 404
    try:
        err = _take_back_stock(db, old["product_id"], old["quantity"])
        if err:
            db.rollback()
            return jsonify(error=err), 409
        db.execute("DELETE FROM restocks WHERE id = ?", (rid,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return jsonify(ok=True, product=fetch_product(db, old["product_id"]))


@app.get("/api/products/low-stock")
def get_low_stock():
    return jsonify(low_stock_products(get_db()))


# ---------------- Sales ----------------
@app.get("/api/sales")
def list_sales():
    rows = get_db().execute(
        "SELECT s.*, p.name AS product_name, c.name AS customer_name FROM sales s"
        " JOIN products p ON p.id = s.product_id LEFT JOIN customers c ON c.id = s.customer_id"
        " ORDER BY s.id DESC LIMIT 100"
    ).fetchall()
    return jsonify([dict(r) for r in rows])


PAYMENT_METHODS = ["Cash", "M-Pesa", "Card", "Credit"]  # recorded as a label only (no payment integration)


class SaleError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def items_count(products, wanted):
    """Items on a receipt: pieces are counted one by one; a product sold per metre counts as 1 item
    however many metres were cut (20 m of wire is 1 item, not 20)."""
    return sum(1 if products[pid]["unit"] == "metre" else qty for pid, qty in wanted.items())


def checkout(db, items, customer_id=None, redeem=0, payment_method="Cash", amount_paid=None, credit=None):
    """Create one receipt with many line items. All-or-nothing: any problem rolls everything back.

    payment_method "Credit": amount_paid is the part paid now (0 = all on credit) and the rest is added to the
    debtors book. credit = {debt_id (an existing debtor) or name + phone, due_date, paid_now_method}."""
    if not items:
        raise SaleError("Add at least one product to the sale.")
    if payment_method not in PAYMENT_METHODS:
        raise SaleError(f"Payment method must be one of: {', '.join(PAYMENT_METHODS)}.")
    if redeem < 0:
        raise SaleError("Points to redeem cannot be negative.")

    # Validate quantities and prices. Each item may carry its own unit_price (a price agreed with the
    # customer); without one the product's marked selling price is used. Same product + same price = one line.
    requested = []
    for it in items:
        try:
            pid, qty = int(it["product_id"]), float(it["quantity"])
            price = it.get("unit_price")
            price = None if price in (None, "") else round(float(price), 2)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise SaleError("Each item needs a product, a valid quantity and a valid price.")
        if qty <= 0:
            raise SaleError("Quantities must be greater than zero.")
        if price is not None and (price != price or price < 0 or price == float("inf")):
            raise SaleError("Prices must be zero or more.")
        requested.append((pid, qty, price))

    products, wanted, merged = {}, {}, {}
    for pid, qty, price in requested:
        if pid not in products:
            p = db.execute("SELECT * FROM products WHERE id = ? AND active", (pid,)).fetchone()
            if p is None:
                raise SaleError("Product not found. It may have been removed from the shop.", 404)
            products[pid] = p
        try:
            qty = parse_qty(qty, products[pid]["unit"])
        except QuantityError as e:
            raise SaleError(f"{products[pid]['name']}: {e}")
        price = products[pid]["selling_price"] if price is None else price
        wanted[pid] = wanted.get(pid, 0) + qty
        merged[(pid, price)] = merged.get((pid, price), 0) + qty
    for pid, qty in wanted.items():
        if products[pid]["quantity"] < qty:
            raise SaleError(f"Not enough stock. Only {products[pid]['quantity']} left of {products[pid]['name']}.")

    lines = [{"product": products[pid], "qty": qty, "price": price, "gross": round(price * qty, 2)}
             for (pid, price), qty in merged.items()]
    subtotal = round(sum(l["gross"] for l in lines), 2)
    marked = round(sum(l["product"]["selling_price"] * l["qty"] for l in lines), 2)
    price_edits = round(marked - subtotal, 2)

    customer = None
    if customer_id is not None:
        customer = db.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone()
        if customer is None:
            raise SaleError("Customer not found.", 404)
    if redeem and customer is None:
        raise SaleError("Select a customer to redeem points.")
    if customer is not None and redeem > customer["points"]:
        raise SaleError(f"{customer['name']} only has {customer['points']} points.")
    discount = redeem * POINT_VALUE_KSH
    if discount > subtotal:
        raise SaleError(f"Discount (KSh {discount:,.0f}) is more than the sale total (KSh {subtotal:,.0f}).")
    total = subtotal - discount

    # Amount received: less than the total = a price agreed with the customer (recorded as price_cut);
    # more than the total = change (cash only). On Credit, less than the total = the rest is owed.
    price_cut, credit_amount, paid_now_method, debtor = 0, 0, None, None
    if payment_method == "Credit":
        paid = round(float(amount_paid or 0), 2)
        if paid != paid or paid < 0:
            raise SaleError("Amount paid now cannot be negative.")
        if paid >= total:
            raise SaleError("The amount paid now covers the whole total. Choose Cash, M-Pesa or Card instead of Credit.")
        credit_amount = round(total - paid, 2)
        debtor = find_debtor(db, credit or {}, customer)
        if paid > 0:
            paid_now_method = (credit or {}).get("paid_now_method")
            if paid_now_method not in CREDIT_PAID_NOW_METHODS:
                raise SaleError("Choose how the part paid now was paid (Cash, M-Pesa or Card).")
    elif amount_paid not in (None, ""):
        paid = round(float(amount_paid), 2)
        if paid <= 0:
            raise SaleError("Amount received must be more than zero.")
        if paid < total:
            price_cut, total = total - paid, paid
        elif paid > total and payment_method != "Cash":
            raise SaleError(f"Amount received (KSh {paid:,.0f}) is more than the total (KSh {total:,.0f}).")
    else:
        paid = total
    earned = points_for(total, customer_spend(db, customer_id)) if customer is not None else 0

    try:
        tid = db.execute(
            "INSERT INTO transactions (customer_id, subtotal, discount, total, items_count, payment_method,"
            " amount_paid, change_given, points_earned, points_redeemed, price_cut, price_edits)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (customer_id, subtotal, discount, total, items_count(products, wanted), payment_method, paid, max(paid - total, 0),
             earned, redeem, price_cut, price_edits),
        ).lastrowid
        reduction = discount + price_cut
        remaining = reduction
        for i, l in enumerate(lines):
            p, qty = l["product"], l["qty"]
            # Spread points discount + agreed price cut across lines so per-product revenue stays accurate
            if i == len(lines) - 1:
                share = remaining
            else:
                share = round(reduction * l["gross"] / subtotal, 2) if subtotal else 0
            remaining -= share
            cur = db.execute("UPDATE products SET quantity = quantity - ? WHERE id = ? AND quantity >= ?",
                             (qty, p["id"], qty))
            if cur.rowcount == 0:
                raise SaleError(f"Not enough stock of {p['name']}.")
            db.execute(
                "INSERT INTO sales (product_id, quantity, unit_price, unit_cost, total, customer_id, discount,"
                " transaction_id, list_price) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (p["id"], qty, l["price"], p["buying_price"], l["gross"] - share, customer_id, share, tid,
                 p["selling_price"]),
            )
        if customer is not None:
            receipt = receipt_no(tid)
            if redeem:
                db.execute("INSERT INTO loyalty_points (customer_id, points, type, reason) VALUES (?, ?, 'redeem', ?)",
                           (customer_id, -redeem, f"Discount on receipt {receipt}"))
            if earned:
                db.execute("INSERT INTO loyalty_points (customer_id, points, type, reason) VALUES (?, ?, 'earn', ?)",
                           (customer_id, earned, f"Purchase, receipt {receipt}"))
            db.execute("UPDATE customers SET points = points + ? WHERE id = ?", (earned - redeem, customer_id))
        if credit_amount:
            debt_id = add_sale_debt(db, tid, debtor, credit_amount, total, paid)
            db.execute("UPDATE transactions SET credit_amount = ?, debt_id = ?, paid_now_method = ? WHERE id = ?",
                       (credit_amount, debt_id, paid_now_method, tid))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return tid


CREDIT_PAID_NOW_METHODS = ("Cash", "M-Pesa", "Card")


def find_debtor(db, credit, customer):
    """Who owes the money on a credit sale: an existing debtor (debt_id), else an existing debtor with the same
    phone number, else a new debtor. Name/phone default to the loyalty customer on the sale."""
    due = str(credit.get("due_date") or "").strip()[:10] or None
    if credit.get("debt_id"):
        try:
            did = int(credit["debt_id"])
        except (TypeError, ValueError):
            raise SaleError("Choose a valid debtor.")
        row = db.execute("SELECT id, name FROM debts WHERE id = ? AND kind = 'debtor'", (did,)).fetchone()
        if row is None:
            raise SaleError("That debtor was not found. It may have been deleted.", 404)
        return {"id": row["id"], "name": row["name"], "due_date": due}
    name = str(credit.get("name") or (customer["name"] if customer else "")).strip()[:120]
    phone = str(credit.get("phone") or (customer["phone"] if customer else "")).strip()[:30]
    if not name:
        raise SaleError("Enter the name of the customer taking goods on credit.")
    digits = re.sub(r"\D", "", phone)
    if len(digits) >= 9:  # same phone number = same person: add to their existing balance
        row = db.execute(
            "SELECT id, name FROM debts WHERE kind = 'debtor'"
            " AND right(regexp_replace(COALESCE(phone, ''), '[^0-9]', '', 'g'), 9) = ? ORDER BY id LIMIT 1",
            (digits[-9:],)).fetchone()
        if row:
            return {"id": row["id"], "name": row["name"], "due_date": due}
    return {"id": None, "name": name, "phone": phone or None, "due_date": due}


def add_sale_debt(db, tid, debtor, amount, total, paid):
    """Record what is still owed on credit sale tid in the debtors book. Returns the debts row id."""
    receipt, user = receipt_no(tid), auth.current_user()["name"]
    note = f"Goods on credit, receipt {receipt}" + (
        f" (total {_ksh(total)}, paid {_ksh(paid)} now)" if paid else f" (total {_ksh(total)})")
    if debtor["id"]:
        row = db.execute("SELECT balance FROM debts WHERE id = ? FOR UPDATE", (debtor["id"],)).fetchone()
        balance = round(row["balance"] + amount, 2)
        db.execute("UPDATE debts SET balance = ?, due_date = COALESCE(?, due_date), updated_at = local_now()"
                   " WHERE id = ?", (balance, debtor["due_date"], debtor["id"]))
        did = debtor["id"]
    else:
        balance = amount
        did = db.execute("INSERT INTO debts (kind, name, phone, due_date, balance, created_by)"
                         " VALUES ('debtor', ?, ?, ?, ?, ?)",
                         (debtor["name"], debtor["phone"], debtor["due_date"], amount, user)).lastrowid
    db.execute("INSERT INTO debt_entries (debt_id, type, amount, balance_after, note, user_name)"
               " VALUES (?, 'add', ?, ?, ?, ?)", (did, amount, balance, note, user))
    return did


def receipt_no(tid):
    return f"DB-{tid:05d}"


TRANSACTION_QUERY = """
    SELECT t.*, c.name AS customer_name, c.phone AS customer_phone, u.name AS served_by, dbt.name AS debtor_name,
        (SELECT COALESCE(SUM(s.total - COALESCE(s.unit_cost, 0) * s.quantity), 0) FROM sales s
         WHERE s.transaction_id = t.id) AS profit
    FROM transactions t LEFT JOIN customers c ON c.id = t.customer_id
    LEFT JOIN users u ON u.id = t.user_id LEFT JOIN debts dbt ON dbt.id = t.debt_id
"""


def transaction_dicts(db, rows):
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    placeholders = ",".join("?" * len(ids))
    items = {}
    for s in db.execute(
        "SELECT s.*, p.name AS product_name, p.unit FROM sales s JOIN products p ON p.id = s.product_id"
        f" WHERE s.transaction_id IN ({placeholders}) ORDER BY s.id", ids
    ).fetchall():
        items.setdefault(s["transaction_id"], []).append(
            {k: s[k] for k in ("id", "product_id", "product_name", "quantity", "unit_price", "list_price",
                              "discount", "total", "unit")}
        )
    out = []
    for r in rows:
        d = dict(r)
        d["receipt_no"] = receipt_no(d["id"])
        d["items"] = items.get(d["id"], [])
        out.append(d)
    return out


def fetch_transaction(db, tid):
    rows = db.execute(TRANSACTION_QUERY + " WHERE t.id = ?", (tid,)).fetchall()
    return transaction_dicts(db, rows)[0] if rows else None


def run_checkout(data):
    db = get_db()
    try:
        customer_id = int(data["customer_id"]) if data.get("customer_id") else None
        redeem = int(data.get("redeem_points") or 0)
        credit = data.get("credit") if isinstance(data.get("credit"), dict) else None
        tid = checkout(db, data.get("items") or [], customer_id, redeem,
                       data.get("payment_method") or "Cash", data.get("amount_paid"), credit)
        db.execute("UPDATE transactions SET user_id = ? WHERE id = ?", (auth.current_user()["id"], tid))
        db.commit()
    except SaleError as e:
        return jsonify(error=str(e)), e.status
    except (TypeError, ValueError):
        return jsonify(error="Invalid sale details."), 400
    sms.in_background(sms.notify_sale, tid)  # SMS boss & staff without slowing the till
    tx = fetch_transaction(db, tid)
    products = [fetch_product(db, it["product_id"]) for it in tx["items"]]
    return jsonify(
        transaction=tx,
        low_stock=[p for p in products if p["low_stock"]],
        customer=fetch_customer(db, customer_id) if customer_id else None,
    ), 201


@app.post("/api/transactions")
def create_transaction():
    return run_checkout(request.get_json(silent=True) or {})


@app.post("/api/sales")
def record_sale():
    """Single-item shortcut kept for compatibility; uses the same checkout."""
    data = request.get_json(silent=True) or {}
    data["items"] = [{"product_id": data.get("product_id"), "quantity": data.get("quantity")}]
    return run_checkout(data)


@app.delete("/api/transactions/<int:tid>")
def remove_transaction(tid):
    """Owner only (not in auth.STAFF_ALLOWED): delete a sale that didn't really happen. Puts the stock back,
    reverses the loyalty points and keeps a copy in removed_sales."""
    reason = str((request.get_json(silent=True) or {}).get("reason") or "").strip()
    if len(reason) < 3:
        return jsonify(error="Write why this sale is being removed."), 400
    db = get_db()
    tx = fetch_transaction(db, tid)
    if tx is None:
        return jsonify(error="Sale not found. It may already have been removed."), 404
    try:
        sale_ids = [r["id"] for r in db.execute("SELECT id FROM sales WHERE transaction_id = ?", (tid,)).fetchall()]
        for it in db.execute("SELECT product_id, SUM(quantity) AS qty FROM sales WHERE transaction_id = ?"
                             " GROUP BY product_id", (tid,)).fetchall():
            db.execute("UPDATE products SET quantity = quantity + ? WHERE id = ?", (it["qty"], it["product_id"]))
        if tx["customer_id"]:
            receipt = receipt_no(tid)
            db.execute("DELETE FROM loyalty_points WHERE customer_id = ? AND reason LIKE ?",
                       (tx["customer_id"], f"%receipt {receipt}"))
            # points earned on this sale come off, points spent on it are given back (never below zero)
            db.execute("UPDATE customers SET points = GREATEST(points - ? + ?, 0) WHERE id = ?",
                       (tx["points_earned"], tx["points_redeemed"], tx["customer_id"]))
        if tx["credit_amount"] and tx["debt_id"]:
            # take the amount this sale added back off the debtor (never below zero)
            d = db.execute("SELECT balance FROM debts WHERE id = ? FOR UPDATE", (tx["debt_id"],)).fetchone()
            if d is not None:
                new_balance = round(max(d["balance"] - tx["credit_amount"], 0), 2)
                if new_balance != round(d["balance"], 2):
                    db.execute("UPDATE debts SET balance = ?, updated_at = local_now() WHERE id = ?",
                               (new_balance, tx["debt_id"]))
                    db.execute("INSERT INTO debt_entries (debt_id, type, amount, balance_after, note, user_name)"
                               " VALUES (?, 'adjust', ?, ?, ?, ?)",
                               (tx["debt_id"], round(new_balance - d["balance"], 2), new_balance,
                                f"Sale {tx['receipt_no']} removed: {reason}"[:200], auth.current_user()["name"]))
        if sale_ids:
            marks = ",".join("?" * len(sale_ids))
            db.execute(f"DELETE FROM loyalty_points WHERE sale_id IN ({marks})", sale_ids)
        db.execute("DELETE FROM sales WHERE transaction_id = ?", (tid,))
        db.execute("DELETE FROM transactions WHERE id = ?", (tid,))
        db.execute(
            "INSERT INTO removed_sales (transaction_id, receipt_no, total, payment_method, items, customer_name,"
            " served_by, sold_at, reason, removed_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (tid, tx["receipt_no"], tx["total"], tx["payment_method"],
             ", ".join(f"{i['quantity']} m {i['product_name']}" if i["unit"] == "metre"
                       else f"{i['quantity']}x {i['product_name']}" for i in tx["items"]),
             tx["customer_name"], tx["served_by"], tx["created_at"], reason, auth.current_user()["name"]))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return jsonify(ok=True, receipt_no=tx["receipt_no"], restocked=tx["items_count"])


@app.get("/api/transactions/removed")
def removed_transactions():
    db_rows = get_db().execute("SELECT * FROM removed_sales ORDER BY removed_at DESC, id DESC LIMIT 100").fetchall()
    return jsonify([dict(r) for r in db_rows])


@app.get("/api/transactions/<int:tid>")
def get_transaction(tid):
    tx = fetch_transaction(get_db(), tid)
    if tx is None:
        return jsonify(error="Receipt not found."), 404
    return jsonify(tx)


@app.get("/api/transactions")
def list_transactions():
    """Sales history with filters: from/to (YYYY-MM-DD), payment, q (receipt no., customer or product)."""
    db = get_db()
    where, params = [], []
    if request.args.get("from"):
        where.append("left(t.created_at, 10) >= ?")
        params.append(request.args["from"])
    if request.args.get("to"):
        where.append("left(t.created_at, 10) <= ?")
        params.append(request.args["to"])
    if request.args.get("payment"):
        where.append("t.payment_method = ?")
        params.append(request.args["payment"])
    q = (request.args.get("q") or "").strip()
    if q:
        digits = "".join(ch for ch in q if ch.isdigit())
        where.append(
            "(c.name ILIKE ? OR c.phone ILIKE ? OR t.id = ? OR EXISTS (SELECT 1 FROM sales s JOIN products p"
            " ON p.id = s.product_id WHERE s.transaction_id = t.id AND p.name ILIKE ?))"
        )
        params += [f"%{q}%", f"%{q}%", int(digits) if digits else -1, f"%{q}%"]
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    base = " FROM transactions t LEFT JOIN customers c ON c.id = t.customer_id" + clause
    in_filtered = " s.transaction_id IN (SELECT t.id" + base + ")"

    rows = db.execute(TRANSACTION_QUERY + clause + " ORDER BY t.created_at DESC, t.id DESC LIMIT 200", params).fetchall()
    summary = dict(db.execute(
        "SELECT COUNT(*) AS count, COALESCE(SUM(t.total), 0) AS revenue, COALESCE(SUM(t.items_count), 0) AS items,"
        " COALESCE(SUM(t.discount), 0) AS points_discounts,"
        " COALESCE(SUM(t.price_cut + t.price_edits), 0) AS price_cuts,"
        " COALESCE(SUM(t.discount + t.price_cut + t.price_edits), 0) AS discounts,"
        " COALESCE(SUM(CASE WHEN t.customer_id IS NOT NULL THEN 1 ELSE 0 END), 0) AS loyalty_sales" + base, params
    ).fetchone())
    daily = db.execute(
        "SELECT left(t.created_at, 10) AS day, COUNT(*) AS count, SUM(t.total) AS revenue" + base
        + " GROUP BY day ORDER BY day DESC LIMIT 31", params
    ).fetchall()
    payments = db.execute(
        "SELECT t.payment_method AS method, COUNT(*) AS count, SUM(t.total) AS revenue" + base
        + " GROUP BY t.payment_method ORDER BY revenue DESC", params
    ).fetchall()
    top = db.execute(
        "SELECT p.name, p.unit, SUM(s.quantity) AS units, SUM(s.total) AS revenue FROM sales s"
        " JOIN products p ON p.id = s.product_id WHERE" + in_filtered + " GROUP BY p.id ORDER BY units DESC LIMIT 5",
        params,
    ).fetchall()
    return jsonify(
        transactions=transaction_dicts(db, rows),
        summary=summary,
        daily=[dict(r) for r in reversed(daily)],
        payments=[dict(r) for r in payments],
        top_products=[dict(r) for r in top],
        payment_methods=PAYMENT_METHODS,
    )


# ---------------- Customers & loyalty ----------------
CUSTOMER_QUERY = """
    SELECT c.*,
        COUNT(DISTINCT s.transaction_id) AS visits,
        COALESCE(SUM(s.total), 0) AS total_spent,
        COALESCE(SUM(s.quantity), 0) AS items_bought,
        COALESCE(SUM(s.points_redeemed), 0) AS points_redeemed_total,
        MAX(s.created_at) AS last_visit,
        MIN(s.created_at) AS first_visit,
        COUNT(DISTINCT CASE WHEN s.created_at >= local_now('-30 days') THEN s.transaction_id END) AS visits_30d
    FROM customers c LEFT JOIN sales s ON s.customer_id = c.id
"""


def customer_dict(row):
    from datetime import datetime

    d = dict(row)
    d["tier"] = tier_for(d["total_spent"])["name"]
    d["multiplier"] = tier_for(d["total_spent"])["multiplier"]
    d["next_tier"] = next_tier(d["total_spent"])
    d["points_value"] = d["points"] * POINT_VALUE_KSH
    if d["last_visit"]:
        days = (datetime.now() - datetime.strptime(d["last_visit"], "%Y-%m-%d %H:%M:%S")).days
        d["days_since_visit"] = days
        if days >= AT_RISK_DAYS:
            d["status"] = "At risk"
        elif d["visits_30d"] >= 8:
            d["status"] = "Loyal"
        elif d["visits_30d"] >= 3:
            d["status"] = "Regular"
        else:
            d["status"] = "Occasional"
    else:
        d["days_since_visit"] = None
        d["status"] = "New"
    return d


def fetch_customer(db, cid):
    row = db.execute(CUSTOMER_QUERY + " WHERE c.id = ? GROUP BY c.id", (cid,)).fetchone()
    return customer_dict(row) if row else None


def all_customers(db):
    rows = db.execute(CUSTOMER_QUERY + " GROUP BY c.id ORDER BY total_spent DESC, c.name").fetchall()
    return [customer_dict(r) for r in rows]


def normalize_phone(phone):
    digits = "".join(ch for ch in str(phone) if ch.isdigit())
    if digits.startswith("254") and len(digits) == 12:
        digits = "0" + digits[3:]
    if len(digits) == 9 and digits[0] in "17":
        digits = "0" + digits
    return digits if len(digits) == 10 and digits.startswith(("07", "01")) else None


@app.get("/api/loyalty/rules")
def loyalty_rules():
    return jsonify(
        points_per_ksh=POINTS_PER_KSH,
        point_value_ksh=POINT_VALUE_KSH,
        at_risk_days=AT_RISK_DAYS,
        tiers=[{"name": n, "min_spend": m, "multiplier": x} for n, m, x in reversed(TIERS)],
    )


@app.get("/api/customers")
def list_customers():
    return jsonify(all_customers(get_db()))


@app.post("/api/customers")
def add_customer():
    data = request.get_json(silent=True) or {}
    name = str(data.get("name", "")).strip()
    phone = normalize_phone(data.get("phone", ""))
    if not name:
        return jsonify(error="Customer name is required."), 400
    if not phone:
        return jsonify(error="Enter a valid Kenyan phone number, e.g. 0712 345 678."), 400
    db = get_db()
    try:
        cur = db.execute("INSERT INTO customers (name, phone) VALUES (?, ?)", (name, phone))
        db.commit()
    except IntegrityError:
        return jsonify(error=f"A customer with phone {phone} already exists."), 409
    return jsonify(fetch_customer(db, cur.lastrowid)), 201


@app.get("/api/customers/<int:cid>")
def customer_detail(cid):
    db = get_db()
    customer = fetch_customer(db, cid)
    if customer is None:
        return jsonify(error="Customer not found."), 404
    favourites = db.execute(
        "SELECT p.id, p.name, p.category, p.unit, COUNT(*) AS times_bought, SUM(s.quantity) AS units, SUM(s.total) AS spent"
        " FROM sales s JOIN products p ON p.id = s.product_id WHERE s.customer_id = ?"
        " GROUP BY p.id ORDER BY units DESC, spent DESC LIMIT 5", (cid,)).fetchall()
    categories = db.execute(
        "SELECT p.category, SUM(s.total) AS spent FROM sales s JOIN products p ON p.id = s.product_id"
        " WHERE s.customer_id = ? GROUP BY p.category ORDER BY spent DESC", (cid,)).fetchall()
    days = db.execute(
        "SELECT CAST(EXTRACT(DOW FROM created_at::timestamp) AS INTEGER) AS dow, COUNT(*) AS visits FROM transactions"
        " WHERE customer_id = ? GROUP BY dow ORDER BY visits DESC", (cid,)).fetchall()
    purchases = transaction_dicts(db, db.execute(
        TRANSACTION_QUERY + " WHERE t.customer_id = ? ORDER BY t.created_at DESC, t.id DESC LIMIT 50", (cid,)).fetchall())
    ledger = db.execute(
        "SELECT * FROM loyalty_points WHERE customer_id = ? ORDER BY created_at DESC, id DESC LIMIT 50", (cid,)).fetchall()
    day_names = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]
    return jsonify(
        customer=customer,
        favourites=[dict(r) for r in favourites],
        categories=[dict(r) for r in categories],
        favourite_day=day_names[days[0]["dow"]] if days else None,
        purchases=purchases,
        ledger=[dict(r) for r in ledger],
    )


@app.post("/api/customers/<int:cid>/bonus")
def award_bonus(cid):
    data = request.get_json(silent=True) or {}
    try:
        points = int(data["points"])
    except (KeyError, TypeError, ValueError):
        return jsonify(error="Enter a valid number of points."), 400
    if points <= 0 or points > 10000:
        return jsonify(error="Bonus must be between 1 and 10,000 points."), 400
    reason = str(data.get("reason") or "Loyalty bonus").strip()[:200]
    db = get_db()
    if db.execute("SELECT 1 FROM customers WHERE id = ?", (cid,)).fetchone() is None:
        return jsonify(error="Customer not found."), 404
    db.execute("INSERT INTO loyalty_points (customer_id, points, type, reason) VALUES (?, ?, 'bonus', ?)",
               (cid, points, reason))
    db.execute("UPDATE customers SET points = points + ? WHERE id = ?", (points, cid))
    db.commit()
    return jsonify(fetch_customer(db, cid))


# ---------------- Dashboard ----------------
@app.get("/api/dashboard")
def dashboard():
    db = get_db()
    total_products = db.execute("SELECT COUNT(*) FROM products WHERE active").fetchone()[0]
    today = db.execute(
        "SELECT COALESCE(SUM(total), 0) AS revenue, COUNT(*) AS count, COALESCE(SUM(items_count), 0) AS items"
        " FROM transactions WHERE left(created_at, 10) = left(local_now(), 10)"
    ).fetchone()
    inv = db.execute(
        "SELECT COALESCE(SUM(quantity * selling_price), 0) AS retail_value,"
        " COALESCE(SUM(quantity), 0) AS units FROM products WHERE active"
    ).fetchone()
    recent = transaction_dicts(db, db.execute(
        TRANSACTION_QUERY + " ORDER BY t.created_at DESC, t.id DESC LIMIT 5").fetchall())
    all_time = db.execute(
        "SELECT COUNT(*) AS count, COALESCE(SUM(items_count), 0) AS items, COALESCE(SUM(total), 0) AS revenue"
        " FROM transactions"
    ).fetchone()
    top = db.execute(
        "SELECT p.id, p.name, p.unit, SUM(s.quantity) AS units_sold, COUNT(DISTINCT s.transaction_id) AS sales_count, SUM(s.total) AS revenue"
        " FROM sales s JOIN products p ON p.id = s.product_id GROUP BY p.id ORDER BY units_sold DESC LIMIT 5"
    ).fetchall()
    low = low_stock_products(db)
    customers = all_customers(db)
    sent_today = db.execute("SELECT COUNT(*) AS count, COALESCE(SUM(amount), 0) AS amount FROM money_sent"
                            " WHERE sent_on = left(local_now(), 10)").fetchone()
    return jsonify(
        money_sent_today=dict(sent_today),
        boss_due=handover.amount_due(db),
        total_customers=len(customers),
        at_risk_customers=sum(1 for c in customers if c["status"] == "At risk"),
        points_outstanding=sum(c["points"] for c in customers),
        top_customers=[
            {k: c[k] for k in ("id", "name", "tier", "visits", "total_spent", "points", "status")}
            for c in customers[:5]
        ],
        total_sales_count=all_time["count"],
        total_items_sold=all_time["items"],
        total_revenue=all_time["revenue"],
        top_sellers=[dict(r) for r in top],
        total_products=total_products,
        today_sales=today["revenue"],
        today_transactions=today["count"],
        today_items=today["items"],
        inventory_value=inv["retail_value"],  # at selling price (buying prices are not shown)
        inventory_units=inv["units"],
        low_stock_count=len(low),
        low_stock=low,
        recent_sales=recent,
    )


# ---------------- Shop overview (owner and staff) ----------------
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


@app.get("/api/overview")
def overview():
    """What was sold in a period (default: today) and what is in stock now (valued at selling price)."""
    db = get_db()
    today = db.execute("SELECT left(local_now(), 10)").fetchone()[0]
    start = request.args.get("from") or today
    end = request.args.get("to") or start
    if not DATE_RE.fullmatch(start) or not DATE_RE.fullmatch(end) or end < start:
        return jsonify(error="Choose a valid date range."), 400
    period = "left(created_at, 10) BETWEEN ? AND ?"
    k = db.execute(
        "SELECT COUNT(*) AS count, COALESCE(SUM(items_count), 0) AS items, COALESCE(SUM(total), 0) AS revenue,"
        " COALESCE(SUM(subtotal + price_edits), 0) AS marked,"
        " COALESCE(SUM(price_cut + price_edits), 0) AS price_cuts,"
        f" COALESCE(SUM(discount), 0) AS points_discounts FROM transactions WHERE {period}", (start, end)).fetchone()
    by_payment = db.execute(
        f"SELECT payment_method AS method, COUNT(*) AS count, SUM(total) AS amount FROM transactions WHERE {period}"
        " GROUP BY payment_method ORDER BY amount DESC", (start, end)).fetchall()
    by_staff = db.execute(
        "SELECT COALESCE(u.name, 'Unknown') AS name, COUNT(*) AS count, SUM(t.total) AS amount FROM transactions t"
        f" LEFT JOIN users u ON u.id = t.user_id WHERE left(t.created_at, 10) BETWEEN ? AND ?"
        " GROUP BY u.name ORDER BY amount DESC", (start, end)).fetchall()
    sold = db.execute(
        "SELECT p.id, p.name, p.category, p.unit, SUM(s.quantity) AS quantity, SUM(s.total) AS amount, p.quantity AS stock_left"
        " FROM sales s JOIN products p ON p.id = s.product_id WHERE left(s.created_at, 10) BETWEEN ? AND ?"
        " GROUP BY p.id ORDER BY amount DESC, p.name", (start, end)).fetchall()
    stock = db.execute(
        "SELECT id, name, category, unit, quantity, selling_price, quantity * selling_price AS value,"
        " quantity <= reorder_level AS low FROM products WHERE active ORDER BY name").fetchall()
    st = db.execute(
        "SELECT COUNT(*) AS products, COALESCE(SUM(quantity), 0) AS units,"
        " COALESCE(SUM(quantity * selling_price), 0) AS retail_value,"
        " COALESCE(SUM(CASE WHEN quantity = 0 THEN 1 ELSE 0 END), 0) AS out_of_stock,"
        " COALESCE(SUM(CASE WHEN quantity <= reorder_level THEN 1 ELSE 0 END), 0) AS low FROM products WHERE active").fetchone()
    return jsonify(
        period={"from": start, "to": end, "today": today},
        boss_due=handover.amount_due(db),
        sales={**dict(k), "by_payment": [dict(r) for r in by_payment], "by_staff": [dict(r) for r in by_staff]},
        sold_items=[dict(r) for r in sold],
        stock={**dict(st), "items": [dict(r) for r in stock]},
    )


# ---------------- AI Assistant ----------------
# The assistant answers whatever the owner asks about the shop (sales, stock, prices, customers, debts, staff),
# not only restocking. Every question gets a fresh snapshot of the shop's data. With ANTHROPIC_API_KEY set, Claude
# answers from that snapshot; without it, a rule-based helper answers the common kinds of question.
def _period_sales(db, since_sql, until_sql=None):
    where = "created_at >= " + since_sql + (" AND created_at < " + until_sql if until_sql else "")
    row = db.execute(f"SELECT COUNT(*) AS n, COALESCE(SUM(total), 0) AS revenue, COALESCE(SUM(items_count), 0) AS items,"
                     f" COALESCE(SUM(discount), 0) AS discount FROM transactions WHERE {where}").fetchone()
    return dict(row)


def gather_shop_data(db):
    """Everything the assistant may need, as plain Python data (no buying prices / profit: those are hidden)."""
    products = [dict(r) for r in db.execute(
        "SELECT p.id, p.name, p.category, p.unit, p.quantity, p.reorder_level, p.selling_price,"
        " COALESCE(s7.qty, 0) AS sold_7d, COALESCE(s30.qty, 0) AS sold_30d, COALESCE(s30.rev, 0) AS revenue_30d,"
        " COALESCE(sa.qty, 0) AS sold_all, sa.last_sold"
        " FROM products p"
        " LEFT JOIN (SELECT product_id, SUM(quantity) AS qty FROM sales WHERE created_at >= local_now('-7 days')"
        "            GROUP BY product_id) s7 ON s7.product_id = p.id"
        " LEFT JOIN (SELECT product_id, SUM(quantity) AS qty, SUM(total) AS rev FROM sales"
        "            WHERE created_at >= local_now('-30 days') GROUP BY product_id) s30 ON s30.product_id = p.id"
        " LEFT JOIN (SELECT product_id, SUM(quantity) AS qty, MAX(created_at) AS last_sold FROM sales"
        "            GROUP BY product_id) sa ON sa.product_id = p.id"
        " WHERE p.active ORDER BY p.name").fetchall()]
    today = "LEFT(local_now(), 10)"
    periods = {
        "today": _period_sales(db, today),
        "yesterday": _period_sales(db, "LEFT(local_now('-1 days'), 10)", today),
        "last_7_days": _period_sales(db, "local_now('-7 days')"),
        "last_30_days": _period_sales(db, "local_now('-30 days')"),
        "this_month": _period_sales(db, "LEFT(local_now(), 7)"),
        "all_time": _period_sales(db, "''"),
    }
    daily = [dict(r) for r in db.execute(
        "SELECT LEFT(created_at, 10) AS day, COUNT(*) AS sales, SUM(total) AS revenue FROM transactions"
        " WHERE created_at >= local_now('-14 days') GROUP BY 1 ORDER BY 1").fetchall()]
    payments = [dict(r) for r in db.execute(
        "SELECT payment_method, COUNT(*) AS sales, SUM(total) AS revenue FROM transactions"
        " WHERE created_at >= local_now('-30 days') GROUP BY 1 ORDER BY 3 DESC").fetchall()]
    staff = [dict(r) for r in db.execute(
        "SELECT COALESCE(u.name, 'Unknown') AS staff, COUNT(*) AS sales, SUM(t.total) AS revenue FROM transactions t"
        " LEFT JOIN users u ON u.id = t.user_id WHERE t.created_at >= local_now('-30 days') GROUP BY 1 ORDER BY 3 DESC"
    ).fetchall()]
    recent = [dict(r) for r in db.execute(
        "SELECT t.id, t.created_at, t.total, t.items_count, t.payment_method, c.name AS customer, u.name AS served_by,"
        " (SELECT STRING_AGG(CASE WHEN p.unit = 'metre' THEN s.quantity || ' m ' ELSE s.quantity || 'x ' END || p.name, ', ') FROM sales s JOIN products p ON p.id = s.product_id"
        "  WHERE s.transaction_id = t.id) AS items"
        " FROM transactions t LEFT JOIN customers c ON c.id = t.customer_id LEFT JOIN users u ON u.id = t.user_id"
        " ORDER BY t.created_at DESC LIMIT 25").fetchall()]
    customers = all_customers(db)
    debts = [dict(r) for r in db.execute(
        "SELECT kind, name, phone, balance, due_date, note FROM debts WHERE balance > 0 ORDER BY kind, balance DESC"
    ).fetchall()]
    now = db.execute("SELECT local_now()").fetchone()[0]
    return {"now": now, "products": products, "periods": periods, "daily": daily, "payments": payments,
            "staff": staff, "recent": recent, "customers": customers, "debts": debts}


def shop_data_text(d):
    """The snapshot as compact text for Claude."""
    out = [f"Current date and time: {d['now']} (Kenya time)", ""]
    out.append("## Sales totals (KSh, completed sales)")
    for name, p in d["periods"].items():
        out.append(f"- {name}: {p['n']} sales, KSh {p['revenue']:,.0f}, {p['items']} items, discounts KSh {p['discount']:,.0f}")
    out += ["", "## Daily sales, last 14 days (days with no sales are left out)"]
    out += [f"- {r['day']}: {r['sales']} sales, KSh {r['revenue']:,.0f}" for r in d["daily"]] or ["- none"]
    out += ["", "## Payment methods, last 30 days"]
    out += [f"- {r['payment_method']}: {r['sales']} sales, KSh {r['revenue']:,.0f}" for r in d["payments"]] or ["- none"]
    out += ["", "## Sales by staff member, last 30 days"]
    out += [f"- {r['staff']}: {r['sales']} sales, KSh {r['revenue']:,.0f}" for r in d["staff"]] or ["- none"]
    out += ["", "## Most recent sales (newest first)"]
    out += [f"- #{r['id']} {r['created_at']}: KSh {r['total']:,.0f} ({r['payment_method']}) - {r['items'] or '?'}"
            f" - customer: {r['customer'] or 'walk-in'} - served by: {r['served_by'] or 'unknown'}"
            for r in d["recent"]] or ["- none"]
    out += ["", "## Products",
            "Products sold per metre (wire, gas pipe) have prices per metre and all their quantities in metres.",
            "name | sold_per | category | in_stock | reorder_level | selling_price_KSh | sold_7d | sold_30d"
            " | revenue_30d_KSh | sold_all_time | last_sold | status"]
    for p in d["products"]:
        status = "OUT OF STOCK" if p["quantity"] == 0 else "LOW" if p["quantity"] <= p["reorder_level"] else "ok"
        out.append(f"{p['name']} | {p['unit']} | {p['category']} | {p['quantity']} | {p['reorder_level']} | {p['selling_price']:,.0f}"
                   f" | {p['sold_7d']} | {p['sold_30d']} | {p['revenue_30d']:,.0f} | {p['sold_all']}"
                   f" | {p['last_sold'] or 'never'} | {status}")
    out += ["", "## Loyalty customers",
            "name | phone | tier | points | total_spent_KSh | visits | visits_30d | days_since_last_visit | status"]
    out += [f"{c['name']} | {c['phone']} | {c['tier']} | {c['points']} | {c['total_spent']:,.0f} | {c['visits']}"
            f" | {c['visits_30d']} | {c['days_since_visit'] if c['days_since_visit'] is not None else '-'} | {c['status']}"
            for c in d["customers"]] or ["(no loyalty customers yet)"]
    out += ["", "## Debts (debtor = owes the shop, creditor = the shop owes them)"]
    out += [f"- {r['kind']}: {r['name']} ({r['phone'] or 'no phone'}) KSh {r['balance']:,.0f}"
            f"{', due ' + r['due_date'] if r['due_date'] else ''}{', note: ' + r['note'] if r['note'] else ''}"
            for r in d["debts"]] or ["- none outstanding"]
    return "\n".join(out)


ASSISTANT_SYSTEM = """You are the assistant built into the shop system of NyamsComm Electronics, an electronics dealer in Kenya \
(phones, laptops, TVs, audio, accessories). You talk to the shop owner.

How to answer:
- Answer exactly the question that was asked, and put the answer in the first sentence. Do not change the subject.
- Only talk about restocking when the question is about restocking or stock levels, or when it is directly needed to \
answer. A question about sales, prices, customers, debts or staff gets an answer about that, not a restock list.
- Facts about this shop must come from the shop data you are given. Never make up products, numbers, names or dates. \
If the data does not contain what is needed, say so plainly in one sentence and give the closest thing the data does show.
- Work out totals, counts and averages carefully from the data, and give the figures you used when it helps.
- Match products by meaning, not exact spelling (e.g. "iphone 13" matches "Apple iPhone 13 128GB"). If several \
products could match, list them.
- Buying prices, costs, profit and margins are not available to you. If asked, say that and offer what you can \
(for example revenue at selling price).
- General business questions (pricing ideas, marketing, how to handle a slow product) may be answered with general \
knowledge, made specific to this shop and its data.
- Money is in Kenyan Shillings, written like KSh 12,500.
- Keep it short: one or two sentences for a simple question, short bullet points for lists. Use **bold** for product \
and customer names. No headings, no tables."""


def _clean_history(history):
    """Last few chat turns from the browser, shaped into valid alternating user/assistant messages."""
    msgs = []
    for m in (history if isinstance(history, list) else [])[-12:]:
        role, text = (m or {}).get("role"), str((m or {}).get("text") or "").strip()[:4000]
        if role not in ("user", "assistant") or not text:
            continue
        if msgs and msgs[-1]["role"] == role:
            msgs[-1]["content"] += "\n\n" + text
        else:
            msgs.append({"role": role, "content": text})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    while msgs and msgs[-1]["role"] != "assistant":  # the new question is appended after the history
        msgs.pop()
    return msgs


# Models that accept the server-side refusal fallback (re-runs a declined request on another model)
FALLBACK_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2")


def ask_claude(api_key, data, question, history):
    import anthropic

    client = anthropic.Anthropic(api_key=api_key, timeout=90.0, max_retries=1)
    params = dict(
        model=ANTHROPIC_MODEL,
        max_tokens=8000,
        system=[{"type": "text", "text": ASSISTANT_SYSTEM},
                {"type": "text", "text": "# Shop data (live snapshot)\n\n" + shop_data_text(data)}],
        messages=_clean_history(history) + [{"role": "user", "content": question}],
        output_config={"effort": "medium"},
    )
    if ANTHROPIC_MODEL in FALLBACK_MODELS:
        response = client.beta.messages.create(**params, betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    else:
        response = client.messages.create(**params)
    if response.stop_reason == "refusal":
        raise ValueError("Claude declined to answer")
    text = "".join(b.text for b in response.content if b.type == "text").strip()
    if not text:
        raise ValueError("empty answer")
    return text


# ---- rule-based answers (no API key, or the AI service failed) ----
def _ksh(n):
    return f"KSh {n:,.0f}"


def _words(text):
    return set(re.findall(r"[a-z0-9]+", text.lower()))


STOP_WORDS = {"the", "a", "an", "of", "is", "are", "how", "many", "much", "do", "i", "we", "have", "what", "which",
              "price", "stock", "in", "for", "my", "me", "left", "there", "any", "does", "it", "cost", "sell", "sold",
              "and", "to", "on", "at", "this", "that", "with", "today", "week", "month", "show", "tell", "about", "us"}


def _match_products(question, products):
    """Products whose name shares the most meaningful words with the question."""
    q = _words(question) - STOP_WORDS
    if not q:
        return [], False
    scored = []
    for p in products:
        name = _words(p["name"]) | _words(p["category"])
        hits = len(q & name)
        if hits:
            scored.append((hits, p))
    if not scored:
        return [], False
    best = max(h for h, _ in scored)
    return [p for h, p in scored if h == best][:8], best == len(q)  # exact: every word of the question matched


def _q(n, p):
    """12 -> '12 m' for products sold per metre."""
    return f"{n:,} m" if p.get("unit") == "metre" else f"{n:,}"


def _product_line(p):
    status = "out of stock" if p["quantity"] == 0 else f"{_q(p['quantity'], p)} in stock" + (
        " (low)" if p["quantity"] <= p["reorder_level"] else "")
    per = " per metre" if p.get("unit") == "metre" else ""
    return (f"- **{p['name']}**: {status}, selling at {_ksh(p['selling_price'])}{per}. "
            f"Sold {_q(p['sold_7d'], p)} in the last 7 days, {_q(p['sold_30d'], p)} in the last 30 days.")


def _restock_answer(products):
    low = [p for p in products if p["quantity"] <= p["reorder_level"]]
    if not low:
        return "All products are above their reorder levels. Nothing needs restocking right now."
    lines = [f"**{len(low)} products need restocking:**"]
    for p in sorted(low, key=lambda p: p["quantity"] / max(p["reorder_level"], 1))[:25]:
        order = max(max(p["reorder_level"] * 2, p["sold_7d"] * 2) - p["quantity"], 1)
        lines.append(f"- **{p['name']}**: {_q(p['quantity'], p)} left (reorder at {_q(p['reorder_level'], p)})."
                     f" Order about **{_q(order, p)}**.")
    if len(low) > 25:
        lines.append(f"- …and {len(low) - 25} more (see the Restocking page).")
    return "\n".join(lines)


def rule_based_answer(data, question):
    q = question.lower()
    w = _words(q)
    products, periods = data["products"], data["periods"]

    def has(*keys):
        return any((k in w) if " " not in k else (k in q) for k in keys)

    if has("debt", "debts", "debtor", "debtors", "creditor", "creditors", "owe", "owes", "owed", "deni"):
        if not data["debts"]:
            return "There are no outstanding debts: nobody owes the shop and the shop owes nobody."
        owed_to = [r for r in data["debts"] if r["kind"] == "debtor"]
        owing = [r for r in data["debts"] if r["kind"] == "creditor"]
        lines = []
        if owed_to:
            lines.append(f"**People owe the shop {_ksh(sum(r['balance'] for r in owed_to))}:**")
            lines += [f"- **{r['name']}**: {_ksh(r['balance'])}{', due ' + r['due_date'] if r['due_date'] else ''}"
                      for r in owed_to]
        if owing:
            lines.append(f"**The shop owes {_ksh(sum(r['balance'] for r in owing))}:**")
            lines += [f"- **{r['name']}**: {_ksh(r['balance'])}{', due ' + r['due_date'] if r['due_date'] else ''}"
                      for r in owing]
        return "\n".join(lines)

    if has("customer", "customers", "reward", "loyal", "loyalty", "win back", "points", "regulars"):
        cs = data["customers"]
        if not cs:
            return "There are no loyalty customers recorded yet. Add a customer's phone number at the till to start."
        top = cs[:5]
        risk = [c for c in cs if c["status"] == "At risk"][:5]
        lines = [f"You have **{len(cs)} loyalty customers**. Top spenders (worth rewarding):"]
        lines += [f"- **{c['name']}**: {_ksh(c['total_spent'])} spent, {c['tier']}, {c['points']} points" for c in top]
        if risk:
            lines.append("Not seen for a while (worth winning back):")
            lines += [f"- **{c['name']}**: last visit {c['days_since_visit']} days ago" for c in risk]
        return "\n".join(lines)

    if has("staff", "employee", "employees", "worker", "workers", "cashier") and data["staff"]:
        return "**Sales by staff, last 30 days:**\n" + "\n".join(
            f"- **{r['staff']}**: {r['sales']} sales, {_ksh(r['revenue'])}" for r in data["staff"])

    if has("out of stock", "finished", "zero stock", "run out", "ran out"):
        out = [p for p in products if p["quantity"] == 0]
        if not out:
            return "Nothing is out of stock right now."
        return f"**{len(out)} products are out of stock:**\n" + "\n".join(f"- **{p['name']}**" for p in out[:30])

    if has("restock", "reorder", "low", "order", "buy", "running low", "replenish"):
        return _restock_answer(products)

    if has("slow", "slowest", "not selling", "dead", "stuck", "worst"):
        idle = [p for p in products if p["sold_30d"] == 0 and p["quantity"] > 0]
        idle.sort(key=lambda p: -p["quantity"] * p["selling_price"])
        if not idle:
            return "Every product in stock has sold at least once in the last 30 days."
        return (f"**{len(idle)} products in stock have not sold in the last 30 days.** "
                "These hold the most money (stock × selling price):\n" + "\n".join(
                    f"- **{p['name']}**: {_q(p['quantity'], p)} in stock, {_ksh(p['quantity'] * p['selling_price'])}"
                    for p in idle[:10]))

    if has("fast", "fastest", "best", "top", "popular", "most", "selling", "seller", "sellers", "moving"):
        week = has("week", "7")
        key = "sold_7d" if week else "sold_30d"
        top = sorted([p for p in products if p[key] > 0], key=lambda p: (-p[key], p["name"]))[:10]
        label = "last 7 days" if week else "last 30 days"
        if not top:
            return f"No products have sold in the {label}."
        return f"**Best sellers, {label} (units sold):**\n" + "\n".join(
            f"- **{p['name']}**: {_q(p[key], p)} sold" + (f", {_ksh(p['revenue_30d'])} revenue" if not week else "")
            for p in top)

    if has("value", "worth", "total stock", "how many products", "inventory"):
        units = sum(p["quantity"] for p in products)
        value = sum(p["quantity"] * p["selling_price"] for p in products)
        return (f"You have **{len(products)} products** and **{units:,} units** in stock, worth **{_ksh(value)}** at "
                "selling price. (Buying prices are hidden, so I can't give the value at cost.)")

    period = ("today" if has("today", "leo") else "yesterday" if has("yesterday", "jana") else
              "this_month" if has("month") else "last_7_days" if has("week", "weekly", "7") else
              "all_time" if has("all time", "ever", "total") else None)
    if period or has("sales", "sale", "revenue", "made", "make", "earn", "earned", "income", "money", "sold", "sell"):
        matched = _match_products(question, products)[0] if not period else []
        if matched and len(matched) <= 3 and has("sold", "sell", "sales"):
            return "\n".join(_product_line(p) for p in matched)
        p = periods[period or "today"]
        label = {"today": "Today", "yesterday": "Yesterday", "this_month": "This month",
                 "last_7_days": "In the last 7 days", "all_time": "In total"}[period or "today"]
        if not p["n"]:
            return f"{label} there have been no sales."
        return (f"{label} you made **{p['n']} sales** worth **{_ksh(p['revenue'])}** ({p['items']} items"
                f"{', ' + _ksh(p['discount']) + ' in discounts' if p['discount'] else ''}).")

    matched, exact = _match_products(question, products)
    if matched:
        lines = [_product_line(p) for p in matched]
        return "\n".join(lines if exact else ["I couldn't find an exact match. The closest products are:"] + lines)

    return ("I can answer questions about sales (today, this week, this month), best and slow sellers, a product's "
            "stock or price, out-of-stock and low-stock items, stock value, customers, debts and staff sales. "
            "Try asking one of those, e.g. *How much did I sell today?* or *How many iPhone 13 do I have?*")


@app.post("/api/assistant")
def assistant():
    body = request.get_json(silent=True) or {}
    question = str(body.get("question") or "").strip()[:1000]
    if not question:
        return jsonify(error="Type a question."), 400
    data = gather_shop_data(get_db())
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return jsonify(answer=rule_based_answer(data, question), source="rules",
                       note="Basic answers only. Set ANTHROPIC_API_KEY in backend/.env for full AI answers.")
    try:
        return jsonify(answer=ask_claude(api_key, data, question, body.get("history")), source="claude")
    except Exception as exc:  # no internet, bad key, rate limit, refusal...
        app.logger.warning("Claude API failed: %s", str(exc)[:300])
        return jsonify(answer=rule_based_answer(data, question), source="rules",
                       note="AI service unavailable, showing a basic answer.")


@app.get("/api/health")
def health():
    return jsonify(status="ok", ai_enabled=bool(os.getenv("ANTHROPIC_API_KEY", "").strip()))


init_db()
reports.all_customers = all_customers
if os.getenv("RUN_SCHEDULER") == "1":  # set in docker-compose.yml (gunicorn runs a single worker)
    import logging

    logging.basicConfig(level=logging.INFO)
    automation.start_scheduler()
    sms.start_summary_timer()

if __name__ == "__main__":
    import logging

    logging.basicConfig(level=logging.INFO)
    # With the debug reloader, only the child process (WERKZEUG_RUN_MAIN) should run background jobs
    if os.environ.get("WERKZEUG_RUN_MAIN") == "true":
        automation.start_scheduler()
        sms.start_summary_timer()
    app.run(host="127.0.0.1", port=5000, debug=True)
