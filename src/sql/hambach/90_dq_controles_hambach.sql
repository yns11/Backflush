-- =============================================================================
-- 90 — dq_controles_hambach : contrôles qualité du module MAF / Hambach
-- =============================================================================
-- Même contrat que `dq_controles` (module backflush) : une ligne par contrôle,
-- colonnes stables, publiée dans l'application (onglet « Qualité des données »)
-- et lue par le job, qui échoue si un contrôle ERREUR est en anomalie.
--
-- RÈGLE D'ATTRIBUTION DES SÉVÉRITÉS — identique à celle du backflush
--   ERREUR  incohérence INTERNE du calcul (grain dupliqué, total qui ne se
--           retrouve pas), ou source VIDE : publier reviendrait à effacer les
--           données de la veille dans l'application. Le job s'arrête, Lakebase
--           garde la dernière version saine.
--   ALERTE  anomalie de SOURCE : signalée dans l'application, non bloquante.
--   INFO    volume mesuré pour mémoire, sans jugement.
--
-- « Dernier jour » désigne, pour chaque magasin, son dernier jour de stock.
-- =============================================================================

CREATE OR REPLACE TABLE {catalog}.{schema}.dq_controles_hambach
COMMENT 'Résultat des contrôles qualité du module MAF / Hambach. Sévérité ERREUR = tâche en échec, publication suspendue.'
AS
WITH dernier_jour AS (
    SELECT magasin, MAX(stock_date) AS stock_date
    FROM {catalog}.{schema}.fact_stock_hambach
    GROUP BY magasin
),

faits_dernier_jour AS (
    SELECT f.*
    FROM {catalog}.{schema}.fact_stock_hambach AS f
    JOIN dernier_jour AS d
      ON d.magasin = f.magasin AND d.stock_date = f.stock_date
),

controles AS (

    -- 1. Source vide : aucun relevé du logisticien sur la période.
    SELECT
        'aucun_releve_logistique'                                 AS controle,
        'ERREUR'                                                  AS severite,
        'Couverture'                                              AS domaine,
        CAST(CASE WHEN COUNT(*) = 0 THEN 1 ELSE 0 END AS BIGINT)  AS valeur,
        CAST(0 AS BIGINT)                                         AS seuil,
        'Aucun relevé du logisticien sur la période analysée : la publication est suspendue pour ne pas vider l''application.' AS message
    FROM {catalog}.{schema}.fact_stock_hambach

    UNION ALL

    -- 2. Grain : une ligne par jour, magasin et article. Un doublon signalerait
    --    une démultiplication par jointure et ferait échouer la clé primaire
    --    Lakebase — autant l'apprendre ici, avec un message lisible.
    SELECT
        'grain_duplique', 'ERREUR', 'Cohérence',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Couples jour / magasin / article présents plusieurs fois dans la table de faits.'
    FROM (
        SELECT stock_date, magasin, item_id
        FROM {catalog}.{schema}.fact_stock_hambach
        GROUP BY stock_date, magasin, item_id
        HAVING COUNT(*) > 1
    )

    UNION ALL

    -- 3. Réconciliation : le total du relevé se retrouve dans la table de faits,
    --    jour par jour. Valeur = nombre de jours où ce n'est pas le cas.
    SELECT
        'reconciliation_releve', 'ERREUR', 'Cohérence',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Jours dont la quantité totale du relevé logisticien diffère entre la source et la table de faits.'
    FROM (
        SELECT magasin, stock_date, SUM(qte) AS total
        FROM {catalog}.{schema}.v_src_hambach_stock_logisticien
        WHERE item_id IS NOT NULL
        GROUP BY magasin, stock_date
    ) AS source
    FULL OUTER JOIN (
        SELECT magasin, stock_date, SUM(qte_logistique) AS total
        FROM {catalog}.{schema}.fact_stock_hambach
        GROUP BY magasin, stock_date
    ) AS faits
      ON faits.magasin = source.magasin AND faits.stock_date = source.stock_date
    WHERE ABS(COALESCE(source.total, 0) - COALESCE(faits.total, 0)) > 0.000001

    UNION ALL

    -- 4. Fraîcheur : jours ouvrés écoulés depuis le dernier relevé reçu. Un jour
    --    de décalage est toléré (le relevé du jour peut ne pas être arrivé quand
    --    le job tourne) ; au-delà, le relevé est en retard. Le seuil est une
    --    hypothèse de départ, à ajuster à l'heure réelle d'arrivée du relevé.
    SELECT
        'releve_logistique_en_retard', 'ALERTE', 'Fraîcheur',
        CAST(COALESCE(MAX(jours_ouvres_ecoules), 0) AS BIGINT), CAST(1 AS BIGINT),
        'Jours ouvrés écoulés depuis le dernier relevé du logisticien (1 = régime normal).'
    FROM (
        SELECT
            d.magasin,
            SIZE(FILTER(
                SEQUENCE(DATE_ADD(d.stock_date, 1), GREATEST(CURRENT_DATE(), DATE_ADD(d.stock_date, 1)), INTERVAL 1 DAY),
                jour -> WEEKDAY(jour) < 5 AND jour <= CURRENT_DATE()
            )) AS jours_ouvres_ecoules
        FROM dernier_jour AS d
    )

    UNION ALL

    -- 5. Jours ouvrés sans relevé dans l'historique (jours fériés compris).
    SELECT
        'jours_ouvres_sans_releve', 'INFO', 'Couverture',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Jours ouvrés (lundi à vendredi, jours fériés compris) sans relevé du logisticien : ils ne sont pas comparés.'
    FROM {catalog}.{schema}.dq_stock_hambach_jour
    WHERE jour_ouvre AND NOT releve_logistique

    UNION ALL

    -- 6. Photo ERP de la veille absente : la comparaison du jour n'est pas
    --    significative (tous les articles ressortent « Logisticien seul »).
    SELECT
        'photo_erp_absente', 'ALERTE', 'Couverture',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Jours de stock dont la photo ERP de la veille est absente : leur concordance n''est pas significative.'
    FROM {catalog}.{schema}.dq_stock_hambach_jour
    WHERE releve_logistique AND NOT photo_erp

    UNION ALL

    -- 7. Articles absents de la base article, au dernier jour.
    SELECT
        'articles_hors_referentiel', 'ALERTE', 'Référentiel',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Articles du dernier jour absents de la base article : écartés des indicateurs, listés dans l''onglet Qualité des données.'
    FROM faits_dernier_jour
    WHERE NOT dans_referentiel

    UNION ALL

    -- 8. Doublons divergents dans la photo ERP : la valeur retenue (la plus
    --    grande) est arbitraire.
    SELECT
        'doublons_erp_divergents', 'ALERTE', 'Source',
        CAST(COALESCE(SUM(nb_doublons_erp_divergents), 0) AS BIGINT), CAST(0 AS BIGINT),
        'Articles répétés dans une photo ERP avec des quantités différentes : la plus grande est retenue, sans certitude.'
    FROM {catalog}.{schema}.dq_stock_hambach_jour
    WHERE releve_logistique

    UNION ALL

    -- 9. Doublons identiques : sans effet sur le calcul, mesurés pour mémoire.
    SELECT
        'doublons_erp_identiques', 'INFO', 'Source',
        CAST(COALESCE(SUM(nb_doublons_erp - nb_doublons_erp_divergents), 0) AS BIGINT), CAST(0 AS BIGINT),
        'Articles répétés à l''identique dans une photo ERP : une seule valeur est comptée.'
    FROM {catalog}.{schema}.dq_stock_hambach_jour
    WHERE releve_logistique

    UNION ALL

    -- 10. Écarts non valorisables, au dernier jour.
    SELECT
        'ecarts_sans_cout_standard', 'ALERTE', 'Référentiel',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Articles en écart au dernier jour sans coût standard : leur écart n''entre pas dans la valorisation.'
    FROM faits_dernier_jour
    WHERE dans_referentiel
      AND statut <> 'CONCORDANT'
      AND cout_standard IS NULL

    UNION ALL

    -- 11. Quantités négatives, au dernier jour.
    SELECT
        'quantites_negatives', 'ALERTE', 'Source',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Articles du dernier jour portant une quantité négative, côté ERP ou côté logisticien.'
    FROM faits_dernier_jour
    WHERE qte_erp < 0 OR qte_logistique < 0

    UNION ALL

    -- 12. « ERP seul » à quantité nulle : l'ERP garde une ligne à zéro pour un
    --     article que le logisticien n'a plus. Compté comme un écart d'article
    --     par la règle de rapprochement ; mesuré ici pour en connaître le poids.
    SELECT
        'erp_seul_quantite_nulle', 'INFO', 'Source',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Articles du dernier jour présents dans la photo ERP avec un stock nul et absents du relevé : comptés « ERP seul ».'
    FROM faits_dernier_jour
    WHERE dans_referentiel
      AND statut = 'ERP_SEUL'
      AND qte_erp = 0

    UNION ALL

    -- 13. Lignes du relevé sans code article : écartées du rapprochement.
    SELECT
        'releve_sans_article', 'ALERTE', 'Source',
        CAST(COUNT(*) AS BIGINT), CAST(0 AS BIGINT),
        'Lignes du relevé logisticien sans code article : écartées du rapprochement.'
    FROM {catalog}.{schema}.v_src_hambach_stock_logisticien
    WHERE item_id IS NULL
)

SELECT
    controle,
    severite,
    domaine,
    valeur,
    seuil,
    valeur > seuil            AS en_anomalie,
    message,
    CURRENT_TIMESTAMP()       AS loaded_at
FROM controles;
