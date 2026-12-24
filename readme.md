# Projet Data Warehouse — Analyse des Ventes eCommerce

Entrepôt de données en étoile (MySQL / MariaDB) construit à partir du dataset **TheLook eCommerce**, avec pipeline ETL Python (`Bronze → Silver → Gold`), couche analytique SQL et tableau de bord BI interactif.

## Architecture du projet

```mermaid
flowchart LR
    A["Bronze: data/*.csv"] --> B["Silver: data/silver/*.csv"]
    B --> C["Gold v1: warehouse_ready/ & dwh_ventes (MySQL)"]
    B --> D["Gold v2 enrichi: enrich_warehouse.py → warehouse_ready_v2/"]
    C --> E["Couche SQL: kpi_views.sql (6 vues KPI)"]
    D --> F["Dashboard BI: dashboard_app.py (Streamlit)"]
    C --> F
```

## Structure du dossier `projet/`

```text
projet/
├── data/                       # Données sources brutes + dossier silver/
├── warehouse_ready/            # Export Gold v1 (existant, intact)
├── warehouse_ready_v2/         # Export Gold v2 enrichi (généré par enrich_warehouse.py)
├── dwh_ventes_partage.sql      # Dump MySQL complet de la base dwh_ventes
├── Projet.ipynb                # Notebook ETL Bronze → Silver → Gold v1
├── kpi_views.sql               # 6 vues SQL analytiques prêtes pour la BI
├── enrich_warehouse.py         # ETL idempotent enrichi + contrôle qualité JSON
├── dashboard_app.py            # Dashboard BI interactif (Streamlit + Plotly)
└── README.md                   # Documentation & guide d'exécution
```

## Ordre d'exécution

### 1. Ajouter les vues KPI à MySQL (`kpi_views.sql`)
1. Ouvrir **MySQL Workbench** (ou utiliser le terminal) et se connecter à `127.0.0.1:3306` (`dwh_ventes` doit déjà être importée depuis `dwh_ventes_partage.sql`).
2. Exécuter :
   ```bash
   mysql -u root -p < kpi_views.sql
   ```
   *(ou ouvrir `kpi_views.sql` dans MySQL Workbench et cliquer sur Execute).*
3. Vérifier les résultats :
   ```sql
   SELECT * FROM dwh_ventes.v_kpi_global;
   SELECT * FROM dwh_ventes.v_ca_mensuel LIMIT 12;
   ```

### 2. Générer la version enrichie du Data Warehouse (`enrich_warehouse.py`)
Ce script lit `data/silver/` (sans écraser `warehouse_ready/` ni `dwh_ventes`) et crée `warehouse_ready_v2/` avec :
- `cout`, `marge`, `est_vente_nette` et `delai_livraison_jours` dans `fact_ventes.csv`
- `age`, `tranche_age`, `genre`, `source_trafic`, coordonnées GPS et `date_inscription` dans `dim_client.csv`
- `dim_centre_distribution.csv` (10 centres)
- `dim_date.csv` calendrier continu avec `trimestre`, `nom_mois`, `jour_semaine`, `est_weekend`
- `data_quality_report.json` (contrôles d'orphelins + réconciliation exacte du CA)

```bash
python3 enrich_warehouse.py
```

Pour charger aussi cette version enrichie dans une nouvelle base MySQL **`dwh_ventes_v2`** :
```bash
python3 enrich_warehouse.py --load-mysql
```

### 3. Lancer le Dashboard BI (`dashboard_app.py`)
```bash
pip install streamlit pandas plotly
streamlit run dashboard_app.py
```
Le dashboard détecte automatiquement `warehouse_ready_v2/` s'il existe (et débloque les KPI **Marge Nette**, **Source de trafic** et **Tranche d'âge**), sinon il lit directement `warehouse_ready/`.

## Chiffres clés vérifiés (Gold v1)
- **Période** : `2019-01-06` → `2024-01-17` (1 818 dates distinctes)
- **Lignes de faits** : 181 759 articles (0 rejet, 0 clé orpheline)
- **CA Brut** : 10 827 118,91 $
- **CA Net** *(hors `Cancelled` et `Returned`)* : 8 127 336,72 $ (136 437 articles / 94 087 commandes)
- **Clients** : 100 000 | **Produits** : 29 120 | **Statuts** : 5

## Règle métier importante
Le chiffre d'affaires net exclut les articles ayant le statut `Cancelled` ou `Returned`. Cette règle est centralisée dans `v_ventes_detaillees.est_vente_nette` (SQL), `fact_ventes.est_vente_nette` (Python v2) et `dashboard_app.py`.
