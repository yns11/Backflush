"""Schéma Lakebase Postgres — source de vérité unique.

Le schéma est décrit ici de façon déclarative plutôt que dans un fichier ``.sql``
figé, pour trois raisons :

1. le job d'ingestion doit générer le MÊME DDL pour la table cible et pour la
   table de transit (« staging »), au suffixe près — un fichier SQL statique
   imposerait de dupliquer chaque définition ;
2. la liste ordonnée des colonnes pilote le ``COPY``, ce qui interdit tout
   décalage silencieux entre l'ordre des colonnes lues et écrites ;
3. le backend importe :data:`TABLES` pour valider les noms de colonnes exposés
   par l'API — un seul endroit à modifier quand le modèle évolue.

Le DDL réellement appliqué peut être imprimé à tout moment ::

    python -m src.jobs.lakebase_schema > schema.sql
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

#: Nom du schéma Postgres cible.
SCHEMA = "backflush"


@dataclass(frozen=True)
class Column:
    name: str
    pg_type: str
    #: ``True`` si la colonne fait partie de la clé primaire.
    primary_key: bool = False
    comment: str = ""


@dataclass(frozen=True)
class Index:
    #: Suffixe du nom de l'index ; le préfixe est le nom de la table.
    suffix: str
    #: Expression indexée, telle qu'elle sera écrite dans le ``CREATE INDEX``.
    expression: str
    method: str = "btree"


@dataclass(frozen=True)
class Table:
    name: str
    comment: str
    columns: Sequence[Column]
    indexes: Sequence[Index] = field(default_factory=tuple)
    #: Table Unity Catalog source (nom court dans le schéma gold).
    source: str = ""

    @property
    def column_names(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns)

    @property
    def primary_key(self) -> tuple[str, ...]:
        return tuple(column.name for column in self.columns if column.primary_key)


# ---------------------------------------------------------------------------
# Types réutilisés
# ---------------------------------------------------------------------------
QTY = "numeric(38,6)"      # quantités : marge large, l'ERP peut porter des KG à 6 décimales
MONEY = "numeric(20,6)"    # montants en euros
PCT = "numeric(12,4)"      # pourcentages
TS = "timestamptz"


# ---------------------------------------------------------------------------
# Dimensions
# ---------------------------------------------------------------------------
DIM_ARTICLE = Table(
    name="dim_article",
    source="dim_article",
    comment="Référentiel article : désignation, catégorie, groupe, programme, coût standard.",
    columns=(
        Column("item_id", "text", primary_key=True, comment="Référence article"),
        Column("item_name", "text"),
        Column("item_description", "text"),
        Column("categorie", "text"),
        Column("item_group_id", "text"),
        Column("item_group_label", "text"),
        Column("programme", "text"),
        Column("perimetre", "text", comment="Ligne de production du parent"),
        Column("type_produit", "text"),
        Column("std_cost_price", MONEY),
        Column("std_unit", "text"),
        Column("snapshot_date", TS),
        Column("loaded_at", TS),
    ),
    indexes=(
        Index("programme", "(programme)"),
        Index("perimetre", "(perimetre)"),
        Index("categorie", "(categorie)"),
        Index("groupe", "(item_group_id)"),
    ),
)

DIM_NOMENCLATURE = Table(
    name="dim_nomenclature",
    source="dim_nomenclature",
    comment="Nomenclature active aplatie : 1 ligne par (parent, composant).",
    columns=(
        Column("parent_itemid", "text", primary_key=True),
        Column("child_itemid", "text", primary_key=True),
        Column("bomid", "text"),
        Column("bom_version_name", "text"),
        Column("statut", "text"),
        Column("child_qty", QTY),
        Column("child_unitid", "text"),
        Column("parent_physical_stock", QTY),
        Column("child_physical_stock", QTY),
        Column("nb_lignes_bom", "integer"),
        Column("snapshot_date", TS),
        Column("loaded_at", TS),
    ),
    indexes=(Index("child", "(child_itemid)"),),
)

DIM_COEF_PERIMETRE = Table(
    name="dim_coef_perimetre",
    source="dim_coef_perimetre",
    comment="Coefficient BOM consolidé par (périmètre, composant) et uniformité.",
    columns=(
        Column("perimetre", "text", primary_key=True),
        Column("child_itemid", "text", primary_key=True),
        Column("programme", "text"),
        Column("nb_parents", "integer"),
        Column("child_qty_min", QTY),
        Column("child_qty_max", QTY),
        Column("child_qty", QTY),
        Column("is_coef_uniforme", "boolean"),
        Column("snapshot_date", TS),
        Column("loaded_at", TS),
    ),
    indexes=(Index("child", "(child_itemid)"),),
)


# ---------------------------------------------------------------------------
# Faits sources
# ---------------------------------------------------------------------------
FACT_PRODUCTION_PARENT = Table(
    name="fact_production_parent",
    source="fact_production_parent",
    comment="Production déclarée par article parent et semaine ISO.",
    columns=(
        Column("semaine_debut", "date", primary_key=True),
        Column("parent_itemid", "text", primary_key=True),
        Column("annee", "integer"),
        Column("semaine", "integer"),
        Column("parent_programme", "text"),
        Column("parent_perimetre", "text"),
        Column("parent_name", "text"),
        Column("parent_categorie", "text"),
        Column("qty_produite", QTY),
        Column("nb_transactions", "integer"),
        Column("premiere_date", TS),
        Column("derniere_date", TS),
        Column("loaded_at", TS),
    ),
    indexes=(
        Index("prog_semaine", "(parent_programme, semaine_debut)"),
        Index("parent", "(parent_itemid, semaine_debut)"),
    ),
)

FACT_CONSOMMATION_COMPOSANT = Table(
    name="fact_consommation_composant",
    source="fact_consommation_composant",
    comment="Consommation réelle de composants (backflush), nette des retours.",
    columns=(
        Column("semaine_debut", "date", primary_key=True),
        Column("parent_itemid", "text", primary_key=True),
        Column("child_itemid", "text", primary_key=True),
        Column("annee", "integer"),
        Column("semaine", "integer"),
        Column("parent_programme", "text"),
        Column("qty_consommee", QTY),
        Column("nb_transactions", "integer"),
        Column("nb_retours", "integer"),
        Column("premiere_date", TS),
        Column("derniere_date", TS),
        Column("loaded_at", TS),
    ),
    indexes=(
        Index("child", "(child_itemid, semaine_debut)"),
        Index("prog_semaine", "(parent_programme, semaine_debut)"),
    ),
)


# ---------------------------------------------------------------------------
# Fait principal
# ---------------------------------------------------------------------------
#: Expression indexée pour la recherche plein texte. Le repository DOIT utiliser
#: cette expression à l'identique pour que l'index trigramme soit retenu.
SEARCH_EXPRESSION = (
    "(coalesce(child_itemid,'') || ' ' || coalesce(child_name,'') || ' ' "
    "|| coalesce(parent_itemid,'') || ' ' || coalesce(parent_name,''))"
)

FACT_ECART_BACKFLUSH = Table(
    name="fact_ecart_backflush",
    source="fact_ecart_backflush",
    comment="Écarts de consommation composant. Grain : parent × composant × semaine ISO.",
    columns=(
        Column("semaine_debut", "date", primary_key=True),
        Column("parent_itemid", "text", primary_key=True),
        Column("child_itemid", "text", primary_key=True),
        Column("annee", "integer"),
        Column("semaine", "integer"),
        Column("parent_programme", "text"),
        Column("parent_perimetre", "text"),
        Column("parent_name", "text"),
        Column("parent_categorie", "text"),
        Column("child_name", "text"),
        Column("child_categorie", "text"),
        Column("child_programme", "text"),
        Column("child_unite", "text"),
        Column("coef_bom", QTY),
        Column("qty_parent_produite", QTY),
        Column("conso_reelle", QTY),
        Column("conso_theorique", QTY),
        Column("ecart_brut", QTY),
        Column("ecart_pct", PCT),
        Column("type_ecart", "text"),
        Column("statut_ligne", "text"),
        Column("child_cout_standard", MONEY),
        Column("ecart_valorise", MONEY),
        Column("is_coef_uniforme", "boolean"),
        Column("ecart_equivalent_produit", QTY),
        Column("nb_transactions_conso", "integer"),
        Column("nb_retours", "integer"),
        Column("loaded_at", TS),
    ),
    indexes=(
        Index("semaine", "(semaine_debut)"),
        Index("prog_semaine", "(parent_programme, semaine_debut)"),
        # Le périmètre est l'axe de la vue synthétique, filtrée sur une seule
        # ligne de production : sans cet index, chaque affichage balaie la table.
        Index("perim_semaine", "(parent_perimetre, semaine_debut)"),
        Index("child_semaine", "(child_itemid, semaine_debut)"),
        Index("parent_semaine", "(parent_itemid, semaine_debut)"),
        Index("cat_semaine", "(child_categorie, semaine_debut)"),
        Index("type_semaine", "(type_ecart, semaine_debut)"),
        # Tri par impact financier : très fréquent (« top écarts »).
        Index("impact", "(semaine_debut, (abs(ecart_valorise)) DESC)"),
        # Note : un index d'expression GIN exige une parenthèse EXTÉRIEURE en
        # plus de celles de l'expression → USING gin ((expr) gin_trgm_ops).
        Index("recherche", f"(({SEARCH_EXPRESSION}) gin_trgm_ops)", method="gin"),
    ),
)


# ---------------------------------------------------------------------------
# Agrégats
# ---------------------------------------------------------------------------
FACT_ECART_OF = Table(
    name="fact_ecart_of",
    source="fact_ecart_of",
    comment=(
        "Écarts de consommation par ordre de fabrication. "
        "Grain : OF × parent × composant × semaine ISO."
    ),
    columns=(
        Column("semaine_debut", "date", primary_key=True),
        Column("prod_id", "text", primary_key=True, comment="Ordre de fabrication (ProdId)"),
        Column("parent_itemid", "text", primary_key=True),
        Column("child_itemid", "text", primary_key=True),
        Column("annee", "integer"),
        Column("semaine", "integer"),
        Column("prod_bomid", "text"),
        Column("prod_date_cloture", TS),
        Column("prod_statut", "text"),
        Column("parent_programme", "text"),
        Column("parent_perimetre", "text"),
        Column("parent_name", "text"),
        Column("parent_categorie", "text"),
        Column("child_name", "text"),
        Column("child_categorie", "text"),
        Column("child_unite", "text"),
        Column("coef_bom", QTY),
        Column("qty_parent_produite", QTY),
        Column("conso_reelle", QTY),
        Column("conso_theorique", QTY),
        Column("ecart_brut", QTY),
        Column("ecart_pct", PCT),
        Column("type_ecart", "text"),
        Column("statut_ligne", "text"),
        Column("child_cout_standard", MONEY),
        Column("ecart_valorise", MONEY),
        Column("is_coef_uniforme", "boolean"),
        Column("ecart_equivalent_produit", QTY),
        Column("nb_transactions_conso", "integer"),
        Column("nb_retours", "integer"),
        Column("loaded_at", TS),
    ),
    indexes=(
        Index("semaine", "(semaine_debut)"),
        # L'usage premier de cette table est « montre-moi cet OF » : sans cet
        # index, retrouver un ordre de fabrication balaierait tout l'historique.
        Index("of", "(prod_id)"),
        Index("prog_semaine", "(parent_programme, semaine_debut)"),
        Index("perim_semaine", "(parent_perimetre, semaine_debut)"),
        Index("child_semaine", "(child_itemid, semaine_debut)"),
        Index("parent_semaine", "(parent_itemid, semaine_debut)"),
        Index("impact", "(semaine_debut, (abs(ecart_valorise)) DESC)"),
        Index("recherche", f"(({SEARCH_EXPRESSION}) gin_trgm_ops)", method="gin"),
    ),
)

AGG_ECART_HEBDO_PROGRAMME = Table(
    name="agg_ecart_hebdo_programme",
    source="agg_ecart_hebdo_programme",
    comment="Agrégat hebdomadaire par programme et périmètre (tendances, KPI, réconciliation).",
    columns=(
        Column("semaine_debut", "date", primary_key=True),
        Column("programme", "text", primary_key=True),
        Column("perimetre", "text", primary_key=True),
        Column("annee", "integer"),
        Column("semaine", "integer"),
        Column("nb_parents", "integer"),
        Column("nb_composants", "integer"),
        Column("nb_lignes", "integer"),
        Column("nb_lignes_avec_ecart", "integer"),
        Column("nb_lignes_hors_nomenclature", "integer"),
        Column("nb_lignes_sans_consommation", "integer"),
        Column("conso_theorique_totale", QTY),
        Column("conso_reelle_totale", QTY),
        Column("ecart_net", QTY),
        Column("non_consommation", QTY),
        Column("surconsommation", QTY),
        Column("ecart_valorise_total", MONEY),
        Column("non_consommation_valorisee", MONEY),
        Column("surconsommation_valorisee", MONEY),
        Column("ecart_valorise_absolu", MONEY),
        Column("loaded_at", TS),
    ),
    indexes=(Index("semaine", "(semaine_debut)"),),
)

AGG_ECART_COMPOSANT = Table(
    name="agg_ecart_composant",
    source="agg_ecart_composant",
    comment="Agrégat cumulé par composant, programme et périmètre parent (classements, alertes).",
    columns=(
        Column("child_itemid", "text", primary_key=True),
        Column("parent_programme", "text", primary_key=True),
        Column("parent_perimetre", "text", primary_key=True),
        Column("child_name", "text"),
        Column("child_categorie", "text"),
        Column("coef_bom", QTY),
        Column("coef_bom_max", QTY),
        Column("is_coef_uniforme", "boolean"),
        Column("nb_parents", "integer"),
        Column("nb_semaines_actives", "integer"),
        Column("nb_semaines_en_ecart", "integer"),
        Column("premiere_semaine", "date"),
        Column("derniere_semaine", "date"),
        Column("conso_theorique_totale", QTY),
        Column("conso_reelle_totale", QTY),
        Column("ecart_net", QTY),
        Column("non_consommation", QTY),
        Column("surconsommation", QTY),
        Column("ecart_pct_global", PCT),
        Column("type_ecart_dominant", "text"),
        Column("ecart_equivalent_produit_total", QTY),
        Column("child_cout_standard", MONEY),
        Column("ecart_valorise_total", MONEY),
        Column("ecart_valorise_absolu", MONEY),
        Column("loaded_at", TS),
    ),
    indexes=(Index("impact", "((abs(ecart_valorise_total)) DESC)"),),
)

DQ_CONTROLES = Table(
    name="dq_controles",
    source="dq_controles",
    comment="Résultat des contrôles qualité du modèle gold.",
    columns=(
        Column("controle", "text", primary_key=True),
        Column("severite", "text"),
        Column("domaine", "text"),
        Column("valeur", "bigint"),
        Column("seuil", "bigint"),
        Column("en_anomalie", "boolean"),
        Column("message", "text"),
        Column("loaded_at", TS),
    ),
)

#: Tables répliquées depuis Unity Catalog, dans l'ordre de publication.
TABLES: tuple[Table, ...] = (
    DIM_ARTICLE,
    DIM_NOMENCLATURE,
    DIM_COEF_PERIMETRE,
    FACT_PRODUCTION_PARENT,
    FACT_CONSOMMATION_COMPOSANT,
    FACT_ECART_BACKFLUSH,
    FACT_ECART_OF,
    AGG_ECART_HEBDO_PROGRAMME,
    AGG_ECART_COMPOSANT,
    DQ_CONTROLES,
)

TABLES_BY_NAME = {table.name: table for table in TABLES}


# ---------------------------------------------------------------------------
# Module « MAF / Hambach » — rapprochement stock ERP / relevé du logisticien
# ---------------------------------------------------------------------------
# Convention de nommage : toute table de ce module porte « hambach » dans son
# nom. L'application s'en sert pour séparer, dans le journal d'ingestion, ce qui
# relève de chaque module (voir ``Repository.fraicheur`` et
# ``app/server/hambach/depot.py``) ; un test la fait respecter.
DIM_MAGASIN_HAMBACH = Table(
    name="dim_magasin_hambach",
    source="dim_magasin_hambach",
    comment="Magasins suivis à Hambach : libellé, logisticien, emplacement ERP comparé.",
    columns=(
        Column("magasin", "text", primary_key=True, comment="Code du magasin"),
        Column("magasin_libelle", "text"),
        Column("logisticien", "text", comment="Nom affiché de la source du relevé"),
        Column("emplacement_erp", "text", comment="Emplacement ERP comparé au relevé"),
        Column("ordre", "integer"),
        Column("date_debut", "date", comment="Premier jour de stock analysé"),
        Column("loaded_at", TS),
    ),
)

FACT_STOCK_HAMBACH = Table(
    name="fact_stock_hambach",
    source="fact_stock_hambach",
    comment=(
        "Rapprochement quotidien du stock ERP (photo J-1) et du relevé du "
        "logisticien (J) : 1 ligne par jour de stock, magasin et article."
    ),
    columns=(
        Column("stock_date", "date", primary_key=True, comment="Jour de stock J"),
        Column("magasin", "text", primary_key=True),
        Column("item_id", "text", primary_key=True),
        Column("item_name", "text"),
        Column("categorie", "text"),
        Column("programme", "text"),
        Column("unite", "text"),
        Column("cout_standard", MONEY),
        Column("dans_referentiel", "boolean", comment="FALSE : absent de la base article"),
        Column("qte_erp", QTY, comment="Photo ERP de J-1 ; NULL si l'article n'y figure pas"),
        Column("qte_logistique", QTY, comment="Relevé de J ; NULL si l'article n'y figure pas"),
        Column("ecart", QTY, comment="Logisticien − ERP, côté absent compté 0"),
        Column("statut", "text", comment="CONCORDANT | ECART | ERP_SEUL | LOGISTIQUE_SEUL"),
        Column("qte_commune", QTY),
        Column("qte_max", QTY),
        Column("ecart_valorise", "numeric(38,6)", comment="Écart × coût standard"),
        Column("statut_veille", "text", comment="Statut au jour de stock précédent"),
        Column("jours_en_ecart", "integer", comment="Jours de stock consécutifs en écart"),
        Column("loaded_at", TS),
    ),
    indexes=(
        # Historique d'un article et synthèse par article sur une période.
        Index("article", "(magasin, item_id, stock_date)"),
        # Lignes d'un jour : la clé primaire commence par la date, mais les
        # filtres de l'écran portent d'abord sur le magasin.
        Index("jour", "(magasin, stock_date, statut)"),
    ),
)

DQ_STOCK_HAMBACH_JOUR = Table(
    name="dq_stock_hambach_jour",
    source="dq_stock_hambach_jour",
    comment="Couverture quotidienne des sources : relevé logisticien et photo ERP J-1.",
    columns=(
        Column("stock_date", "date", primary_key=True),
        Column("magasin", "text", primary_key=True),
        Column("jour_ouvre", "boolean"),
        Column("releve_logistique", "boolean"),
        Column("photo_erp", "boolean"),
        Column("nb_articles_logistique", "bigint"),
        Column("nb_articles_erp", "bigint"),
        Column("nb_hors_referentiel", "bigint"),
        Column("nb_doublons_erp", "bigint"),
        Column("nb_doublons_erp_divergents", "bigint"),
        Column("loaded_at", TS),
    ),
)

# Même contrat de colonnes que ``dq_controles`` : le job lit les deux tables
# avec le même code, et l'application les affiche avec le même composant.
DQ_CONTROLES_HAMBACH = replace(
    DQ_CONTROLES,
    name="dq_controles_hambach",
    source="dq_controles_hambach",
    comment="Résultat des contrôles qualité du module MAF / Hambach.",
)

TABLES_HAMBACH: tuple[Table, ...] = (
    DIM_MAGASIN_HAMBACH,
    FACT_STOCK_HAMBACH,
    DQ_STOCK_HAMBACH_JOUR,
    DQ_CONTROLES_HAMBACH,
)

#: Tables publiées, par module — la valeur de ``--module`` des deux jobs.
#: :data:`TABLES` reste la liste du seul backflush : c'est elle que le reste du
#: code a toujours désignée par ce nom.
TABLES_PAR_MODULE: dict[str, tuple[Table, ...]] = {
    "backflush": TABLES,
    "hambach": TABLES_HAMBACH,
}

#: Toutes les tables publiées, tous modules confondus.
TOUTES_TABLES: tuple[Table, ...] = tuple(
    table for tables in TABLES_PAR_MODULE.values() for table in tables
)


# ---------------------------------------------------------------------------
# Table de supervision de l'ingestion (alimentée par le job, pas répliquée)
# ---------------------------------------------------------------------------
META_INGESTION = Table(
    name="meta_ingestion",
    source="",
    comment="Journal d'ingestion : une ligne par table et par exécution réussie.",
    columns=(
        Column("table_name", "text", primary_key=True),
        Column("source_table", "text"),
        Column("row_count", "bigint"),
        Column("started_at", TS),
        Column("ended_at", TS),
        Column("duration_ms", "bigint"),
        Column("status", "text"),
        Column("error_message", "text"),
        Column("run_id", "text"),
        Column("gold_loaded_at", TS),
    ),
)


# ---------------------------------------------------------------------------
# Tables de PARAMÉTRAGE — écrites par l'application, jamais par l'ingestion
# ---------------------------------------------------------------------------
# Ces deux tables portent les arbitrages du key-user : quelles références sortir
# de l'analyse, quelles lignes de nomenclature désactiver ou corriger. Elles
# sont d'une autre nature que les précédentes :
#
# * elles ne viennent pas d'Unity Catalog et n'y retournent pas ;
# * elles survivent à l'ingestion. Le job publie ses tables par bascule
#   (DROP + RENAME) : une table de paramétrage prise dans ce mécanisme perdrait
#   son contenu à chaque exécution nocturne. Elles sont donc créées en
#   ``IF NOT EXISTS`` et jamais remplacées ;
# * elles sont les SEULES sur lesquelles l'application a le droit d'écrire.
#
# Leur effet est appliqué à la lecture (voir ``app/server/data/faits.py``), pas
# par recalcul du modèle : un arbitrage doit être visible immédiatement, et
# réversible sans relancer un job de quarante minutes.
PARAM_ARTICLE_EXCLU = Table(
    name="param_article_exclu",
    source="",
    comment="Références exclues de l'analyse des écarts, par décision du key-user.",
    columns=(
        Column("item_id", "text", primary_key=True),
        Column("motif", "text", comment="Justification — un arbitrage sans motif est un mystère."),
        Column("modifie_par", "text"),
        Column("modifie_le", TS),
    ),
)

PARAM_NOMENCLATURE = Table(
    name="param_nomenclature",
    source="",
    comment="Surcharges de nomenclature : lignes désactivées ou coefficient corrigé.",
    columns=(
        Column("parent_itemid", "text", primary_key=True),
        Column("child_itemid", "text", primary_key=True),
        Column("active", "boolean", comment="FALSE : la ligne sort du calcul d'écart."),
        Column(
            "coef_bom", QTY,
            comment="Coefficient de substitution. NULL : celui de la nomenclature est conservé.",
        ),
        Column("motif", "text"),
        Column("modifie_par", "text"),
        Column("modifie_le", TS),
    ),
)

PARAM_DOUANE = Table(
    name="param_douane",
    source="",
    comment=(
        "Paramétrage du module « Gestion Douane » : un document JSON par clé "
        "(adresses, désignations, poids, codes douaniers, gabarit du courriel)."
    ),
    columns=(
        Column("cle", "text", primary_key=True),
        Column(
            "valeur", "jsonb",
            comment="Document validé par l'application avant écriture — jamais édité à la main.",
        ),
        Column("modifie_par", "text"),
        Column("modifie_le", TS),
    ),
)

#: Tables de paramétrage, dans l'ordre de création.
TABLES_PARAM: tuple[Table, ...] = (PARAM_ARTICLE_EXCLU, PARAM_NOMENCLATURE, PARAM_DOUANE)


# ---------------------------------------------------------------------------
# Génération du DDL
# ---------------------------------------------------------------------------
def qualified(name: str, *, schema: str = SCHEMA) -> str:
    return f'"{schema}"."{name}"'


def create_schema_sql(schema: str = SCHEMA) -> str:
    return f'CREATE SCHEMA IF NOT EXISTS "{schema}";'


def create_table_sql(table: Table, *, name: str | None = None, schema: str = SCHEMA) -> str:
    """DDL de création d'une table (ou de sa version de transit via ``name``)."""
    physical_name = name or table.name
    lines = [f'    "{col.name}" {col.pg_type}' for col in table.columns]
    if table.primary_key:
        keys = ", ".join(f'"{key}"' for key in table.primary_key)
        # Le nom de la contrainte suit le nom physique : deux tables (cible et
        # transit) ne peuvent pas porter le même nom de contrainte.
        lines.append(f'    CONSTRAINT "{physical_name}_pkey" PRIMARY KEY ({keys})')
    body = ",\n".join(lines)
    return f'CREATE TABLE {qualified(physical_name, schema=schema)} (\n{body}\n);'


def create_param_table_sql(table: Table, *, schema: str = SCHEMA) -> str:
    """DDL **idempotent** d'une table de paramétrage.

    ``IF NOT EXISTS`` n'est pas une commodité : ces tables portent des décisions
    saisies à la main, qu'aucune source ne pourrait reconstruire. Les recréer
    reviendrait à les effacer.
    """
    return create_table_sql(table, schema=schema).replace(
        "CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1
    )


def create_indexes_sql(table: Table, *, name: str | None = None, schema: str = SCHEMA) -> list[str]:
    physical_name = name or table.name
    return [
        f'CREATE INDEX "ix_{physical_name}_{index.suffix}" '
        f"ON {qualified(physical_name, schema=schema)} "
        f"USING {index.method} {index.expression};"
        for index in table.indexes
    ]


def comment_sql(table: Table, *, name: str | None = None, schema: str = SCHEMA) -> str:
    physical_name = name or table.name
    escaped = table.comment.replace("'", "''")
    return f"COMMENT ON TABLE {qualified(physical_name, schema=schema)} IS '{escaped}';"


def full_ddl(schema: str = SCHEMA) -> str:
    """DDL complet, à des fins de documentation et de revue."""
    parts: list[str] = [
        "-- Généré par src/jobs/lakebase_schema.py — ne pas éditer à la main.",
        create_schema_sql(schema),
        "CREATE EXTENSION IF NOT EXISTS pg_trgm;",
        "",
    ]
    for table in (*TOUTES_TABLES, META_INGESTION):
        parts.append(create_table_sql(table, schema=schema))
        parts.append(comment_sql(table, schema=schema))
        parts.extend(create_indexes_sql(table, schema=schema))
        parts.append("")
    parts.append("-- Paramétrage : créé si absent, jamais remplacé.")
    for table in TABLES_PARAM:
        parts.append(create_param_table_sql(table, schema=schema))
        parts.append(comment_sql(table, schema=schema))
        parts.append("")
    return "\n".join(parts)


if __name__ == "__main__":  # pragma: no cover
    print(full_ddl())
