"""
dashboard_app.py
----------------
Tableau de bord BI interactif (Streamlit) pour le Data Warehouse eCommerce.
Lit automatiquement `warehouse_ready_v2/` si disponible, sinon `warehouse_ready/`.

Lancement :
  pip install streamlit pandas plotly
  streamlit run dashboard_app.py
"""

from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

st.set_page_config(
    page_title="DWH Ventes eCommerce — Dashboard BI",
    page_icon="📊",
    layout="wide",
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "warehouse_ready_v2" if (ROOT / "warehouse_ready_v2").is_dir() else ROOT / "warehouse_ready"


@st.cache_data
def load_data(base_path: Path):
    fact = pd.read_csv(base_path / "fact_ventes.csv")
    dim_client = pd.read_csv(base_path / "dim_client.csv")
    dim_produit = pd.read_csv(base_path / "dim_produit.csv")
    dim_date = pd.read_csv(base_path / "dim_date.csv")
    dim_statut = pd.read_csv(base_path / "dim_statut.csv")

    df = (
        fact.merge(dim_date, on="date_id", how="left")
            .merge(dim_client, on="client_id", how="left")
            .merge(dim_produit, on="produit_id", how="left", suffixes=("", "_prod"))
            .merge(dim_statut, on="statut_id", how="left")
    )
    if "est_vente_nette" not in df.columns:
        df["est_vente_nette"] = (~df["libelle"].isin(["Cancelled", "Returned"])).astype(int)
    df["montant_net"] = df["montant"].where(df["est_vente_nette"] == 1, 0.0)
    df["periode"] = pd.to_datetime(df["date_vente"]).dt.to_period("M").astype(str)
    has_margin = "marge" in df.columns
    has_demographics = "source_trafic" in df.columns
    return df, has_margin, has_demographics


if not DATA_DIR.is_dir():
    st.error("Aucun dossier `warehouse_ready/` ou `warehouse_ready_v2/` trouvé à côté de `dashboard_app.py`.")
    st.stop()

df, has_margin, has_demographics = load_data(DATA_DIR)

# ---------------- Sidebar Filters ----------------
st.sidebar.title("Filtres")
st.sidebar.caption(f"Source : `{DATA_DIR.name}/`")

annees = sorted(df["annee"].dropna().unique().tolist())
sel_annees = st.sidebar.multiselect("Années", annees, default=annees)

rayons = sorted(df["rayon"].dropna().unique().tolist())
sel_rayons = st.sidebar.multiselect("Rayon", rayons, default=rayons)

pays_list = sorted(df["pays"].dropna().unique().tolist())
sel_pays = st.sidebar.multiselect("Pays", pays_list, default=[])

statuts = sorted(df["libelle"].dropna().unique().tolist())
sel_statuts = st.sidebar.multiselect("Statut commande", statuts, default=statuts)

mask = (
    df["annee"].isin(sel_annees)
    & df["rayon"].isin(sel_rayons)
    & df["libelle"].isin(sel_statuts)
)
if sel_pays:
    mask &= df["pays"].isin(sel_pays)

fdf = df.loc[mask].copy()
if fdf.empty:
    st.warning("Aucune donnée ne correspond aux filtres sélectionnés.")
    st.stop()

# ---------------- Header & KPIs ----------------
st.title("📊 Data Warehouse — Analyse des Ventes eCommerce")
st.caption(
    f"Période couverte : **{fdf['date_vente'].min()}** → **{fdf['date_vente'].max()}** "
    f"| {len(fdf):,} lignes analysées"
)

ca_brut = fdf["montant"].sum()
ca_net = fdf["montant_net"].sum()
net_orders = fdf.loc[fdf["est_vente_nette"] == 1, "order_id"].nunique()
aov_net = ca_net / net_orders if net_orders else 0.0
taux_annul = 100.0 * (fdf["libelle"] == "Cancelled").mean()
taux_retour = 100.0 * (fdf["libelle"] == "Returned").mean()

cols = st.columns(5 if has_margin else 4)
cols[0].metric("CA Brut", f"${ca_brut:,.0f}")
cols[1].metric("CA Net", f"${ca_net:,.0f}", f"{100 * ca_net / ca_brut:.1f}% du brut" if ca_brut else None)
cols[2].metric("Commandes nettes", f"{net_orders:,}", f"Panier moy. ${aov_net:,.2f}")
cols[3].metric("Annulation / Retour", f"{taux_annul:.1f}% / {taux_retour:.1f}%")
if has_margin:
    marge_nette = fdf.loc[fdf["est_vente_nette"] == 1, "marge"].sum()
    taux_marge = 100.0 * marge_nette / ca_net if ca_net else 0.0
    cols[4].metric("Marge Nette", f"${marge_nette:,.0f}", f"{taux_marge:.1f}% du CA net")

# ---------------- Tabs ----------------
tab1, tab2, tab3, tab4 = st.tabs([
    "Vue exécutive",
    "Produits & Catégories",
    "Clients & Géographie",
    "Statuts & Opérations",
])

with tab1:
    monthly = (
        fdf.groupby("periode", as_index=False)
           .agg(ca_brut=("montant", "sum"), ca_net=("montant_net", "sum"))
           .sort_values("periode")
    )
    fig_trend = px.line(
        monthly.melt(id_vars="periode", var_name="Type", value_name="CA ($)"),
        x="periode",
        y="CA ($)",
        color="Type",
        title="Évolution mensuelle : CA Brut vs CA Net",
        labels={"periode": "Mois"},
        markers=True,
    )
    fig_trend.update_layout(height=400, legend_title_text="")
    st.plotly_chart(fig_trend, use_container_width=True)

    c1, c2 = st.columns(2)
    with c1:
        by_dept = fdf.groupby("rayon", as_index=False)["montant_net"].sum()
        fig_dept = px.pie(by_dept, names="rayon", values="montant_net", title="Répartition du CA Net par rayon", hole=0.45)
        st.plotly_chart(fig_dept, use_container_width=True)
    with c2:
        by_year = fdf.groupby("annee", as_index=False).agg(ca_brut=("montant", "sum"), ca_net=("montant_net", "sum"))
        fig_yr = px.bar(
            by_year.melt(id_vars="annee", var_name="Type", value_name="CA ($)"),
            x="annee", y="CA ($)", color="Type", barmode="group",
            title="Comparaison annuelle (CA Brut vs Net)",
        )
        st.plotly_chart(fig_yr, use_container_width=True)

with tab2:
    top_cat = (
        fdf.groupby("categorie", as_index=False)
           .agg(ca_net=("montant_net", "sum"), articles=("article_commande_id", "count"))
           .sort_values("ca_net", ascending=False)
           .head(15)
    )
    fig_cat = px.bar(
        top_cat.sort_values("ca_net"),
        x="ca_net", y="categorie", orientation="h",
        title="Top 15 catégories par CA Net",
        labels={"ca_net": "CA Net ($)", "categorie": "Catégorie"},
    )
    fig_cat.update_layout(height=480)
    st.plotly_chart(fig_cat, use_container_width=True)

    top_brands = (
        fdf.groupby("marque", as_index=False)
           .agg(ca_net=("montant_net", "sum"), articles=("article_commande_id", "count"))
           .sort_values("ca_net", ascending=False)
           .head(10)
    )
    st.subheader("Top 10 marques (CA Net)")
    st.dataframe(top_brands, use_container_width=True, hide_index=True)

with tab3:
    by_country = (
        fdf.groupby("pays", as_index=False)
           .agg(
               clients=("client_id", "nunique"),
               ca_net=("montant_net", "sum"),
               articles=("article_commande_id", "count"),
           )
           .sort_values("ca_net", ascending=False)
    )
    fig_geo = px.bar(
        by_country.head(12).sort_values("ca_net"),
        x="ca_net", y="pays", orientation="h",
        title="Top 12 pays par CA Net",
        labels={"ca_net": "CA Net ($)", "pays": "Pays"},
    )
    st.plotly_chart(fig_geo, use_container_width=True)

    if has_demographics:
        c1, c2 = st.columns(2)
        with c1:
            by_src = fdf.groupby("source_trafic", as_index=False)["montant_net"].sum().sort_values("montant_net", ascending=False)
            st.plotly_chart(px.bar(by_src, x="source_trafic", y="montant_net", title="CA Net par source de trafic"), use_container_width=True)
        with c2:
            by_age = fdf.groupby("tranche_age", as_index=False)["montant_net"].sum().sort_values("tranche_age")
            st.plotly_chart(px.bar(by_age, x="tranche_age", y="montant_net", title="CA Net par tranche d'âge"), use_container_width=True)
    else:
        st.info("Exécutez `python3 enrich_warehouse.py` pour débloquer les graphiques **source de trafic** et **tranche d'âge**.")

with tab4:
    by_status = (
        fdf.groupby(["annee", "libelle"], as_index=False)
           .agg(nb_articles=("article_commande_id", "count"), ca=("montant", "sum"))
    )
    fig_st = px.bar(
        by_status, x="annee", y="ca", color="libelle", barmode="stack",
        title="Ventilation du CA par année et statut",
        labels={"ca": "CA ($)", "libelle": "Statut"},
    )
    st.plotly_chart(fig_st, use_container_width=True)

    ret_by_cat = (
        fdf.assign(is_ret=(fdf["libelle"] == "Returned").astype(int))
           .groupby("categorie", as_index=False)
           .agg(articles=("article_commande_id", "count"), taux_retour=("is_ret", "mean"))
    )
    ret_by_cat["taux_retour_pct"] = (100 * ret_by_cat["taux_retour"]).round(2)
    ret_top = ret_by_cat.sort_values("taux_retour_pct", ascending=False).head(10)
    st.subheader("Top 10 catégories par taux de retour (%)")
    st.dataframe(ret_top[["categorie", "articles", "taux_retour_pct"]], use_container_width=True, hide_index=True)