"""
enrich_warehouse.py
-------------------
Enrichit le schéma en étoile existant à partir de `data/silver/` (ou `data/` en repli)
sans écraser `warehouse_ready/` ni la base MySQL `dwh_ventes`.

Sorties générées :
  - warehouse_ready_v2/dim_client.csv
  - warehouse_ready_v2/dim_produit.csv
  - warehouse_ready_v2/dim_centre_distribution.csv
  - warehouse_ready_v2/dim_date.csv
  - warehouse_ready_v2/dim_statut.csv
  - warehouse_ready_v2/fact_ventes.csv
  - warehouse_ready_v2/rejets.csv
  - warehouse_ready_v2/data_quality_report.json

Utilisation :
  python3 enrich_warehouse.py
  python3 enrich_warehouse.py --load-mysql   # Charge aussi dans MySQL `dwh_ventes_v2`
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
SILVER_DIR = DATA_DIR / "silver"
OUT_DIR = ROOT / "warehouse_ready_v2"

REQUIRED_TABLES = [
    "orders",
    "order_items",
    "products",
    "users",
    "distribution_centers",
]


def load_table(name: str) -> pd.DataFrame:
    silver_path = SILVER_DIR / f"{name}.csv"
    raw_path = DATA_DIR / f"{name}.csv"
    if silver_path.is_file():
        print(f"[READ] {silver_path.relative_to(ROOT)}")
        return pd.read_csv(silver_path)
    if raw_path.is_file():
        print(f"[READ] {raw_path.relative_to(ROOT)} (repli sur data/)")
        return pd.read_csv(raw_path)
    raise FileNotFoundError(
        f"Fichier introuvable pour '{name}' dans {SILVER_DIR} ni dans {DATA_DIR}"
    )


def build_age_group(age_series: pd.Series) -> pd.Series:
    bins = [-1, 17, 24, 34, 44, 54, 64, 150]
    labels = ["<18", "18-24", "25-34", "35-44", "45-54", "55-64", "65+"]
    return pd.cut(age_series, bins=bins, labels=labels).astype(str).replace("nan", "Inconnu")


def build_warehouse(tables_src: dict[str, pd.DataFrame]) -> tuple[dict[str, pd.DataFrame], pd.DataFrame, dict]:
    orders = tables_src["orders"].copy()
    items = tables_src["order_items"].copy()
    products = tables_src["products"].copy()
    users = tables_src["users"].copy()
    centers = tables_src["distribution_centers"].copy()

    # Nettoyage léger et harmonisé (au cas où on lit depuis data/)
    for df in (orders, items, products, users, centers):
        for col in df.select_dtypes(include=["object", "string"]).columns:
            df[col] = df[col].astype("string").str.strip()

    for col in ("name", "brand", "category", "department"):
        if col in products.columns:
            products[col] = products[col].fillna("Inconnu").replace({"Unknown": "Inconnu"})
    for col in ("country", "state", "city", "gender", "traffic_source"):
        if col in users.columns:
            users[col] = users[col].fillna("Inconnu").replace({"Unknown": "Inconnu"})

    # Conversion dates UTC
    for col in ("created_at", "shipped_at", "delivered_at", "returned_at"):
        if col in orders.columns:
            orders[col] = pd.to_datetime(orders[col], utc=True, errors="coerce", format="mixed")
        if col in items.columns:
            items[col] = pd.to_datetime(items[col], utc=True, errors="coerce", format="mixed")
    if "created_at" in users.columns:
        users["created_at"] = pd.to_datetime(users["created_at"], utc=True, errors="coerce", format="mixed")

    # Validation des clés primaires
    pk_map = [
        ("orders", orders, "order_id"),
        ("order_items", items, "id"),
        ("products", products, "id"),
        ("users", users, "id"),
        ("distribution_centers", centers, "id"),
    ]
    for name, df, pk in pk_map:
        if df[pk].isna().any() or df[pk].duplicated().any():
            raise ValueError(f"Clé primaire absente ou non unique : {name}.{pk}")

    # Vérification de l'intégrité des articles de vente
    items["sale_price"] = pd.to_numeric(items["sale_price"], errors="coerce")
    orders_sub = orders[["order_id", "user_id", "created_at"]].rename(
        columns={"user_id": "order_user_id", "created_at": "order_created_at"}
    )
    products_cost = products[["id", "cost", "distribution_center_id"]].rename(
        columns={"id": "product_id", "cost": "cout", "distribution_center_id": "centre_distribution_id"}
    )

    merged = (
        items.merge(orders_sub, on="order_id", how="left", validate="many_to_one")
             .merge(products_cost, on="product_id", how="left", validate="many_to_one")
    )

    valid = (
        merged["order_created_at"].notna()
        & merged["sale_price"].notna()
        & merged["sale_price"].ge(0)
        & np.isfinite(merged["sale_price"])
        & merged["status"].notna()
        & merged["user_id"].eq(merged["order_user_id"])
        & merged["user_id"].isin(users["id"])
        & merged["product_id"].isin(products["id"])
    ).fillna(False)

    rejets = merged.loc[~valid].copy()
    valid_items = merged.loc[valid].copy()
    if valid_items.empty:
        raise ValueError("Aucun article de vente valide après filtrage.")

    # Dimensions enrichies
    dim_client = pd.DataFrame({
        "client_id": users["id"].astype("int64"),
        "pays": users["country"],
        "region": users["state"],
        "ville": users["city"],
        "age": pd.to_numeric(users["age"], errors="coerce").astype("Int64"),
        "tranche_age": build_age_group(pd.to_numeric(users["age"], errors="coerce")),
        "genre": users["gender"],
        "source_trafic": users["traffic_source"],
        "latitude": pd.to_numeric(users["latitude"], errors="coerce"),
        "longitude": pd.to_numeric(users["longitude"], errors="coerce"),
        "date_inscription": users["created_at"].dt.date.astype(str),
    })

    dim_centre = pd.DataFrame({
        "centre_distribution_id": centers["id"].astype("int64"),
        "nom_centre": centers["name"],
        "latitude": pd.to_numeric(centers["latitude"], errors="coerce"),
        "longitude": pd.to_numeric(centers["longitude"], errors="coerce"),
    })

    dim_produit = pd.DataFrame({
        "produit_id": products["id"].astype("int64"),
        "nom": products["name"],
        "categorie": products["category"],
        "marque": products["brand"],
        "rayon": products["department"],
        "sku": products["sku"],
        "cout": pd.to_numeric(products["cost"], errors="coerce").round(2),
        "prix_catalogue": pd.to_numeric(products["retail_price"], errors="coerce").round(2),
        "centre_distribution_id": products["distribution_center_id"].astype("int64"),
    })

    # Calendrier continu (sans trous entre min et max)
    min_date = valid_items["order_created_at"].dt.normalize().min()
    max_date = valid_items["order_created_at"].dt.normalize().max()
    date_range = pd.date_range(min_date, max_date, freq="D")

    mois_fr = {
        1: "Janvier", 2: "Février", 3: "Mars", 4: "Avril",
        5: "Mai", 6: "Juin", 7: "Juillet", 8: "Août",
        9: "Septembre", 10: "Octobre", 11: "Novembre", 12: "Décembre",
    }
    jours_fr = {
        0: "Lundi", 1: "Mardi", 2: "Mercredi", 3: "Jeudi",
        4: "Vendredi", 5: "Samedi", 6: "Dimanche",
    }
    dim_date = pd.DataFrame({
        "date_id": date_range.strftime("%Y%m%d").astype("int64"),
        "date_vente": date_range.date.astype(str),
        "annee": date_range.year.astype("int16"),
        "trimestre": date_range.quarter.astype("int8"),
        "mois": date_range.month.astype("int8"),
        "nom_mois": [mois_fr[m] for m in date_range.month],
        "jour": date_range.day.astype("int8"),
        "jour_semaine": [jours_fr[d] for d in date_range.dayofweek],
        "est_weekend": (date_range.dayofweek >= 5).astype("int8"),
    })

    dim_statut = pd.DataFrame({"libelle": sorted(valid_items["status"].unique())})
    dim_statut.insert(0, "statut_id", range(1, len(dim_statut) + 1))

    # Table de faits enrichie (grain : ligne de commande `article_commande_id`)
    valid_items = valid_items.merge(dim_statut, left_on="status", right_on="libelle", validate="many_to_one")
    valid_items["date_id"] = valid_items["order_created_at"].dt.strftime("%Y%m%d").astype("int64")
    valid_items["montant"] = valid_items["sale_price"].round(2)
    valid_items["cout"] = pd.to_numeric(valid_items["cout"], errors="coerce").round(2)
    valid_items["marge"] = (valid_items["montant"] - valid_items["cout"]).round(2)
    valid_items["est_vente_nette"] = (~valid_items["status"].isin(["Cancelled", "Returned"])).astype("int8")

    # Délai de livraison en jours (positif ou nul uniquement)
    delai = (valid_items["delivered_at"] - valid_items["order_created_at"]).dt.total_seconds() / 86400.0
    valid_items["delai_livraison_jours"] = np.where(delai >= 0, np.round(delai, 2), np.nan)

    fact_ventes = pd.DataFrame({
        "article_commande_id": valid_items["id"].astype("int64"),
        "order_id": valid_items["order_id"].astype("int64"),
        "client_id": valid_items["user_id"].astype("int64"),
        "produit_id": valid_items["product_id"].astype("int64"),
        "centre_distribution_id": valid_items["centre_distribution_id"].astype("int64"),
        "date_id": valid_items["date_id"].astype("int64"),
        "statut_id": valid_items["statut_id"].astype("int64"),
        "quantite": 1,
        "montant": valid_items["montant"],
        "cout": valid_items["cout"],
        "marge": valid_items["marge"],
        "est_vente_nette": valid_items["est_vente_nette"],
        "delai_livraison_jours": valid_items["delai_livraison_jours"],
        "shipped_at": valid_items["shipped_at"].dt.strftime("%Y-%m-%d %H:%M:%S"),
        "delivered_at": valid_items["delivered_at"].dt.strftime("%Y-%m-%d %H:%M:%S"),
        "returned_at": valid_items["returned_at"].dt.strftime("%Y-%m-%d %H:%M:%S"),
    })

    # Contrôles qualité et réconciliation
    orphan_checks = {
        "client_id": int((~fact_ventes["client_id"].isin(dim_client["client_id"])).sum()),
        "produit_id": int((~fact_ventes["produit_id"].isin(dim_produit["produit_id"])).sum()),
        "centre_distribution_id": int((~fact_ventes["centre_distribution_id"].isin(dim_centre["centre_distribution_id"])).sum()),
        "date_id": int((~fact_ventes["date_id"].isin(dim_date["date_id"])).sum()),
        "statut_id": int((~fact_ventes["statut_id"].isin(dim_statut["statut_id"])).sum()),
    }
    assert all(v == 0 for v in orphan_checks.values()), f"Clés orphelines détectées : {orphan_checks}"

    src_total = round(float(items["sale_price"].sum()), 2)
    dw_total = round(float(fact_ventes["montant"].sum()), 2)
    reconciliation_diff = round(abs(src_total - dw_total), 2)

    net_mask = fact_ventes["est_vente_nette"] == 1
    report = {
        "row_counts": {
            "dim_client": int(len(dim_client)),
            "dim_produit": int(len(dim_produit)),
            "dim_centre_distribution": int(len(dim_centre)),
            "dim_date": int(len(dim_date)),
            "dim_statut": int(len(dim_statut)),
            "fact_ventes": int(len(fact_ventes)),
            "rejets": int(len(rejets)),
        },
        "orphan_foreign_keys": orphan_checks,
        "reconciliation": {
            "source_sale_price_sum": src_total,
            "fact_ventes_montant_sum": dw_total,
            "difference": reconciliation_diff,
            "status": "OK" if reconciliation_diff <= 0.02 else "MISMATCH",
        },
        "kpis": {
            "date_min": str(dim_date["date_vente"].min()),
            "date_max": str(dim_date["date_vente"].max()),
            "ca_brut": dw_total,
            "ca_net": round(float(fact_ventes.loc[net_mask, "montant"].sum()), 2),
            "marge_nette": round(float(fact_ventes.loc[net_mask, "marge"].sum()), 2),
            "commandes_nettes": int(fact_ventes.loc[net_mask, "order_id"].nunique()),
        },
    }

    gold_tables = {
        "dim_client": dim_client,
        "dim_centre_distribution": dim_centre,
        "dim_produit": dim_produit,
        "dim_date": dim_date,
        "dim_statut": dim_statut,
        "fact_ventes": fact_ventes,
    }
    return gold_tables, rejets, report


def load_into_mysql(gold_tables: dict[str, pd.DataFrame]) -> None:
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import URL

    host = os.getenv("MYSQL_HOST", "127.0.0.1")
    port = int(os.getenv("MYSQL_PORT", "3306"))
    user = os.getenv("MYSQL_USER", "root")
    password = os.getenv("MYSQL_PASSWORD", "")
    db_name = os.getenv("MYSQL_DB", "dwh_ventes_v2")

    root_url = URL.create(
        "mysql+pymysql", username=user, password=password,
        host=host, port=port, query={"charset": "utf8mb4"},
    )
    root_engine = create_engine(root_url)
    with root_engine.begin() as conn:
        conn.execute(text(f"CREATE DATABASE IF NOT EXISTS `{db_name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_general_ci"))
    root_engine.dispose()

    url = URL.create(
        "mysql+pymysql", username=user, password=password,
        host=host, port=port, database=db_name, query={"charset": "utf8mb4"},
    )
    engine = create_engine(url)

    load_order = [
        "dim_client",
        "dim_centre_distribution",
        "dim_produit",
        "dim_date",
        "dim_statut",
        "fact_ventes",
    ]
    with engine.begin() as conn:
        conn.execute(text("SET FOREIGN_KEY_CHECKS=0"))
        for tbl in reversed(load_order):
            conn.execute(text(f"DROP TABLE IF EXISTS `{tbl}`"))
        conn.execute(text("SET FOREIGN_KEY_CHECKS=1"))

    for tbl in load_order:
        df = gold_tables[tbl]
        df.to_sql(tbl, engine, if_exists="replace", index=False, chunksize=1000, method="multi")
        print(f"[MYSQL] {db_name}.{tbl} : {len(df):,} lignes chargées")

    engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description="Enrichit le Data Warehouse eCommerce.")
    parser.add_argument("--load-mysql", action="store_true", help="Charge aussi les tables dans MySQL (dwh_ventes_v2).")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    tables_src = {name: load_table(name) for name in REQUIRED_TABLES}
    gold_tables, rejets, report = build_warehouse(tables_src)

    for name, df in gold_tables.items():
        path = OUT_DIR / f"{name}.csv"
        df.to_csv(path, index=False)
        print(f"[WRITE] {path.relative_to(ROOT)} ({len(df):,} lignes)")

    rejets_path = OUT_DIR / "rejets.csv"
    rejets.to_csv(rejets_path, index=False)
    print(f"[WRITE] {rejets_path.relative_to(ROOT)} ({len(rejets):,} lignes)")

    report_path = OUT_DIR / "data_quality_report.json"
    with open(report_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, ensure_ascii=False)
    print(f"[WRITE] {report_path.relative_to(ROOT)}")

    print("\n=== RÉSUMÉ QUALITÉ ===")
    print(json.dumps(report, indent=2, ensure_ascii=False))

    if args.load_mysql:
        load_into_mysql(gold_tables)


if __name__ == "__main__":
    main()