"""Règles du module MAF / Hambach, vérifiées sans Spark ni base.

Trois familles :

* les règles de rapprochement, appliquées à l'implémentation Python de
  référence — les mêmes attentes que celles qu'on applique au SQL exécuté sur
  Spark (``test_hambach_sql_spark``) ;
* les conventions qui tiennent le module assemblé : nom des tables, colonnes
  source déclarées, tâches du job, constantes recopiées côté application ;
* les calculs faits par l'application à la lecture (taux, résumé d'article).
"""

from __future__ import annotations

import re
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from app.server.hambach import depot, modele
from src.jobs import build_gold, lakebase_schema, seed_hambach, sync_to_lakebase
from src.jobs.sqlutil import validate_code
from tests.hambach_scenario import (
    ARTICLES,
    DEBUT,
    JEU,
    PHOTO_MAIN,
    RELEVE_MAIN,
    ReglesDuRapprochement,
)

RACINE = Path(__file__).resolve().parents[1]
MAINTENANT = datetime(2026, 9, 24, 6, 0, tzinfo=UTC)


def _sans_horodatage(tables: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    return {
        nom: sorted((ligne[:-1] for ligne in lignes), key=lambda ligne: tuple(map(str, ligne)))
        for nom, lignes in tables.items()
    }


# =============================================================================
# Règles de rapprochement — implémentation de référence
# =============================================================================
class TestReferencePython(ReglesDuRapprochement):
    @pytest.fixture(scope="class")
    def scenario(self) -> dict[str, list[tuple]]:
        return _sans_horodatage(seed_hambach.rapprocher(
            releve=RELEVE_MAIN, photo=PHOTO_MAIN, articles=ARTICLES,
            date_debut=DEBUT, aujourdhui=JEU, maintenant=MAINTENANT,
        ))

    def test_chaque_table_respecte_le_schema_publie(self, scenario) -> None:
        for table in lakebase_schema.TABLES_HAMBACH:
            attendu = len(table.column_names) - 1  # sans loaded_at
            assert {len(ligne) for ligne in scenario[table.name]} == {attendu}, table.name

    def test_un_releve_vide_declenche_le_controle_bloquant(self) -> None:
        tables = seed_hambach.rapprocher(
            releve=[], photo=PHOTO_MAIN, articles=ARTICLES,
            date_debut=DEBUT, aujourdhui=JEU, maintenant=MAINTENANT,
        )
        controles = {ligne[0]: ligne for ligne in tables["dq_controles_hambach"]}
        assert controles["aucun_releve_logistique"][1] == "ERREUR"
        assert controles["aucun_releve_logistique"][5] is True
        assert tables["fact_stock_hambach"] == []

    def test_le_retard_du_releve_se_compte_en_jours_ouvres(self) -> None:
        def retard(aujourdhui: date) -> tuple[Decimal, bool]:
            tables = seed_hambach.rapprocher(
                releve=RELEVE_MAIN, photo=PHOTO_MAIN, articles=ARTICLES,
                date_debut=DEBUT, aujourdhui=aujourdhui, maintenant=MAINTENANT,
            )
            ligne = next(
                c for c in tables["dq_controles_hambach"]
                if c[0] == "releve_logistique_en_retard"
            )
            return ligne[3], ligne[5]

        # Dernier relevé : jeudi 24. Le lundi suivant, deux jours ouvrés ont
        # passé (vendredi, lundi) : le week-end ne compte pas.
        assert retard(JEU) == (0, False)
        assert retard(date(2026, 9, 25)) == (1, False), "Un jour ouvré : régime normal."
        assert retard(date(2026, 9, 27)) == (1, False), "Le week-end n'ajoute rien."
        assert retard(date(2026, 9, 28)) == (2, True)


class TestJeuDeDemonstration:
    """Le jeu de démonstration doit montrer chaque cas que l'écran sait afficher."""

    @pytest.fixture(scope="class")
    def tables(self) -> dict[str, list[tuple]]:
        articles = {
            f"ART-{index:03d}": seed_hambach.Article(
                f"Article {index}", "VIS", "M3", "PCE", Decimal("1.5")
            )
            for index in range(80)
        }
        releve, photo = seed_hambach.generer_sources(
            list(articles), seed=7, fin=date(2026, 12, 18), debut=DEBUT
        )
        return seed_hambach.rapprocher(
            releve=releve, photo=photo, articles=articles, date_debut=DEBUT,
            aujourdhui=date(2026, 12, 18), maintenant=MAINTENANT,
        )

    def test_il_est_reproductible(self) -> None:
        codes = [f"ART-{index:03d}" for index in range(20)]
        premier = seed_hambach.generer_sources(codes, seed=3, fin=date(2026, 10, 30), debut=DEBUT)
        second = seed_hambach.generer_sources(codes, seed=3, fin=date(2026, 10, 30), debut=DEBUT)
        assert premier == second

    def test_les_quatre_statuts_sont_representes(self, tables) -> None:
        colonnes = lakebase_schema.FACT_STOCK_HAMBACH.column_names
        statuts = {ligne[colonnes.index("statut")] for ligne in tables["fact_stock_hambach"]}
        assert statuts == {"CONCORDANT", "ECART", "ERP_SEUL", "LOGISTIQUE_SEUL"}

    def test_les_incidents_de_source_sont_presents(self, tables) -> None:
        valeurs = {ligne[0]: ligne[3] for ligne in tables["dq_controles_hambach"]}
        assert valeurs["photo_erp_absente"] >= 1
        assert valeurs["jours_ouvres_sans_releve"] >= len(seed_hambach.JOURS_SANS_RELEVE)
        assert valeurs["articles_hors_referentiel"] >= 1
        assert valeurs["doublons_erp_identiques"] >= 1

    def test_aucun_controle_bloquant_ne_se_declenche(self, tables) -> None:
        # Sinon `seed_demo_data` publierait un jeu que le vrai job refuserait.
        bloquants = [c[0] for c in tables["dq_controles_hambach"] if c[1] == "ERREUR" and c[5]]
        assert bloquants == []

    def test_le_grain_est_unique(self, tables) -> None:
        cles = [ligne[:3] for ligne in tables["fact_stock_hambach"]]
        assert len(cles) == len(set(cles))


# =============================================================================
# Conventions d'assemblage
# =============================================================================
class TestConventions:
    def test_les_tables_du_module_portent_son_nom(self) -> None:
        # `meta_ingestion` est commune : c'est le nom qui sépare les modules, et
        # le bandeau de fraîcheur du backflush filtre dessus.
        for table in lakebase_schema.TABLES_HAMBACH:
            assert "hambach" in table.name, table.name
        for table in lakebase_schema.TABLES:
            assert "hambach" not in table.name, table.name

    def test_l_application_lit_exactement_les_tables_publiees(self) -> None:
        # Databricks Apps ne déploie que `app/` : les noms sont recopiés côté
        # application, ce test tient les deux listes synchrones.
        publiees = {table.name for table in lakebase_schema.TABLES_HAMBACH}
        assert set(depot.TABLES_PUBLIEES) == publiees
        assert set(build_gold.PUBLISHED_TABLES_HAMBACH) == publiees

    def test_les_statuts_sont_les_memes_des_deux_cotes(self) -> None:
        for nom in ("CONCORDANT", "ECART", "ERP_SEUL", "LOGISTIQUE_SEUL"):
            assert getattr(modele, nom) == getattr(seed_hambach, nom) == nom

    def test_le_ddl_complet_couvre_les_deux_modules(self) -> None:
        ddl = lakebase_schema.full_ddl()
        for table in lakebase_schema.TOUTES_TABLES:
            assert f"{table.name}" in ddl
        assert set(lakebase_schema.TABLES_PAR_MODULE) == set(build_gold.MODULES)

    def test_les_colonnes_source_declarees_sont_celles_du_sql(self) -> None:
        # Une liste qui ment est pire que pas de liste : le contrôle préalable
        # laisserait passer précisément la colonne qui manque.
        sql = (RACINE / "src/sql/hambach/01_src_views.sql").read_text(encoding="utf-8")
        sql += (RACINE / "src/sql/hambach/10_fact_stock_hambach.sql").read_text(encoding="utf-8")
        for reference, colonnes in build_gold.COLONNES_SOURCE_HAMBACH.items():
            for colonne in colonnes:
                assert re.search(rf"\b{re.escape(colonne)}\b", sql), f"{reference}.{colonne}"

    def test_chaque_tri_propose_est_une_colonne_connue(self) -> None:
        colonnes = set(lakebase_schema.FACT_STOCK_HAMBACH.column_names)
        for cle in depot.TRIS_LIGNES:
            assert cle in colonnes or cle in {"ecart_abs", "taux_quantite"}, cle


class TestJob:
    @pytest.fixture(scope="class")
    def taches(self) -> dict[str, dict]:
        definition = yaml.safe_load(
            (RACINE / "resources/backflush_pipeline.job.yml").read_text(encoding="utf-8")
        )
        (job,) = definition["resources"]["jobs"].values()
        return {tache["task_key"]: tache for tache in job["tasks"]}

    def test_le_module_ajoute_deux_taches_au_job_existant(self, taches) -> None:
        assert list(taches) == [
            "construire_modele_gold", "publier_lakebase",
            "construire_stock_hambach", "publier_stock_hambach",
        ]

    def test_une_panne_du_backflush_n_empeche_pas_hambach(self, taches) -> None:
        construction = taches["construire_stock_hambach"]
        assert construction["run_if"] == "ALL_DONE"
        # Après les deux tâches du backflush : jamais deux écritures Lakebase
        # en même temps, et `dim_article` est à jour quand elle a réussi.
        assert {d["task_key"] for d in construction["depends_on"]} == {
            "construire_modele_gold", "publier_lakebase",
        }

    def test_on_ne_publie_que_ce_qui_a_ete_construit(self, taches) -> None:
        publication = taches["publier_stock_hambach"]
        assert publication.get("run_if", "ALL_SUCCESS") == "ALL_SUCCESS"
        assert [d["task_key"] for d in publication["depends_on"]] == ["construire_stock_hambach"]

    def test_les_deux_taches_selectionnent_le_module(self, taches) -> None:
        for cle in ("construire_stock_hambach", "publier_stock_hambach"):
            assert "--module=hambach" in taches[cle]["spark_python_task"]["parameters"], cle
        for cle in ("construire_modele_gold", "publier_lakebase"):
            parametres = taches[cle]["spark_python_task"]["parameters"]
            assert not any(p.startswith("--module") for p in parametres), (
                f"{cle} : le backflush reste le module par défaut."
            )

    def test_les_parametres_passes_sont_acceptes_par_les_scripts(self, taches) -> None:
        # Une faute de frappe dans le YAML ne se verrait qu'à l'exécution.
        analyseurs = {
            "construire_stock_hambach": build_gold.build_arg_parser(),
            "publier_stock_hambach": sync_to_lakebase.build_arg_parser(),
        }
        for cle, analyseur in analyseurs.items():
            connus = {option for action in analyseur._actions for option in action.option_strings}
            for parametre in taches[cle]["spark_python_task"]["parameters"]:
                assert parametre.split("=", 1)[0] in connus, f"{cle} : {parametre}"


class TestSelectionDuModule:
    def test_le_backflush_reste_le_defaut(self) -> None:
        assert build_gold.build_arg_parser().parse_args([]).module == "backflush"
        assert sync_to_lakebase.build_arg_parser().parse_args([]).module == "backflush"

    def test_un_module_inconnu_est_refuse_des_l_analyse(self) -> None:
        with pytest.raises(SystemExit):
            build_gold.build_arg_parser().parse_args(["--module=inconnu"])

    def test_les_fichiers_sql_du_module_sont_dans_l_ordre(self) -> None:
        fichiers = [f.name for f in build_gold.list_sql_files(build_gold.SQL_DIR_HAMBACH)]
        assert fichiers == sorted(fichiers)
        assert fichiers[0].startswith("01_") and fichiers[-1].startswith("90_")

    def test_les_parametres_sql_du_module_sont_tous_fournis(self) -> None:
        args = build_gold.build_arg_parser().parse_args(["--module=hambach"])
        parametres = build_gold.build_sql_params(args)
        for fichier in build_gold.list_sql_files(build_gold.SQL_DIR_HAMBACH):
            attendus = set(re.findall(r"\{([a-z_]+)\}", fichier.read_text(encoding="utf-8")))
            assert attendus <= set(parametres), f"{fichier.name} : {attendus - set(parametres)}"

    def test_la_selection_de_tables_se_fait_dans_le_module(self) -> None:
        tables = sync_to_lakebase.select_tables(
            "fact_stock_hambach", lakebase_schema.TABLES_HAMBACH
        )
        assert [t.name for t in tables] == ["fact_stock_hambach"]
        with pytest.raises(RuntimeError, match="Tables inconnues"):
            sync_to_lakebase.select_tables("fact_ecart_backflush", lakebase_schema.TABLES_HAMBACH)


class TestValeursInterpolees:
    """L'emplacement et la date sont écrits dans le SQL comme littéraux."""

    @pytest.mark.parametrize("valeur", ["B06HAMBACH", "MAF-01", "B06.HAMBACH_2"])
    def test_un_code_ordinaire_passe(self, valeur: str) -> None:
        assert validate_code(valeur, label="emplacement") == valeur

    @pytest.mark.parametrize("valeur", ["", "B06' OR '1'='1", "a b", "x;DROP", "é", "A" * 65])
    def test_tout_le_reste_est_refuse(self, valeur: str) -> None:
        with pytest.raises(ValueError):
            validate_code(valeur, label="emplacement")

    def test_une_date_de_debut_invalide_est_refusee(self) -> None:
        args = build_gold.build_arg_parser().parse_args(
            ["--module=hambach", "--hambach-date-from=2026-13-45"]
        )
        with pytest.raises(ValueError):
            build_gold.build_sql_params(args)


# =============================================================================
# Calculs faits à la lecture
# =============================================================================
class TestTaux:
    def test_taux_des_articles(self) -> None:
        assert modele.taux_articles(96, 110) == pytest.approx(87.2727, abs=1e-3)
        assert modele.taux_articles(0, 0) is None, "Aucun article : pas de taux, pas 0 %."

    def test_taux_des_quantites(self) -> None:
        assert modele.taux_quantite(90.0, 100.0, 5) == pytest.approx(90.0)
        # Tous les stocks sont nuls des deux côtés : c'est une concordance.
        assert modele.taux_quantite(0.0, 0.0, 3) == 100.0
        assert modele.taux_quantite(0.0, 0.0, 0) is None

    def test_le_resume_d_un_article_porte_sur_son_dernier_jour(self) -> None:
        historique = [
            {"stock_date": date(2026, 9, 21), "statut": "CONCORDANT", "ecart": 0.0,
             "qte_commune": 10.0, "qte_max": 10.0, "jours_en_ecart": 0, "ecart_valorise": 0.0},
            {"stock_date": date(2026, 9, 22), "statut": "ECART", "ecart": -2.0,
             "qte_commune": 8.0, "qte_max": 10.0, "jours_en_ecart": 1, "ecart_valorise": -5.0},
        ]
        resume = modele.resumer_article(historique)
        assert resume["nb_jours"] == 2 and resume["nb_jours_concordants"] == 1
        assert resume["taux_jours"] == 50.0
        assert resume["taux_quantite"] == pytest.approx(90.0)
        assert resume["dernier_jour"] == date(2026, 9, 22)
        assert resume["ecart_dernier_jour"] == -2.0
        assert resume["statut_dernier_jour"] == "ECART"

    def test_les_libelles_nomment_le_logisticien(self) -> None:
        libelles = modele.libelles_statut("Eurologistique")
        assert libelles["LOGISTIQUE_SEUL"] == "Eurologistique seul"
        assert set(libelles) == {"CONCORDANT", "ECART", "ERP_SEUL", "LOGISTIQUE_SEUL"}

    def test_les_filtres_refusent_une_recherche_demesuree(self) -> None:
        with pytest.raises(ValueError):
            modele.FiltresStock(magasin="DELESTAGE", recherche="x" * 500)
