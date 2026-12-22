-- =============================================================================
-- 10 — fact_stock_hambach : rapprochement ERP / logisticien
--      (grain : 1 ligne par jour de stock, magasin et article)
-- =============================================================================
-- RÈGLE DE RAPPROCHEMENT
--   Le stock du jour J compare le relevé du logisticien daté de J à la photo
--   ERP de J-1. Seuls les jours pour lesquels un relevé du logisticien existe
--   sont comparés : sans relevé, il n'y a rien à rapprocher. Les deux règles
--   sont celles de la micro-application « stock-comparator » que ce module
--   remplace ; elles sont reprises à l'identique.
--
-- STATUT D'UNE LIGNE
--   CONCORDANT        les deux quantités existent et sont égales
--   ECART             les deux existent et diffèrent
--   ERP_SEUL          l'article est dans la photo ERP, absent du relevé
--   LOGISTIQUE_SEUL   l'article est dans le relevé, absent de la photo ERP
--
-- MESURES
--   ecart        = quantité logisticien − quantité ERP (côté absent compté 0)
--   qte_commune  = part du stock sur laquelle les deux sources s'accordent
--   qte_max      = plus grande des deux quantités
--   Le taux de concordance en quantité d'un ensemble de lignes est
--   Σ qte_commune / Σ qte_max : il pèse chaque article par son volume.
--
-- ARTICLES HORS RÉFÉRENTIEL
--   Un article absent de la base article est conservé, marqué
--   `dans_referentiel = FALSE`. L'application l'écarte de ses indicateurs et
--   le liste dans l'onglet « Qualité des données » : un stock physiquement
--   présent chez le logisticien ne doit pas disparaître sans trace.
--
-- Dépend de `dim_article`, construite par le module backflush (10_dim_article).
-- =============================================================================

CREATE OR REPLACE TABLE {catalog}.{schema}.fact_stock_hambach
COMMENT 'Rapprochement quotidien du stock ERP (photo J-1) et du relevé du logisticien (J), par magasin et article.'
AS
WITH logisticien AS (
    SELECT magasin, stock_date, item_id, SUM(qte) AS qte
    FROM {catalog}.{schema}.v_src_hambach_stock_logisticien
    WHERE item_id IS NOT NULL
    GROUP BY magasin, stock_date, item_id
),

-- Photo de J-1 rattachée au jour de stock J. MAX et non SUM : les lignes
-- répétées de la photo sont des doublons, pas des quantités à cumuler. Les cas
-- où les valeurs répétées diffèrent sont comptés par les contrôles qualité.
erp AS (
    SELECT magasin, DATE_ADD(snapshot_date, 1) AS stock_date, item_id, MAX(qte) AS qte
    FROM {catalog}.{schema}.v_src_hambach_stock_erp
    WHERE item_id IS NOT NULL
    GROUP BY magasin, snapshot_date, item_id
),

-- Jours comparés, numérotés : le rang sert à reconnaître deux jours de stock
-- CONSÉCUTIFS, ce que la date seule ne dit pas (week-ends, jours fériés).
jours AS (
    SELECT
        magasin,
        stock_date,
        ROW_NUMBER() OVER (PARTITION BY magasin ORDER BY stock_date) AS rang_jour
    FROM (SELECT DISTINCT magasin, stock_date FROM logisticien)
),

rapproche AS (
    SELECT
        COALESCE(l.magasin, e.magasin)       AS magasin,
        COALESCE(l.stock_date, e.stock_date) AS stock_date,
        COALESCE(l.item_id, e.item_id)       AS item_id,
        e.qte                                AS qte_erp,
        l.qte                                AS qte_logistique
    FROM logisticien AS l
    FULL OUTER JOIN erp AS e
      ON  e.magasin    = l.magasin
      AND e.stock_date = l.stock_date
      AND e.item_id    = l.item_id
),

mesures AS (
    SELECT
        r.magasin,
        r.stock_date,
        j.rang_jour,
        r.item_id,
        r.qte_erp,
        r.qte_logistique,
        COALESCE(r.qte_logistique, 0) - COALESCE(r.qte_erp, 0) AS ecart,
        CASE
            WHEN r.qte_logistique IS NULL        THEN 'ERP_SEUL'
            WHEN r.qte_erp IS NULL               THEN 'LOGISTIQUE_SEUL'
            WHEN r.qte_erp = r.qte_logistique    THEN 'CONCORDANT'
            ELSE 'ECART'
        END AS statut,
        GREATEST(0, LEAST(COALESCE(r.qte_erp, 0), COALESCE(r.qte_logistique, 0))) AS qte_commune,
        GREATEST(COALESCE(r.qte_erp, 0), COALESCE(r.qte_logistique, 0), 0)        AS qte_max
    FROM rapproche AS r
    -- Jointure interne : une photo ERP sans relevé du logisticien le même jour
    -- n'est pas un écart, c'est une absence de comparaison.
    JOIN jours AS j
      ON  j.magasin    = r.magasin
      AND j.stock_date = r.stock_date
),

-- Suivi dans le temps, par article : statut de la veille et îlots de jours
-- consécutifs en écart. Dans un îlot, le rang du jour et le numéro de ligne
-- avancent ensemble : leur différence est constante et identifie l'îlot.
suivi AS (
    SELECT
        m.*,
        LAG(m.statut)    OVER parcours AS statut_precedent,
        LAG(m.rang_jour) OVER parcours AS rang_precedent,
        m.rang_jour - ROW_NUMBER() OVER (
            PARTITION BY m.magasin, m.item_id, (m.statut <> 'CONCORDANT')
            ORDER BY m.rang_jour
        ) AS ilot
    FROM mesures AS m
    WINDOW parcours AS (PARTITION BY m.magasin, m.item_id ORDER BY m.rang_jour)
)

SELECT
    s.stock_date,
    s.magasin,
    s.item_id,
    a.item_name,
    COALESCE(a.categorie, 'NON RENSEIGNE')              AS categorie,
    COALESCE(a.programme, 'NON RENSEIGNE')              AS programme,
    a.std_unit                                          AS unite,
    a.std_cost_price                                    AS cout_standard,
    a.item_id IS NOT NULL                               AS dans_referentiel,
    s.qte_erp,
    s.qte_logistique,
    s.ecart,
    s.statut,
    s.qte_commune,
    s.qte_max,
    -- Valorisation au coût standard. NULL sans coût : un écart non valorisable
    -- n'est pas un écart de 0 €, et les contrôles qualité le comptent à part.
    CAST(s.ecart * a.std_cost_price AS DECIMAL(38, 6))  AS ecart_valorise,
    -- Statut au jour de stock précédent ; NULL si l'article n'y figurait pas.
    CASE WHEN s.rang_precedent = s.rang_jour - 1 THEN s.statut_precedent END AS statut_veille,
    -- Nombre de jours de stock consécutifs en écart, celui-ci compris ; 0 pour
    -- une ligne concordante. Répond à « depuis quand cet écart dure-t-il ? ».
    CAST(CASE
        WHEN s.statut = 'CONCORDANT' THEN 0
        ELSE ROW_NUMBER() OVER (
            PARTITION BY s.magasin, s.item_id, (s.statut <> 'CONCORDANT'), s.ilot
            ORDER BY s.rang_jour
        )
    END AS INT)                                         AS jours_en_ecart,
    CURRENT_TIMESTAMP()                                 AS loaded_at
FROM suivi AS s
LEFT JOIN {catalog}.{schema}.dim_article AS a
       ON a.item_id = s.item_id;
