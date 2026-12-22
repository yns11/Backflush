-- =============================================================================
-- 01 — Module « MAF / Hambach » : couche d'abstraction des sources
-- =============================================================================
-- OBJECTIF : concentrer en UN SEUL FICHIER toutes les hypothèses de nommage sur
-- les tables lues par le module. Si le relevé du logisticien ou la photo de
-- stock ERP change de nom ou de colonne, seules ces vues changent.
--
-- Ce que compare le module : pour un jour de stock J, le relevé du logisticien
-- daté de J et la photo de stock ERP de J-1 sur l'emplacement du magasin.
--
-- AJOUTER UN MAGASIN (par exemple un magasin avancé fournisseur) :
--   1. une ligne dans `v_src_hambach_magasin` ;
--   2. ses lignes de relevé dans `v_src_hambach_stock_logisticien`, par un
--      UNION ALL portant le code du magasin ;
--   3. rien d'autre : la photo ERP se rattache au magasin par son code
--      d'emplacement, et tout l'aval (table de faits, contrôles, application)
--      est déjà au grain du magasin.
--
-- Placeholders :
--   {catalog} {schema}                    cible (schéma gold de l'application)
--   {hambach_catalog} {hambach_schema}    relevé du logisticien
--   {silver_catalog} {silver_schema}      photo de stock ERP
--   {hambach_emplacement}                 emplacement ERP du stock délesté
--   {hambach_date_from}                   premier jour de stock analysé
-- =============================================================================

-- --- Magasins suivis ---------------------------------------------------------
CREATE OR REPLACE VIEW {catalog}.{schema}.v_src_hambach_magasin
COMMENT 'Magasins suivis par le module MAF / Hambach : code, libellé, logisticien et emplacement ERP correspondant.'
AS
SELECT magasin, magasin_libelle, logisticien, emplacement_erp, ordre
FROM VALUES
    ('DELESTAGE', 'Stock délesté', 'Eurologistique', '{hambach_emplacement}', 1)
    AS magasins(magasin, magasin_libelle, logisticien, emplacement_erp, ordre);

-- --- Relevé de stock du logisticien -------------------------------------------
-- Une ligne par ligne du relevé : un même article peut y figurer plusieurs fois
-- le même jour (plusieurs palettes, plusieurs lots) ; la somme est faite en
-- aval. Les lignes sans code article sont conservées ici pour que le contrôle
-- qualité puisse les compter ; la table de faits les écarte.
CREATE OR REPLACE VIEW {catalog}.{schema}.v_src_hambach_stock_logisticien
COMMENT 'Relevé de stock du logisticien (Eurologistique), normalisé : magasin, jour de stock, article, quantité.'
AS
SELECT
    'DELESTAGE'                              AS magasin,
    CAST(s.`date`     AS DATE)               AS stock_date,
    CAST(s.article    AS STRING)             AS item_id,
    CAST(s.`quantité` AS DECIMAL(38, 6))     AS qte
FROM {hambach_catalog}.{hambach_schema}.stock_hambach AS s
WHERE s.`date` >= DATE'{hambach_date_from}';

-- --- Photo de stock ERP -------------------------------------------------------
-- Une ligne par ligne de la photo quotidienne. La photo contient parfois des
-- lignes répétées pour un même article : le dédoublonnage (une valeur par
-- article et par photo) est fait en aval, et mesuré par les contrôles qualité.
-- La borne basse recule d'un jour : le jour de stock J lit la photo de J-1.
CREATE OR REPLACE VIEW {catalog}.{schema}.v_src_hambach_stock_erp
COMMENT 'Photo quotidienne du stock physique ERP sur les emplacements des magasins suivis.'
AS
SELECT
    m.magasin                                   AS magasin,
    CAST(s.snapshot_date  AS DATE)              AS snapshot_date,
    CAST(s.item_id        AS STRING)            AS item_id,
    CAST(s.stock_physique AS DECIMAL(38, 6))    AS qte
FROM {silver_catalog}.{silver_schema}.stock_snapshot AS s
JOIN {catalog}.{schema}.v_src_hambach_magasin AS m
  ON m.emplacement_erp = s.emplacement
WHERE s.snapshot_date >= DATE_SUB(DATE'{hambach_date_from}', 1);
