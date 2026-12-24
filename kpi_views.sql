-- ============================================================================
-- dwh_ventes — Couche analytique SQL (Vues KPI & requêtes prêtes à l'emploi)
-- Compatible : MySQL 8.x & MariaDB 10.4+
-- Base cible : dwh_ventes (schéma existant dwh_ventes_partage.sql)
-- ============================================================================

USE `dwh_ventes`;

-- ----------------------------------------------------------------------------
-- 1. Vue détaillée de base (jointure complète du schéma en étoile)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW `v_ventes_detaillees` AS
SELECT
    f.article_commande_id,
    f.order_id,
    d.date_id,
    d.date_vente,
    d.annee,
    d.mois,
    d.jour,
    c.client_id,
    c.pays,
    c.region,
    c.ville,
    p.produit_id,
    p.nom AS produit_nom,
    p.categorie,
    p.marque,
    p.rayon,
    s.statut_id,
    s.libelle AS statut,
    f.quantite,
    f.montant,
    CASE
        WHEN s.libelle IN ('Cancelled', 'Returned') THEN 0
        ELSE 1
    END AS est_vente_nette,
    CASE
        WHEN s.libelle IN ('Cancelled', 'Returned') THEN 0.00
        ELSE f.montant
    END AS montant_net
FROM `fact_ventes` f
JOIN `dim_date`    d ON f.date_id    = d.date_id
JOIN `dim_client`  c ON f.client_id  = c.client_id
JOIN `dim_produit` p ON f.produit_id = p.produit_id
JOIN `dim_statut`  s ON f.statut_id  = s.statut_id;

-- ----------------------------------------------------------------------------
-- 2. KPI globaux (chiffre d'affaires brut vs net, panier moyen, taux d'annulation/retour)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW `v_kpi_global` AS
SELECT
    COUNT(*)                                                          AS nb_articles_total,
    COUNT(DISTINCT order_id)                                          AS nb_commandes_total,
    COUNT(DISTINCT client_id)                                         AS nb_clients_actifs,
    ROUND(SUM(montant), 2)                                            AS ca_brut,
    ROUND(SUM(montant_net), 2)                                        AS ca_net,
    SUM(est_vente_nette)                                              AS nb_articles_nets,
    COUNT(DISTINCT CASE WHEN est_vente_nette = 1 THEN order_id END)   AS nb_commandes_nettes,
    ROUND(
        SUM(montant_net) / NULLIF(COUNT(DISTINCT CASE WHEN est_vente_nette = 1 THEN order_id END), 0),
        2
    )                                                                 AS panier_moyen_net,
    ROUND(100.0 * SUM(CASE WHEN statut = 'Cancelled' THEN 1 ELSE 0 END) / COUNT(*), 2) AS taux_annulation_pct,
    ROUND(100.0 * SUM(CASE WHEN statut = 'Returned'  THEN 1 ELSE 0 END) / COUNT(*), 2) AS taux_retour_pct
FROM `v_ventes_detaillees`;

-- ----------------------------------------------------------------------------
-- 3. Évolution mensuelle du chiffre d'affaires
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW `v_ca_mensuel` AS
SELECT
    annee,
    mois,
    DATE_FORMAT(date_vente, '%Y-%m')                                  AS periode,
    COUNT(*)                                                          AS nb_articles_brut,
    SUM(est_vente_nette)                                              AS nb_articles_net,
    COUNT(DISTINCT order_id)                                          AS nb_commandes_brut,
    COUNT(DISTINCT CASE WHEN est_vente_nette = 1 THEN order_id END)   AS nb_commandes_net,
    COUNT(DISTINCT client_id)                                         AS nb_clients_actifs,
    ROUND(SUM(montant), 2)                                            AS ca_brut,
    ROUND(SUM(montant_net), 2)                                        AS ca_net,
    ROUND(
        SUM(montant_net) / NULLIF(COUNT(DISTINCT CASE WHEN est_vente_nette = 1 THEN order_id END), 0),
        2
    )                                                                 AS panier_moyen_net
FROM `v_ventes_detaillees`
GROUP BY annee, mois, DATE_FORMAT(date_vente, '%Y-%m')
ORDER BY annee, mois;

-- ----------------------------------------------------------------------------
-- 4. Performance par produit (rayon, catégorie, marque)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW `v_performance_produits` AS
SELECT
    rayon,
    categorie,
    marque,
    COUNT(*)                                                          AS nb_articles_brut,
    SUM(est_vente_nette)                                              AS nb_articles_net,
    ROUND(SUM(montant), 2)                                            AS ca_brut,
    ROUND(SUM(montant_net), 2)                                        AS ca_net,
    ROUND(AVG(montant), 2)                                            AS prix_moyen_article,
    ROUND(100.0 * SUM(CASE WHEN statut = 'Returned'  THEN 1 ELSE 0 END) / COUNT(*), 2) AS taux_retour_pct,
    ROUND(100.0 * SUM(CASE WHEN statut = 'Cancelled' THEN 1 ELSE 0 END) / COUNT(*), 2) AS taux_annulation_pct
FROM `v_ventes_detaillees`
GROUP BY rayon, categorie, marque;

-- ----------------------------------------------------------------------------
-- 5. Performance géographique (pays, région)
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW `v_geographie_clients` AS
SELECT
    pays,
    region,
    COUNT(DISTINCT client_id)                                         AS nb_clients_actifs,
    COUNT(DISTINCT order_id)                                          AS nb_commandes_brut,
    SUM(est_vente_nette)                                              AS nb_articles_net,
    ROUND(SUM(montant), 2)                                            AS ca_brut,
    ROUND(SUM(montant_net), 2)                                        AS ca_net,
    ROUND(
        SUM(montant_net) / NULLIF(COUNT(DISTINCT CASE WHEN est_vente_nette = 1 THEN order_id END), 0),
        2
    )                                                                 AS panier_moyen_net,
    ROUND(100.0 * SUM(CASE WHEN statut = 'Returned'  THEN 1 ELSE 0 END) / COUNT(*), 2) AS taux_retour_pct
FROM `v_ventes_detaillees`
GROUP BY pays, region;

-- ----------------------------------------------------------------------------
-- 6. Ventilation annuelle par statut de commande
-- ----------------------------------------------------------------------------
CREATE OR REPLACE VIEW `v_analyse_statuts` AS
SELECT
    annee,
    statut,
    COUNT(*)                    AS nb_articles,
    COUNT(DISTINCT order_id)    AS nb_commandes,
    ROUND(SUM(montant), 2)      AS ca_statut,
    ROUND(
        100.0 * SUM(montant) / SUM(SUM(montant)) OVER (PARTITION BY annee),
        2
    )                           AS part_ca_annuel_pct
FROM `v_ventes_detaillees`
GROUP BY annee, statut
ORDER BY annee, ca_statut DESC;

-- ----------------------------------------------------------------------------
-- 7. Contrôle rapide d'exécution (à exécuter dans MySQL Workbench)
-- ----------------------------------------------------------------------------
-- SELECT * FROM v_kpi_global;
-- SELECT * FROM v_ca_mensuel LIMIT 12;
-- SELECT * FROM v_performance_produits ORDER BY ca_net DESC LIMIT 10;
-- SELECT * FROM v_geographie_clients ORDER BY ca_net DESC LIMIT 10;
-- SELECT * FROM v_analyse_statuts;
--
-- Index optionnels (à exécuter UNE seule fois pour accélérer les agrégations) :
-- CREATE INDEX idx_dim_date_annee_mois ON dim_date (annee, mois);
-- CREATE INDEX idx_dim_client_pays_region ON dim_client (pays, region);
-- CREATE INDEX idx_dim_produit_rayon_cat ON dim_produit (rayon, categorie);