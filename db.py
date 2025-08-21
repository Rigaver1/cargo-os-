
from __future__ import annotations

import sqlite3, os, time
from typing import Iterable, Dict, Any, Optional
from contextlib import contextmanager

DB_PATH = os.path.join(os.path.dirname(__file__), "catalog.db")

@contextmanager
def get_conn(db_path: str = DB_PATH):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()

def create_schema(conn: sqlite3.Connection):
    cur = conn.cursor()
    cur.executescript("""
    PRAGMA foreign_keys = ON;

    CREATE TABLE IF NOT EXISTS products (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        url TEXT UNIQUE,
        title TEXT,
        category TEXT,
        main_image TEXT,
        price_min REAL,
        price_max REAL,
        moq INTEGER,
        ship_from TEXT,
        weight_kg REAL,
        volume_m3 REAL,
        length_cm REAL,
        width_cm REAL,
        height_cm REAL,
        created_at INTEGER
    );

    CREATE TABLE IF NOT EXISTS suppliers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
        name TEXT,
        url TEXT,
        level TEXT,
        years INTEGER,
        verified INTEGER,
        rating REAL,
        address TEXT,
        business_type TEXT,
        phone TEXT,
        mobile TEXT,
        fax TEXT,
        contact TEXT,
        contact_person TEXT,
        recent_transactions INTEGER
    );

    CREATE TABLE IF NOT EXISTS images (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
        url TEXT
    );

    CREATE TABLE IF NOT EXISTS price_tiers (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
        min_qty INTEGER,
        price REAL
    );

    CREATE TABLE IF NOT EXISTS variations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
        sku TEXT,
        color TEXT,
        size TEXT,
        image TEXT,
        price REAL,
        stock INTEGER
    );

    CREATE TABLE IF NOT EXISTS specs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        product_id INTEGER REFERENCES products(id) ON DELETE CASCADE,
        key TEXT,
        value TEXT
    );
    """)

def _now() -> int:
    return int(time.time())

# --- Upsert product tree ---
def upsert_product(conn: sqlite3.Connection, data) -> int:
    """Сохраняет ProductData и зависимые сущности. Возвращает product_id."""
    create_schema(conn)
    cur = conn.cursor()

    # products
    cur.execute("SELECT id FROM products WHERE url = ?", (data.product_url or "",))
    row = cur.fetchone()
    if row:
        product_id = row["id"]
        cur.execute("""UPDATE products
                       SET title=?, category=?, main_image=?, price_min=?, price_max=?, moq=?, ship_from=?,
                           weight_kg=?, volume_m3=?, length_cm=?, width_cm=?, height_cm=?, created_at=?
                       WHERE id=?""",
                    (data.title, data.category_path, data.main_image,
                     data.price_min_cny, data.price_max_cny, data.moq, data.ship_from,
                     getattr(getattr(data, "packaging", None), "unit_weight_kg", None),
                     getattr(getattr(data, "packaging", None), "unit_volume_m3", None),
                     getattr(getattr(data, "packaging", None), "unit_length_cm", None),
                     getattr(getattr(data, "packaging", None), "unit_width_cm", None),
                     getattr(getattr(data, "packaging", None), "unit_height_cm", None),
                     _now(), product_id))
        # очистить зависимые
        for tbl in ("images", "price_tiers", "variations", "specs", "suppliers"):
            cur.execute(f"DELETE FROM {tbl} WHERE product_id=?", (product_id,))
    else:
        cur.execute("""INSERT INTO products
            (url,title,category,main_image,price_min,price_max,moq,ship_from,weight_kg,volume_m3,length_cm,width_cm,height_cm,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (data.product_url or "", data.title, data.category_path, data.main_image,
             data.price_min_cny, data.price_max_cny, data.moq, data.ship_from,
             getattr(getattr(data, "packaging", None), "unit_weight_kg", None),
             getattr(getattr(data, "packaging", None), "unit_volume_m3", None),
             getattr(getattr(data, "packaging", None), "unit_length_cm", None),
             getattr(getattr(data, "packaging", None), "unit_width_cm", None),
             getattr(getattr(data, "packaging", None), "unit_height_cm", None),
             _now()))
        product_id = cur.lastrowid

    # images
    for url in (data.gallery or []):
        cur.execute("INSERT INTO images(product_id,url) VALUES (?,?)", (product_id, url))

    # price tiers
    for t in (data.price_tiers or []):
        cur.execute("INSERT INTO price_tiers(product_id,min_qty,price) VALUES(?,?,?)",
                    (product_id, getattr(t, "min_qty", None), getattr(t, "price_cny", None)))

    # variations
    for v in (data.variations or []):
        color = (v.options.get("Цвет") or v.options.get("颜色") or None) if getattr(v, "options", None) else None
        size  = (v.options.get("Размер") or v.options.get("尺码") or v.options.get("尺寸") or None) if getattr(v, "options", None) else None
        cur.execute("INSERT INTO variations(product_id,sku,color,size,image,price,stock) VALUES(?,?,?,?,?,?,?)",
                    (product_id, getattr(v, "sku", None), color, size, getattr(v, "image", None),
                     getattr(v, "price_cny", None), getattr(v, "stock", None)))

    # specs
    for k, val in (data.specs or {}).items():
        cur.execute("INSERT INTO specs(product_id,key,value) VALUES(?,?,?)",(product_id, k, val))

    # supplier (один, если есть)
    s = getattr(data, "supplier", None)
    if s:
        cur.execute("""INSERT INTO suppliers(
            product_id,name,url,level,years,verified,rating,address,business_type,phone,mobile,fax,contact,contact_person,recent_transactions
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (product_id, getattr(s,"name",None), getattr(s,"url",None), getattr(s,"level",None),
         getattr(s,"years",None), 1 if getattr(s,"verified",None) else 0,
         getattr(s,"rating",None), getattr(s,"address",None), getattr(s,"business_type",None),
         getattr(s,"phone",None), getattr(s,"mobile",None), getattr(s,"fax",None),
         getattr(s,"contact",None), getattr(s,"contact_person",None), getattr(s,"recent_transactions",None)))

    return product_id

def list_products(conn: sqlite3.Connection):
    return conn.execute("""SELECT id, url, title, category, moq, price_min, price_max, ship_from, created_at
                           FROM products ORDER BY id DESC""").fetchall()

def update_product_fields(conn: sqlite3.Connection, product_id: int, **fields):
    if not fields: return
    cols = ", ".join([f"{k}=?" for k in fields.keys()])
    vals = list(fields.values()) + [product_id]
    conn.execute(f"UPDATE products SET {cols} WHERE id=?", vals)

def delete_product(conn: sqlite3.Connection, product_id: int):
    conn.execute("DELETE FROM products WHERE id=?", (product_id,))
