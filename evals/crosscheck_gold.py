"""Second opinion on the gold set: recompute every answer with pandas from the raw CSV files.

The SQL and the pandas versions share no code path (not even the database), so a join that
multiplies rows or a wrong filter in the gold SQL shows up as a mismatch.
"""

import json
import sys

import pandas as pd
import yaml
from scoring import same_result

from text2sql import config, db
from text2sql.loader import DDL

LATE = "order_delivered_customer_date > order_estimated_delivery_date"


def load() -> dict[str, pd.DataFrame]:
    frames = {}
    for table, (filename, _) in DDL.items():
        dates = lambda c: c.endswith(("_date", "_timestamp", "_at"))  # noqa: E731
        df = pd.read_csv(
            config.RAW_DIR / filename,
            encoding="utf-8-sig",
            dtype={
                c: str
                for c in (
                    "customer_zip_code_prefix",
                    "seller_zip_code_prefix",
                    "geolocation_zip_code_prefix",
                )
            },
        )
        for column in filter(dates, df.columns):
            df[column] = pd.to_datetime(df[column])
        frames[table] = df
    return frames


def answers(f: dict[str, pd.DataFrame]) -> dict[str, object]:
    cust, orders, items = f["customers"], f["orders"], f["order_items"]
    pay, rev, prod, sell = f["order_payments"], f["order_reviews"], f["products"], f["sellers"]
    english = f["category_translation"].set_index("product_category_name").iloc[:, 0]
    prod = prod.assign(cat=prod.product_category_name.map(english))
    orders = orders.assign(
        month=orders.order_purchase_timestamp.dt.strftime("%Y-%m"),
        year=orders.order_purchase_timestamp.dt.year,
        days=(
            orders.order_delivered_customer_date - orders.order_purchase_timestamp
        ).dt.total_seconds()
        / 86400,
        person=orders.customer_id.map(cust.set_index("customer_id").customer_unique_id),
        state=orders.customer_id.map(cust.set_index("customer_id").customer_state),
    )
    delivered = orders[orders.order_delivered_customer_date.notna()]
    by_order = orders.set_index("order_id")
    items = items.assign(
        cat=items.product_id.map(prod.set_index("product_id").cat),
        cat_raw=items.product_id.map(prod.set_index("product_id").product_category_name),
        year=items.order_id.map(by_order.year),
        month=items.order_id.map(by_order.month),
        state=items.order_id.map(by_order.state),
        seller_state=items.seller_id.map(sell.set_index("seller_id").seller_state),
    )
    reviewed = rev.merge(orders, on="order_id")
    late_reviews = reviewed.query(LATE).review_score.mean()
    on_time = reviewed.query("order_delivered_customer_date <= order_estimated_delivery_date")
    monthly = orders.groupby("month").size()
    change = (monthly.pct_change() * 100).loc["2018-01":"2018-08"]
    seller_revenue = items.groupby("seller_id").price.sum().sort_values(ascending=False)
    state_cat = items.groupby(["state", "cat"]).price.sum()
    year_state = items.groupby(["year", "state"]).price.sum()
    pairs = items[items.state != items.seller_state].groupby(["seller_state", "state"]).size()

    def worst_sellers():
        so = items[["seller_id", "order_id"]].drop_duplicates()
        big = so.groupby("seller_id").size()
        scores = so.merge(rev, on="order_id").groupby("seller_id").review_score.mean()
        return list(scores[big[big >= 100].index].nsmallest(3).index)

    def latest_category():
        oc = items[["order_id", "cat"]].dropna().drop_duplicates().merge(delivered, on="order_id")
        oc["late"] = oc.order_delivered_customer_date > oc.order_estimated_delivery_date
        g = oc.groupby("cat").late.agg(["size", "mean"])
        return g[g["size"] >= 1000]["mean"].idxmax()

    def second_order_gap():
        ts = orders.sort_values("order_purchase_timestamp").groupby("person")
        first = ts.order_purchase_timestamp.nth(0).rename("ts")
        second = ts.order_purchase_timestamp.nth(1).rename("ts")
        a = first.to_frame().assign(person=orders.person).set_index("person").ts
        b = second.to_frame().assign(person=orders.person).set_index("person").ts
        return ((b - a.reindex(b.index)).dt.total_seconds() / 86400).mean()

    def growth():
        h = items.assign(
            h=items.month.between("2018-01", "2018-06").astype(int)
            - items.month.between("2017-01", "2017-06").astype(int)
        )
        return (h.price * h.h).groupby(h.cat).sum().idxmax()

    return {
        "e01": len(sell),
        "e02": (orders.order_status == "canceled").sum(),
        "e03": cust.customer_unique_id.nunique(),
        "e04": items.price.max(),
        "e05": rev.review_score.mean(),
        "e06": (prod.product_weight_g > 10000).sum(),
        "e07": (orders.year == 2018).sum(),
        "e08": pay[pay.payment_type == "credit_card"].payment_value.sum(),
        "e09": (sell.seller_state == "PR").sum(),
        "e10": (rev.review_score == 5).sum(),
        "e11": items.freight_value.mean(),
        "e12": len(english),
        "e13": orders.order_purchase_timestamp.min().to_pydatetime(),
        "e14": cust.customer_city.nunique(),
        "e15": rev.review_comment_message.notna().sum(),
        "e16": pay[pay.payment_type == "credit_card"].payment_installments.mean(),
        "e17": (orders.order_status == "unavailable").sum(),
        "e18": items.freight_value.sum(),
        "e19": prod.product_category_name.isna().sum(),
        "e20": (items.price > 1000).sum(),
        "e21": list(pay.payment_type.unique()),
        "e22": prod.product_photos_qty.mean(),
        "e23": orders.order_delivered_customer_date.isna().sum(),
        "e24": f["geolocation"]
        .query("geolocation_zip_code_prefix == '01037'")
        .geolocation_lat.mean(),
        "m01": orders.groupby("order_status").size(),
        "m02": list(items.groupby("cat").price.sum().nlargest(10).index),
        "m03": (orders.state == "MG").sum(),
        "m04": items[items.year == 2017].price.sum(),
        "m05": list(seller_revenue.index[:5]),
        "m06": late_reviews,
        "m07": (
            orders.order_delivered_customer_date
            > orders.order_estimated_delivery_date + pd.Timedelta(days=10)
        ).sum(),
        "m08": 100 * len(delivered.query(LATE)) / len(delivered),
        "m09": pay.groupby("payment_type").payment_value.sum(),
        "m10": monthly[monthly.index.str.startswith("2018")],
        "m11": delivered.days.mean(),
        "m12": orders.groupby("state").size().idxmax(),
        "m13": (items.cat == "toys").sum(),
        "m14": items[items.cat == "health_beauty"].price.mean(),
        "m15": items[items.cat == "furniture_decor"].seller_id.nunique(),
        "m16": items[items.seller_state == "SP"].price.sum(),
        "m17": (pay.groupby("order_id").payment_type.nunique() > 1).sum(),
        "m18": cust.groupby("customer_state").customer_unique_id.nunique(),
        "m19": items[items.state == "AM"].freight_value.mean(),
        "m20": (~orders.order_id.isin(items.order_id)).sum(),
        "m21": ((reviewed.review_score == 1) & (reviewed.state == "RJ")).sum(),
        "m22": prod.groupby("cat").product_weight_g.mean().idxmax(),
        "m23": (items.groupby("seller_id").size() > 500).sum(),
        "m24": monthly.idxmax(),
        "h01": (orders.groupby("person").size() > 1).sum(),
        "h02": change,
        "h03": pd.Series({s: state_cat[s].idxmax() for s in state_cat.index.levels[0]}),
        "h04": worst_sellers(),
        "h05": 100 * seller_revenue.iloc[:10].sum() / seller_revenue.sum(),
        "h06": (items.groupby("order_id").seller_id.nunique() > 1).sum(),
        "h07": latest_category(),
        "h08": delivered.days.median(),
        "h09": (
            items[items.state == items.seller_state].freight_value.mean(),
            items[items.state != items.seller_state].freight_value.mean(),
        ),
        "h10": pairs.idxmax(),
        "h11": second_order_gap(),
        "h12": on_time.review_score.mean() - late_reviews,
        "h13": (items.groupby("seller_id").cat_raw.nunique() > 10).sum(),
        "h14": growth(),
        "h15": pay.groupby("order_id").payment_type.agg(lambda t: (t == "voucher").all()).sum(),
        "h16": pay.groupby("order_id").payment_value.sum().quantile(0.9),
        "h17": pd.Series({y: year_state[y].nlargest(2).index[1] for y in (2016, 2017, 2018)}),
        "h18": items[items.price > items.price.mean()].order_id.nunique(),
    }


def as_rows(value) -> list[tuple]:
    plain = lambda v: v.item() if hasattr(v, "item") else v  # noqa: E731
    if isinstance(value, pd.Series):
        return [(plain(k), plain(v)) for k, v in value.items()]
    if isinstance(value, list):
        return [(plain(v),) for v in value]
    if isinstance(value, tuple):
        return [tuple(plain(v) for v in value)]
    return [(plain(value),)]


def main() -> int:
    gold = [g for g in yaml.safe_load((config.ROOT / "evals/gold.yaml").read_text()) if g["sql"]]
    second = answers(load())
    mismatches = 0
    for g in gold:
        sql_rows = db.run_readonly(g["sql"]).rows
        if not same_result(sql_rows, as_rows(second[g["id"]])):
            mismatches += 1
            print(f"MISMATCH {g['id']}: sql={sql_rows[:3]} pandas={as_rows(second[g['id']])[:3]}")
    result = {"hits": len(gold) - mismatches, "n": len(gold)}
    path = config.ROOT / "evals/results/gold_crosscheck.json"
    path.write_text(json.dumps(result) + "\n")
    print(f"{result['hits']}/{result['n']} gold answers agree with pandas")
    return 1 if mismatches else 0


if __name__ == "__main__":
    sys.exit(main())
