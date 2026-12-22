-- =============================================================================
-- 05 — dim_magasin_hambach : magasins suivis (grain : 1 ligne par magasin)
-- =============================================================================
-- Publiée dans l'application, qui y lit les libellés et l'emplacement ERP
-- comparé : l'écran n'a ainsi aucune valeur en dur à tenir synchrone avec la
-- configuration du job.
-- =============================================================================

CREATE OR REPLACE TABLE {catalog}.{schema}.dim_magasin_hambach
COMMENT 'Magasins suivis par le module MAF / Hambach : libellé, logisticien, emplacement ERP comparé, début d''historique.'
AS
SELECT
    magasin,
    magasin_libelle,
    logisticien,
    emplacement_erp,
    CAST(ordre AS INT)              AS ordre,
    DATE'{hambach_date_from}'       AS date_debut,
    CURRENT_TIMESTAMP()             AS loaded_at
FROM {catalog}.{schema}.v_src_hambach_magasin;
