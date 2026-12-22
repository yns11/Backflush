"""Job ❶ — Construction d'un modèle gold dans Unity Catalog.

Exécute, dans l'ordre lexicographique, les fichiers SQL d'un **module** après
substitution des placeholders. À la fin, lit la table de contrôles du module et
échoue si un contrôle de sévérité ``ERREUR`` est en anomalie : mieux vaut un job
rouge qu'un tableau de bord faux.

Deux modules, un seul script (voir :data:`MODULES`) :

* ``backflush`` — écarts de consommation composant, ``src/sql/gold/`` ;
* ``hambach``   — rapprochement du stock ERP et du relevé du logisticien pour
  les magasins gérés à Hambach, ``src/sql/hambach/``.

Chaque module a sa tâche dans le job : ils partagent le schéma cible et le
référentiel article, pas leurs pannes. Une colonne renommée dans le relevé du
logisticien ne doit pas priver l'atelier de ses écarts de backflush.

Exemple d'appel (tâche ``spark_python_task``) ::

    python -m src.jobs.build_gold \
        --catalog emotors_data_champions --schema backflush \
        --bronze-catalog emotors_data_platform --bronze-schema bronze_erp \
        --silver-catalog emotors_data_champions --silver-schema silver_erp_ye \
        --date-from 2026-03-30 --seuil-conformite 0.5

    python -m src.jobs.build_gold --module hambach \
        --hambach-catalog emotors_data_champions --hambach-schema bronze_erp_ye \
        --hambach-emplacement B06HAMBACH --hambach-date-from 2026-09-16
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import NamedTuple


def _amorcer_chemin_projet() -> Path:
    """Place la racine du projet dans ``sys.path`` et la retourne.

    Une tâche ``spark_python_task`` n'exécute pas un paquet : Databricks lit le
    fichier et l'évalue, sans que la racine du bundle figure dans ``sys.path``.
    Sans cette amorce, ``from src.jobs...`` échoue par ``ModuleNotFoundError``,
    alors que le même script fonctionne en local via ``python -m``.

    Trois pistes sont essayées, car aucune n'est disponible dans tous les modes
    d'exécution : ``__file__`` n'est pas défini quand le code est évalué dans
    des globales de notebook, et ``sys.argv[0]`` ne l'est pas partout non plus.
    Chaque piste est remontée jusqu'au dossier contenant ``src/jobs/sqlutil.py``,
    ce qui identifie la racine sans dépendre d'une profondeur de répertoire.
    """
    candidats: list[Path] = []
    fichier = globals().get("__file__")
    if fichier:
        candidats.append(Path(fichier).resolve())
    if sys.argv and sys.argv[0]:
        candidats.append(Path(sys.argv[0]).resolve())
    candidats.append(Path.cwd().resolve())

    for candidat in candidats:
        for base in (candidat, *candidat.parents):
            if (base / "src" / "jobs" / "sqlutil.py").is_file():
                if str(base) not in sys.path:
                    sys.path.insert(0, str(base))
                return base

    raise RuntimeError(
        "Racine du projet introuvable : aucun dossier parent ne contient "
        "src/jobs/sqlutil.py. Vérifiez que le bundle a bien été synchronisé "
        f"en entier (pistes explorées : {[str(c) for c in candidats]})."
    )


RACINE = _amorcer_chemin_projet()

from src.jobs.sqlutil import (  # noqa: E402 — l'amorce ci-dessus doit précéder l'import
    render_template,
    split_statements,
    validate_code,
    validate_identifier,
    validate_iso_date,
    validate_number,
)

LOGGER = logging.getLogger("backflush.build_gold")

#: Répertoire des scripts SQL du module backflush, résolu depuis la racine détectée.
SQL_DIR = RACINE / "src" / "sql" / "gold"

#: Répertoire des scripts SQL du module MAF / Hambach.
SQL_DIR_HAMBACH = RACINE / "src" / "sql" / "hambach"

#: Colonnes que `01_src_views.sql` lit dans chaque table source.
#:
#: Cette liste EST le contrat avec l'ERP. Elle est vérifiée avant d'exécuter
#: quoi que ce soit, pour deux raisons :
#:
#: 1. Un nom de colonne divergent ne se découvre sinon qu'à l'exécution, une
#:    erreur à la fois — chaque correction demandant un nouveau cycle complet de
#:    déploiement et de relance. Le contrôle préalable les remonte TOUTES d'un
#:    coup, avec la liste des colonnes réellement disponibles.
#: 2. Elle documente, en un seul endroit, ce que ce modèle attend de l'amont.
#:
#: Toute modification ici doit rester synchrone avec `01_src_views.sql`.
COLONNES_SOURCE: dict[str, tuple[str, ...]] = {
    "bronze.invent_trans": (
        "inventtransorigin", "itemid", "qty", "datephysical", "dataareaid",
        "isdelete", "deleted_at",
    ),
    "bronze.invent_trans_origin": (
        "recid", "referencecategory", "referenceid", "itemid", "dataareaid",
        "isdelete",
    ),
    "bronze.prod_table": (
        "prodid", "itemid", "bomid", "prodstatus", "finisheddate", "dataareaid",
        "isdelete",
    ),
    "silver.silver_bom": (
        "bomid", "parent_itemid", "bom_version_name", "statut", "child_itemid",
        "child_qty", "child_unitid", "parent_physical_stock", "child_physical_stock",
    ),
    "silver.silver_base_article": (
        "item_id", "item_name", "item_description", "categorie", "item_group_id",
        "item_group_label", "programme", "std_cost_price", "std_unit",
        "silver_refreshed_at", "product_recid", "product_modified_at", "product_created_at",
    ),
    # Rattachement parent → ligne de production, l'axe « périmètre » de l'app.
    "silver.produits_fabriques": (
        "ref_parent", "item_name", "type", "ligne_de_prod",
    ),
}


#: Colonnes que `src/sql/hambach/` lit dans ses sources.
#:
#: Même contrat que :data:`COLONNES_SOURCE`, pour le module MAF / Hambach. Trois
#: origines : le relevé du logisticien (``hambach``), la photo de stock ERP
#: (``silver``) et le référentiel article du modèle gold lui-même (``gold``),
#: que ce module lit au lieu de le reconstruire.
COLONNES_SOURCE_HAMBACH: dict[str, tuple[str, ...]] = {
    "hambach.stock_hambach": ("date", "article", "quantité"),
    "silver.stock_snapshot": ("snapshot_date", "item_id", "stock_physique", "emplacement"),
    "gold.dim_article": (
        "item_id", "item_name", "categorie", "programme", "std_cost_price", "std_unit",
    ),
}


class Module(NamedTuple):
    """Un modèle gold autonome : ses scripts, son contrat de source, ses sorties.

    ``NamedTuple`` et non ``@dataclass`` : ce fichier est évalué par ``exec``
    dans des globales de notebook, sans être enregistré dans ``sys.modules``.
    Avec les annotations différées, ``@dataclass`` y cherche le module de la
    classe et échoue à l'import — avant la première ligne du traitement.
    """

    cle: str
    libelle: str
    #: Répertoire des scripts SQL, exécutés dans l'ordre lexicographique.
    repertoire_sql: Path
    #: Contrat de schéma vérifié avant toute exécution.
    colonnes_source: Mapping[str, tuple[str, ...]]
    #: Tables produites, dans l'ordre de lecture attendu par l'aval.
    tables_publiees: tuple[str, ...]
    #: Table de contrôles lue en fin d'exécution (même contrat pour tous).
    table_dq: str
    #: Où corriger quand le schéma source a changé — repris dans le message d'erreur.
    ou_corriger: str
    #: Complément du message d'échec sur contrôle bloquant.
    aide_dq: str = ""


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--module",
        choices=tuple(MODULES),
        default="backflush",
        help="Modèle à construire. Défaut : backflush.",
    )
    parser.add_argument("--catalog", default="emotors_data_champions")
    parser.add_argument("--schema", default="backflush")
    parser.add_argument("--bronze-catalog", default="emotors_data_platform")
    parser.add_argument("--bronze-schema", default="bronze_erp")
    parser.add_argument("--silver-catalog", default="emotors_data_champions")
    parser.add_argument("--silver-schema", default="silver_erp_ye")
    parser.add_argument(
        "--date-from",
        default="2026-03-30",
        help="Début de l'historique analysé (AAAA-MM-JJ). Défaut : 30 mars 2026.",
    )
    parser.add_argument(
        "--seuil-conformite",
        type=float,
        default=0.5,
        help="Tolérance en unités au-delà de laquelle une ligne n'est plus conforme.",
    )
    parser.add_argument(
        "--seuil-dq-pct",
        type=float,
        default=5.0,
        help=(
            "Matérialité des contrôles de couverture, en %%. Au-delà de cette part "
            "de lignes ou de production non couverte par le référentiel ou la "
            "nomenclature, le job échoue. Défaut : 5 %%."
        ),
    )
    parser.add_argument(
        "--company-predicate",
        default="1 = 1",
        help=(
            "Prédicat SQL de filtrage société D365, appliqué aux vues source. "
            "Exemple : \"dataareaid IN ('YE01','YE02')\". Non paramétrable par "
            "un utilisateur final : la valeur vient de la configuration du job."
        ),
    )
    parser.add_argument(
        "--hambach-catalog",
        default="emotors_data_champions",
        help="Catalogue du relevé de stock du logisticien (module hambach).",
    )
    parser.add_argument("--hambach-schema", default="bronze_erp_ye")
    parser.add_argument(
        "--hambach-emplacement",
        default="B06HAMBACH",
        help="Emplacement ERP du stock délesté, comparé au relevé du logisticien.",
    )
    parser.add_argument(
        "--hambach-date-from",
        default="2026-09-16",
        help="Premier jour de stock analysé par le module hambach (AAAA-MM-JJ).",
    )
    parser.add_argument(
        "--fail-on-dq-error",
        action="store_true",
        default=True,
        help="Échouer si un contrôle qualité de sévérité ERREUR est en anomalie.",
    )
    parser.add_argument(
        "--no-fail-on-dq-error",
        dest="fail_on_dq_error",
        action="store_false",
        help="Journaliser les anomalies ERREUR sans faire échouer le job.",
    )
    return parser


def build_sql_params(args: argparse.Namespace) -> dict[str, str]:
    """Valide les paramètres et produit le dictionnaire de substitution.

    Les identifiants ne peuvent pas être liés par le driver SQL : ils sont
    interpolés. La validation stricte ci-dessous est donc la seule barrière
    contre une injection via la configuration du job.
    """
    return {
        "catalog": validate_identifier(args.catalog, label="catalog"),
        "schema": validate_identifier(args.schema, label="schema"),
        "bronze_catalog": validate_identifier(args.bronze_catalog, label="bronze_catalog"),
        "bronze_schema": validate_identifier(args.bronze_schema, label="bronze_schema"),
        "silver_catalog": validate_identifier(args.silver_catalog, label="silver_catalog"),
        "silver_schema": validate_identifier(args.silver_schema, label="silver_schema"),
        "date_from": validate_iso_date(args.date_from, label="date_from"),
        "seuil_conformite": validate_number(args.seuil_conformite, label="seuil_conformite"),
        "seuil_dq_pct": validate_number(args.seuil_dq_pct, label="seuil_dq_pct"),
        "hambach_catalog": validate_identifier(args.hambach_catalog, label="hambach_catalog"),
        "hambach_schema": validate_identifier(args.hambach_schema, label="hambach_schema"),
        # Interpolé comme LITTÉRAL (entre quotes) : validé comme code, pas
        # comme identifiant — un emplacement peut commencer par un chiffre.
        "hambach_emplacement": validate_code(
            args.hambach_emplacement, label="hambach_emplacement"
        ),
        "hambach_date_from": validate_iso_date(
            args.hambach_date_from, label="hambach_date_from"
        ),
        # Non validable syntaxiquement : documenté comme paramètre d'exploitation,
        # jamais alimenté par une saisie utilisateur.
        "company_predicate": args.company_predicate,
    }


def list_sql_files(directory: Path = SQL_DIR) -> list[Path]:
    """Retourne les scripts SQL triés par préfixe numérique (ordre de dépendance)."""
    files = sorted(directory.glob("*.sql"))
    if not files:
        raise FileNotFoundError(f"Aucun script SQL trouvé dans {directory}")
    return files


def _prefixes_sources(params: Mapping[str, str]) -> dict[str, str]:
    """Schéma qualifié de chaque origine citée dans un contrat de source.

    Une origine dont les paramètres ne sont pas fournis est simplement absente :
    le contrôle n'exige que celles que le contrat du module utilise.
    """
    origines = {
        "bronze": ("bronze_catalog", "bronze_schema"),
        "silver": ("silver_catalog", "silver_schema"),
        "hambach": ("hambach_catalog", "hambach_schema"),
        "gold": ("catalog", "schema"),
    }
    return {
        origine: f"{params[catalogue]}.{params[schema]}"
        for origine, (catalogue, schema) in origines.items()
        if catalogue in params and schema in params
    }


def verifier_colonnes_source(
    spark,
    params: Mapping[str, str],
    colonnes_source: Mapping[str, tuple[str, ...]] | None = None,
    *,
    ou_corriger: str | None = None,
) -> None:
    """Vérifie que chaque table source expose les colonnes attendues.

    Échoue AVANT toute exécution, en listant d'un seul coup toutes les
    divergences et les colonnes réellement disponibles. Sans ce contrôle, un
    nom de colonne différent ne se découvre qu'à l'exécution, une erreur à la
    fois, chacune coûtant un cycle complet de déploiement et de relance.

    :param colonnes_source: contrat à vérifier ; par défaut celui du backflush.
    :param ou_corriger: fichiers à modifier, rappelés dans le message d'erreur.
    """
    colonnes_source = COLONNES_SOURCE if colonnes_source is None else colonnes_source
    ou_corriger = ou_corriger or MODULES["backflush"].ou_corriger
    prefixes = _prefixes_sources(params)

    anomalies: list[str] = []
    for reference, attendues in colonnes_source.items():
        origine, table = reference.split(".", 1)
        fqn = f"{prefixes[origine]}.{table}"
        try:
            disponibles = {nom.lower() for nom in spark.table(fqn).columns}
        except Exception as exc:  # table absente, droits manquants, catalogue inconnu…
            anomalies.append(f"  • {fqn} : table illisible — {str(exc).splitlines()[0]}")
            continue

        manquantes = [nom for nom in attendues if nom.lower() not in disponibles]
        if manquantes:
            anomalies.append(
                f"  • {fqn}\n"
                f"      colonnes manquantes : {', '.join(manquantes)}\n"
                f"      colonnes disponibles : {', '.join(sorted(disponibles))}"
            )

    if anomalies:
        raise RuntimeError(
            "Le schéma des sources ne correspond pas à ce que le modèle attend :\n"
            + "\n".join(anomalies)
            + f"\n\nCorrigez {ou_corriger} — ce sont les deux seuls endroits qui "
              "connaissent le nommage de l'amont."
        )

    LOGGER.info("Contrôle du schéma source : %d table(s) conformes.", len(colonnes_source))


def run(spark, args: argparse.Namespace) -> dict[str, int]:
    """Exécute la construction complète et retourne le nombre de lignes par table."""
    module = MODULES[getattr(args, "module", "backflush")]
    params = build_sql_params(args)
    LOGGER.info(
        "Module « %s » : construction dans %s.%s", module.libelle,
        params["catalog"], params["schema"],
    )

    verifier_colonnes_source(
        spark, params, module.colonnes_source, ou_corriger=module.ou_corriger
    )

    for sql_file in list_sql_files(module.repertoire_sql):
        statements = split_statements(render_template(sql_file.read_text(encoding="utf-8"), params))
        LOGGER.info("→ %s (%d instruction(s))", sql_file.name, len(statements))
        for statement in statements:
            spark.sql(statement)

    counts = _collect_row_counts(spark, params, module.tables_publiees)
    for table, count in counts.items():
        LOGGER.info("   %-32s %10d ligne(s)", table, count)

    _check_data_quality(spark, params, module, fail_on_error=args.fail_on_dq_error)
    return counts


# Tables publiées, dans l'ordre de lecture attendu par l'aval.
PUBLISHED_TABLES = (
    "dim_article",
    "dim_nomenclature",
    "dim_coef_perimetre",
    "fact_production_parent",
    "fact_consommation_composant",
    "fact_ecart_backflush",
    "fact_ecart_of",
    "agg_ecart_hebdo_programme",
    "agg_ecart_composant",
    "dq_controles",
    "dq_articles_hors_referentiel",
    "dq_parents_sans_nomenclature",
)


#: Tables du module MAF / Hambach.
PUBLISHED_TABLES_HAMBACH = (
    "dim_magasin_hambach",
    "fact_stock_hambach",
    "dq_stock_hambach_jour",
    "dq_controles_hambach",
)

#: Modules constructibles, par clé (valeur de ``--module``).
#:
#: Ajouter un module = un répertoire SQL, un contrat de source, une entrée ici,
#: une tâche dans ``resources/backflush_pipeline.job.yml`` et ses tables dans
#: ``lakebase_schema.TABLES_PAR_MODULE``.
MODULES: dict[str, Module] = {
    "backflush": Module(
        cle="backflush",
        libelle="écarts de consommation backflush",
        repertoire_sql=SQL_DIR,
        colonnes_source=COLONNES_SOURCE,
        tables_publiees=PUBLISHED_TABLES,
        table_dq="dq_controles",
        ou_corriger=(
            "les vues d'abstraction dans src/sql/gold/01_src_views.sql et la liste "
            "COLONNES_SOURCE de src/jobs/build_gold.py"
        ),
        aide_dq=(
            "Références concernées : tables dq_articles_hors_referentiel et "
            "dq_parents_sans_nomenclature du même schéma.\n\n"
            "Si la couverture est structurellement incomplète et assumée, "
            "relever --seuil-dq-pct. En dernier recours, --no-fail-on-dq-error "
            "publie malgré tout, en sachant que les chiffres sont partiels."
        ),
    ),
    "hambach": Module(
        cle="hambach",
        libelle="MAF / Hambach — stock ERP et relevé du logisticien",
        repertoire_sql=SQL_DIR_HAMBACH,
        colonnes_source=COLONNES_SOURCE_HAMBACH,
        tables_publiees=PUBLISHED_TABLES_HAMBACH,
        table_dq="dq_controles_hambach",
        ou_corriger=(
            "les vues d'abstraction dans src/sql/hambach/01_src_views.sql et la liste "
            "COLONNES_SOURCE_HAMBACH de src/jobs/build_gold.py"
        ),
        aide_dq=(
            "Couverture jour par jour : table dq_stock_hambach_jour du même schéma.\n\n"
            "Lakebase conserve la dernière version publiée : l'application reste "
            "consultable, sur des données de la veille."
        ),
    ),
}


def _collect_row_counts(
    spark, params: Mapping[str, str], tables: tuple[str, ...] = PUBLISHED_TABLES
) -> dict[str, int]:
    counts: dict[str, int] = {}
    for table in tables:
        fqn = f"{params['catalog']}.{params['schema']}.{table}"
        counts[table] = spark.sql(f"SELECT COUNT(*) AS n FROM {fqn}").collect()[0]["n"]
    return counts


def _check_data_quality(
    spark, params: Mapping[str, str], module: Module, *, fail_on_error: bool
) -> None:
    fqn = f"{params['catalog']}.{params['schema']}.{module.table_dq}"
    rows = spark.sql(
        f"SELECT controle, severite, valeur, seuil, message FROM {fqn} "
        f"WHERE en_anomalie ORDER BY severite, controle"
    ).collect()

    if not rows:
        LOGGER.info("Contrôles qualité : aucune anomalie.")
        return

    blocking = [row for row in rows if row["severite"] == "ERREUR"]
    for row in rows:
        LOGGER.warning(
            "[%s] %s = %s — %s", row["severite"], row["controle"], row["valeur"], row["message"]
        )

    if blocking and fail_on_error:
        detail = "\n".join(
            f"  • {row['controle']} = {row['valeur']} (seuil {row['seuil']}) — {row['message']}"
            for row in blocking
        )
        raise RuntimeError(
            "Contrôles qualité bloquants en anomalie :\n"
            + detail
            + f"\n\nTous les contrôles : SELECT * FROM {fqn} ORDER BY severite;"
            + (f"\n{module.aide_dq}" if module.aide_dq else "")
        )


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s",
        stream=sys.stdout,
    )
    args = build_arg_parser().parse_args(argv)

    # Import tardif : le module doit rester importable hors d'un cluster Spark
    # (tests unitaires, lint, documentation).
    from pyspark.sql import SparkSession

    spark = SparkSession.builder.getOrCreate()
    run(spark, args)
    LOGGER.info("Modèle gold « %s » construit avec succès.", args.module)


if __name__ == "__main__":  # pragma: no cover
    # `main()` est appelée directement, jamais via `raise SystemExit(main())`.
    #
    # Une tâche Databricks évalue ce fichier dans un noyau IPython : une
    # SystemExit y remonte comme une exception ordinaire et fait échouer la
    # tâche — MÊME avec le code 0. Le job affichait donc « construit avec
    # succès » puis « Workload failed » dans la foulée.
    #
    # Les échecs réels lèvent des exceptions, qui produisent de toute façon un
    # code de retour non nul en ligne de commande : rien n'est perdu.
    main()
