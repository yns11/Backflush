-- =============================================================================
-- 20 — dq_stock_hambach_jour : couverture des sources, jour par jour
--      (grain : 1 ligne par jour calendaire et magasin)
-- =============================================================================
-- Un taux de concordance n'a de sens que si les deux sources étaient là. Cette
-- table dit, pour chaque jour depuis le début de l'historique, si le relevé du
-- logisticien et la photo ERP de la veille existaient, et avec quel volume.
--
-- Le cas qu'elle rend visible : un jour où la photo ERP de J-1 manque, TOUS les
-- articles du relevé ressortent « Logisticien seul » et la concordance tombe à
-- zéro — ce qui ressemble à une catastrophe de stock et n'est qu'un trou de
-- données. L'application s'appuie sur `photo_erp` pour le signaler à l'écran.
--
-- Le calendrier va du début de l'historique au dernier relevé reçu, week-ends
-- compris (`jour_ouvre` les distingue) : un relevé daté d'un samedi doit rester
-- visible.
-- =============================================================================

CREATE OR REPLACE TABLE {catalog}.{schema}.dq_stock_hambach_jour
COMMENT 'Couverture quotidienne des sources du module MAF / Hambach : présence du relevé logisticien et de la photo ERP J-1, volumes, doublons.'
AS
WITH bornes AS (
    SELECT magasin, MAX(stock_date) AS dernier_jour
    FROM {catalog}.{schema}.v_src_hambach_stock_logisticien
    WHERE item_id IS NOT NULL
    GROUP BY magasin
),

calendrier AS (
    SELECT b.magasin, c.stock_date
    FROM bornes AS b
    LATERAL VIEW EXPLODE(
        SEQUENCE(DATE'{hambach_date_from}', b.dernier_jour, INTERVAL 1 DAY)
    ) c AS stock_date
    WHERE b.dernier_jour >= DATE'{hambach_date_from}'
),

releve AS (
    SELECT
        magasin,
        stock_date,
        COUNT(*)                AS nb_lignes,
        COUNT(DISTINCT item_id) AS nb_articles
    FROM {catalog}.{schema}.v_src_hambach_stock_logisticien
    -- Même filtre que la table de faits : un jour dont toutes les lignes sont
    -- sans code article n'est pas un jour comparé.
    WHERE item_id IS NOT NULL
    GROUP BY magasin, stock_date
),

-- Une ligne par article et par photo, avec le nombre de répétitions et le
-- nombre de valeurs distinctes : c'est ce qui sépare un doublon inoffensif
-- (même valeur répétée) d'un doublon divergent (le MAX retenu est arbitraire).
photo_article AS (
    SELECT
        magasin,
        DATE_ADD(snapshot_date, 1)  AS stock_date,
        item_id,
        COUNT(*)                    AS nb_lignes,
        COUNT(DISTINCT qte)         AS nb_valeurs
    FROM {catalog}.{schema}.v_src_hambach_stock_erp
    WHERE item_id IS NOT NULL
    GROUP BY magasin, snapshot_date, item_id
),

photo AS (
    SELECT
        magasin,
        stock_date,
        COUNT(*)                                        AS nb_articles,
        SUM(CASE WHEN nb_lignes > 1 THEN 1 ELSE 0 END)  AS nb_doublons,
        SUM(CASE WHEN nb_valeurs > 1 THEN 1 ELSE 0 END) AS nb_doublons_divergents
    FROM photo_article
    GROUP BY magasin, stock_date
),

hors_referentiel AS (
    SELECT magasin, stock_date, COUNT(*) AS nb_articles
    FROM {catalog}.{schema}.fact_stock_hambach
    WHERE NOT dans_referentiel
    GROUP BY magasin, stock_date
)

SELECT
    c.stock_date,
    c.magasin,
    WEEKDAY(c.stock_date) < 5                           AS jour_ouvre,
    r.stock_date IS NOT NULL                            AS releve_logistique,
    p.stock_date IS NOT NULL                            AS photo_erp,
    CAST(COALESCE(r.nb_articles, 0) AS BIGINT)          AS nb_articles_logistique,
    CAST(COALESCE(p.nb_articles, 0) AS BIGINT)          AS nb_articles_erp,
    CAST(COALESCE(h.nb_articles, 0) AS BIGINT)          AS nb_hors_referentiel,
    CAST(COALESCE(p.nb_doublons, 0) AS BIGINT)          AS nb_doublons_erp,
    CAST(COALESCE(p.nb_doublons_divergents, 0) AS BIGINT) AS nb_doublons_erp_divergents,
    CURRENT_TIMESTAMP()                                 AS loaded_at
FROM calendrier AS c
LEFT JOIN releve AS r
       ON r.magasin = c.magasin AND r.stock_date = c.stock_date
LEFT JOIN photo AS p
       ON p.magasin = c.magasin AND p.stock_date = c.stock_date
LEFT JOIN hors_referentiel AS h
       ON h.magasin = c.magasin AND h.stock_date = c.stock_date;
