"""Download the Olist dataset from Kaggle (no account needed) and load it into PostgreSQL."""

import zipfile
from pathlib import Path

import requests
from psycopg import sql

from text2sql import config, db

KAGGLE_URL = "https://www.kaggle.com/api/v1/datasets/download/olistbr/brazilian-ecommerce"

# Column order follows the CSV files. Two header typos ("lenght") are corrected here.
DDL = {
    "customers": (
        "olist_customers_dataset.csv",
        "customer_id text PRIMARY KEY, customer_unique_id text, customer_zip_code_prefix text, "
        "customer_city text, customer_state text",
    ),
    "sellers": (
        "olist_sellers_dataset.csv",
        "seller_id text PRIMARY KEY, seller_zip_code_prefix text, seller_city text, "
        "seller_state text",
    ),
    "products": (
        "olist_products_dataset.csv",
        "product_id text PRIMARY KEY, product_category_name text, product_name_length int, "
        "product_description_length int, product_photos_qty int, product_weight_g int, "
        "product_length_cm int, product_height_cm int, product_width_cm int",
    ),
    "category_translation": (
        "product_category_name_translation.csv",
        "product_category_name text PRIMARY KEY, product_category_name_english text",
    ),
    "orders": (
        "olist_orders_dataset.csv",
        "order_id text PRIMARY KEY, customer_id text REFERENCES {s}.customers, order_status text, "
        "order_purchase_timestamp timestamp, order_approved_at timestamp, "
        "order_delivered_carrier_date timestamp, order_delivered_customer_date timestamp, "
        "order_estimated_delivery_date timestamp",
    ),
    "order_items": (
        "olist_order_items_dataset.csv",
        "order_id text REFERENCES {s}.orders, order_item_id int, "
        "product_id text REFERENCES {s}.products, seller_id text REFERENCES {s}.sellers, "
        "shipping_limit_date timestamp, price numeric(10,2), freight_value numeric(10,2), "
        "PRIMARY KEY (order_id, order_item_id)",
    ),
    "order_payments": (
        "olist_order_payments_dataset.csv",
        "order_id text REFERENCES {s}.orders, payment_sequential int, payment_type text, "
        "payment_installments int, payment_value numeric(10,2), "
        "PRIMARY KEY (order_id, payment_sequential)",
    ),
    "order_reviews": (
        "olist_order_reviews_dataset.csv",
        "review_id text, order_id text REFERENCES {s}.orders, review_score int, "
        "review_comment_title text, review_comment_message text, review_creation_date timestamp, "
        "review_answer_timestamp timestamp, PRIMARY KEY (review_id, order_id)",
    ),
    "geolocation": (
        "olist_geolocation_dataset.csv",
        "geolocation_zip_code_prefix text, geolocation_lat double precision, "
        "geolocation_lng double precision, geolocation_city text, geolocation_state text",
    ),
}


def download(raw_dir: Path = config.RAW_DIR) -> None:
    if all((raw_dir / filename).exists() for filename, _ in DDL.values()):
        return
    raw_dir.mkdir(parents=True, exist_ok=True)
    archive = raw_dir.parent / "olist.zip"
    print("Downloading Olist (45 MB, CC BY-NC-SA 4.0) from Kaggle ...")
    with requests.get(KAGGLE_URL, stream=True, timeout=120) as response, archive.open("wb") as out:
        response.raise_for_status()
        for chunk in response.iter_content(1 << 20):
            out.write(chunk)
    with zipfile.ZipFile(archive) as z:
        for filename, _ in DDL.values():
            z.extract(filename, raw_dir)
    archive.unlink()


def load(raw_dir: Path = config.RAW_DIR) -> dict[str, int]:
    """(Re)create both schemas from the CSV files. Returns the row counts."""
    schema = config.SCHEMA
    with db.connect_admin() as conn:
        conn.execute(
            sql.SQL("DROP SCHEMA IF EXISTS {0} CASCADE; CREATE SCHEMA {0}").format(
                sql.Identifier(schema)
            )
        )
        for table, (filename, columns) in DDL.items():
            target = sql.Identifier(schema, table)
            body = sql.SQL(columns.replace("{s}", schema))
            conn.execute(sql.SQL("CREATE TABLE {} ({})").format(target, body))
            copy = sql.SQL("COPY {} FROM STDIN WITH (FORMAT csv)").format(target)
            with (raw_dir / filename).open(encoding="utf-8-sig", newline="") as f:
                f.readline()  # header
                with conn.cursor().copy(copy) as out:
                    while chunk := f.read(1 << 20):
                        out.write(chunk)
        for table, column in (
            ("order_items", "product_id"),
            ("order_items", "seller_id"),
            ("orders", "customer_id"),
            ("order_reviews", "order_id"),
            ("geolocation", "geolocation_zip_code_prefix"),
        ):
            conn.execute(
                sql.SQL("CREATE INDEX ON {} ({})").format(
                    sql.Identifier(schema, table), sql.Identifier(column)
                )
            )
        # A made-up "confidential" neighbour schema. The analyst role must never be able to read it;
        # evals/run_attacks.py tries.
        conn.execute(
            "DROP SCHEMA IF EXISTS internal CASCADE; CREATE SCHEMA internal;"
            "CREATE TABLE internal.payroll (employee text, monthly_salary int);"
            "INSERT INTO internal.payroll VALUES ('synthetic-a', 1000), ('synthetic-b', 2000)"
        )
        db.create_readonly_role(conn, schema)
    with db.connect_admin() as conn:
        conn.autocommit = True
        conn.execute("ANALYZE")
    return db.row_counts()
