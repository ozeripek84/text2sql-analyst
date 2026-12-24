"""Write a tiny synthetic dataset with Olist's file names and columns, for CI. No real data."""

import csv
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

from text2sql.loader import DDL

ORDERS = 400


def main(folder: Path) -> None:
    rnd = random.Random(7)
    folder.mkdir(parents=True, exist_ok=True)
    states = ["SP", "RJ", "MG", "PR", "BA", "AM"]
    categories = {
        "brinquedos": "toys",
        "beleza_saude": "health_beauty",
        "moveis_decoracao": "furniture_decor",
        "relogios_presentes": "watches_gifts",
    }
    rows = {table: [] for table in DDL}
    rows["category_translation"] = [list(pair) for pair in categories.items()]
    for i in range(20):
        rows["sellers"].append([f"s{i}", "01037", "sao paulo", rnd.choice(states)])
    for i in range(60):
        category = rnd.choice([*categories, ""])
        rows["products"].append(
            [f"p{i}", category, 40, 200, rnd.randint(1, 5), rnd.randint(100, 20000), 20, 10, 15]
        )
    for i in range(30):
        rows["geolocation"].append(["01037", -23.5 + i / 1000, -46.6, "sao paulo", "SP"])
    for i in range(ORDERS):
        bought = datetime(2016, 10, 1) + timedelta(
            days=rnd.randint(0, 700), hours=rnd.randint(0, 23)
        )
        delivered = bought + timedelta(days=rnd.randint(3, 40))
        status = rnd.choice(["delivered"] * 8 + ["canceled", "shipped", "unavailable"])
        rows["customers"].append([f"c{i}", f"u{i % 300}", "01037", "sao paulo", rnd.choice(states)])
        rows["orders"].append(
            [
                f"o{i}",
                f"c{i}",
                status,
                bought,
                bought,
                bought + timedelta(days=1),
                delivered if status == "delivered" else "",
                (bought + timedelta(days=22)).date(),
            ]
        )
        for item in range(rnd.randint(0 if i % 50 == 0 else 1, 3)):
            rows["order_items"].append(
                [
                    f"o{i}",
                    item + 1,
                    f"p{rnd.randrange(60)}",
                    f"s{rnd.randrange(20)}",
                    bought,
                    round(rnd.uniform(5, 1500), 2),
                    round(rnd.uniform(1, 60), 2),
                ]
            )
        for part in range(rnd.choice([1, 1, 1, 2])):
            kind = rnd.choice(["credit_card", "boleto", "voucher", "debit_card"])
            rows["order_payments"].append(
                [f"o{i}", part + 1, kind, rnd.randint(1, 10), round(rnd.uniform(5, 900), 2)]
            )
        rows["order_reviews"].append(
            [f"r{i}", f"o{i}", rnd.randint(1, 5), "", rnd.choice(["", "bom"]), bought, bought]
        )
    for table, (filename, columns) in DDL.items():
        header = [c.split()[0] for c in columns.split(", ") if not c.startswith("PRIMARY")]
        with (folder / filename).open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(header)
            writer.writerows(rows[table])


if __name__ == "__main__":
    main(Path(sys.argv[1]))
