"""Le SQL du module MAF / Hambach, exécuté pour de vrai.

Les autres tests du dépôt vérifient le SQL gold par lecture (rendu des
placeholders, colonnes déclarées). Ici, les scripts de ``src/sql/hambach/``
tournent sur un Spark local, par le même point d'entrée que le job
(``build_gold.run``), contre des tables source fabriquées. Deux vérifications :

1. un scénario écrit à la main, dont chaque attendu est posé en clair — c'est
   la spécification exécutable de la règle de rapprochement ;
2. le jeu de démonstration complet, comparé ligne à ligne à l'implémentation de
   référence Python (``seed_hambach.rapprocher``). Deux écritures indépendantes
   de la même règle, des milliers de lignes, aucune différence tolérée.

Ce que ce test ne couvre pas : Unity Catalog et les tables réelles. Le Spark
local n'a ni Delta ni catalogue à trois niveaux gouverné ; l'adaptateur ci-dessous
traduit ``CREATE OR REPLACE TABLE`` (réservé aux tables Delta) en ``DROP`` +
``CREATE … USING parquet``. Le corps des requêtes, lui, est exécuté tel quel.

Ignoré si ``pyspark`` (et donc une JVM) n'est pas installé.
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

pytest.importorskip("pyspark", reason="pyspark non installé : SQL Hambach non exécuté.")

from pyspark.sql import SparkSession
from pyspark.sql import types as T

from src.jobs import build_gold
from src.jobs.lakebase_schema import TABLES_HAMBACH
from src.jobs.seed_hambach import Article, generer_sources, rapprocher
from tests.hambach_scenario import (
    ARTICLES,
    DEBUT,
    PHOTO_MAIN,
    RELEVE_MAIN,
    D,
    ReglesDuRapprochement,
)


class SparkAdapte:
    """Spark local se comportant, pour ces scripts, comme l'entrepôt Databricks.

    Deux écarts de dialecte sont compensés, et seulement ceux-là :

    * le Spark libre n'a pas Delta : ``CREATE OR REPLACE TABLE`` devient
      ``DROP`` puis ``CREATE TABLE … USING parquet`` ;
    * l'apostrophe doublée. Databricks lit ``'l''onglet'`` comme une apostrophe
      échappée — c'est la convention de tout le SQL du dépôt, en production
      depuis le premier modèle gold. Le Spark libre y lit deux littéraux
      accolés et supprime l'apostrophe. L'adaptateur la récrit ``\'``, que les
      deux moteurs comprennent. Seules les apostrophes prises entre deux
      lettres sont touchées : la chaîne vide ``''`` reste intacte.
    """

    _CREATION = re.compile(r"CREATE OR REPLACE TABLE\s+(\S+)", re.IGNORECASE)
    _APOSTROPHE_DOUBLEE = re.compile(r"(?<=\w)''(?=\w)")

    def __init__(self, spark: SparkSession) -> None:
        self._spark = spark

    def sql(self, instruction: str):
        instruction = self._APOSTROPHE_DOUBLEE.sub(r"\\'", instruction)
        creation = self._CREATION.search(instruction)
        if creation:
            self._spark.sql(f"DROP TABLE IF EXISTS {creation.group(1)}")
            instruction = self._CREATION.sub(
                f"CREATE TABLE {creation.group(1)} USING parquet", instruction, count=1
            )
        return self._spark.sql(instruction)

    def table(self, nom: str):
        return self._spark.table(nom)


@pytest.fixture(scope="module")
def spark(tmp_path_factory) -> SparkSession:
    entrepot = tmp_path_factory.mktemp("entrepot")
    session = (
        SparkSession.builder.master("local[1]")
        .appName("test-hambach")
        .config("spark.ui.enabled", "false")
        .config("spark.sql.shuffle.partitions", "1")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.warehouse.dir", str(entrepot))
        .config("spark.driver.extraJavaOptions", f"-Dderby.system.home={entrepot}")
        .getOrCreate()
    )
    yield session
    session.stop()


def _construire(spark: SparkSession, schema: str, releve, photo, articles) -> dict[str, list]:
    """Charge les sources dans ``schema`` puis exécute le module comme le job."""
    for nom in (f"{schema}_gold", f"{schema}_releve", f"{schema}_silver"):
        spark.sql(f"DROP DATABASE IF EXISTS {nom} CASCADE")
        spark.sql(f"CREATE DATABASE {nom}")

    spark.createDataFrame(
        # Le relevé réel ne porte pas de code magasin : c'est la vue qui le pose.
        [(jour, article, quantite, "ligne brute") for _, jour, article, quantite in releve],
        T.StructType([
            T.StructField("date", T.DateType()),
            T.StructField("article", T.StringType()),
            T.StructField("quantité", T.DecimalType(18, 3)),
            T.StructField("colonne_ignoree", T.StringType()),
        ]),
    ).write.saveAsTable(f"{schema}_releve.stock_hambach")

    spark.createDataFrame(
        list(photo),
        T.StructType([
            T.StructField("emplacement", T.StringType()),
            T.StructField("snapshot_date", T.DateType()),
            T.StructField("item_id", T.StringType()),
            T.StructField("stock_physique", T.DecimalType(18, 3)),
        ]),
    ).write.saveAsTable(f"{schema}_silver.stock_snapshot")

    spark.createDataFrame(
        [
            (code, a.item_name, a.categorie, a.programme, a.cout_standard, a.unite)
            for code, a in articles.items()
        ],
        T.StructType([
            T.StructField("item_id", T.StringType()),
            T.StructField("item_name", T.StringType()),
            T.StructField("categorie", T.StringType()),
            T.StructField("programme", T.StringType()),
            T.StructField("std_cost_price", T.DecimalType(20, 6)),
            T.StructField("std_unit", T.StringType()),
        ]),
    ).write.saveAsTable(f"{schema}_gold.dim_article")

    args = build_gold.build_arg_parser().parse_args([
        "--module=hambach",
        "--catalog=spark_catalog", f"--schema={schema}_gold",
        "--hambach-catalog=spark_catalog", f"--hambach-schema={schema}_releve",
        "--silver-catalog=spark_catalog", f"--silver-schema={schema}_silver",
        "--hambach-emplacement=B06HAMBACH", f"--hambach-date-from={DEBUT.isoformat()}",
    ])
    build_gold.run(SparkAdapte(spark), args)
    return _lire(spark, f"{schema}_gold")


def _lire(spark: SparkSession, schema: str) -> dict[str, list]:
    """Tables produites, colonnes dans l'ordre de ``lakebase_schema``, sans horodatage."""
    resultat = {}
    for table in TABLES_HAMBACH:
        colonnes = [nom for nom in table.column_names if nom != "loaded_at"]
        lignes = spark.table(f"spark_catalog.{schema}.{table.name}").select(*colonnes).collect()
        resultat[table.name] = sorted(
            (tuple(ligne) for ligne in lignes), key=lambda ligne: tuple(map(str, ligne))
        )
    return resultat


def _reference(spark: SparkSession, releve, photo, articles) -> dict[str, list]:
    aujourdhui = spark.sql("SELECT CURRENT_DATE() AS jour").collect()[0]["jour"]
    tables = rapprocher(
        releve=releve, photo=photo, articles=articles, date_debut=DEBUT,
        aujourdhui=aujourdhui, maintenant=datetime.now(UTC),
    )
    return {
        nom: sorted((ligne[:-1] for ligne in lignes), key=lambda ligne: tuple(map(str, ligne)))
        for nom, lignes in tables.items()
    }


def _normaliser(valeur):
    """Rend comparables un décimal Spark (échelle 6) et un décimal Python."""
    return valeur.normalize() if isinstance(valeur, Decimal) else valeur


def _comparer(obtenu: dict[str, list], attendu: dict[str, list]) -> None:
    for table in TABLES_HAMBACH:
        lignes_sql = [tuple(map(_normaliser, ligne)) for ligne in obtenu[table.name]]
        lignes_ref = [tuple(map(_normaliser, ligne)) for ligne in attendu[table.name]]
        assert len(lignes_sql) == len(lignes_ref), (
            f"{table.name} : {len(lignes_sql)} ligne(s) en SQL, {len(lignes_ref)} en référence."
        )
        differences = [
            (sql, ref) for sql, ref in zip(lignes_sql, lignes_ref, strict=True) if sql != ref
        ]
        assert not differences, (
            f"{table.name} : {len(differences)} ligne(s) divergent. Première :\n"
            f"  SQL       : {differences[0][0]}\n  référence : {differences[0][1]}"
        )


# =============================================================================
# Scénario écrit à la main — attentes partagées avec la suite de référence
# =============================================================================
@pytest.fixture(scope="module")
def scenario(spark) -> dict[str, list]:
    return _construire(spark, "main", RELEVE_MAIN, PHOTO_MAIN, ARTICLES)


class TestScenarioEcritALaMain(ReglesDuRapprochement):
    def test_la_reference_python_donne_le_meme_resultat(self, spark, scenario) -> None:
        _comparer(scenario, _reference(spark, RELEVE_MAIN, PHOTO_MAIN, ARTICLES))


# =============================================================================
# Jeu de démonstration complet : SQL contre implémentation de référence
# =============================================================================
class TestJeuDeDemonstration:
    def test_le_sql_et_la_reference_concordent_ligne_a_ligne(self, spark) -> None:
        codes = [f"CMP-{famille}-{index:04d}" for index in range(1, 61)
                 for famille in ("VIS", "MEL")]
        articles = {
            code: Article(
                f"Article {code}", code.split("-")[1], "M3", "PCE",
                None if code.endswith("7") else D(index % 13) + D("0.25"),
            )
            for index, code in enumerate(codes)
        }
        releve, photo = generer_sources(codes, seed=11, fin=date(2026, 12, 4), debut=DEBUT)

        obtenu = _construire(spark, "demo", releve, photo, articles)

        assert len(obtenu["fact_stock_hambach"]) > 5_000
        _comparer(obtenu, _reference(spark, releve, photo, articles))


# =============================================================================
# Source vide : la tâche doit échouer, pas publier une table vide
# =============================================================================
class TestSourceVide:
    def test_un_releve_vide_fait_echouer_la_construction(self, spark) -> None:
        with pytest.raises(RuntimeError, match="aucun_releve_logistique"):
            _construire(spark, "vide", [], PHOTO_MAIN, ARTICLES)
