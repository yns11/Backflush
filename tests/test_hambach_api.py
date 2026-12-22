"""Tests d'intégration de l'API du module MAF / Hambach.

Ils tournent sur un vrai Postgres chargé du jeu de démonstration
(``scripts/dev.sh``) quand ``LAKEBASE_PG_URL`` est défini. Les attentes sont
des invariants — une somme qui doit retomber sur un total, un tri respecté —
et non des valeurs figées : le jeu de démonstration avance avec la date du jour.
"""

from __future__ import annotations

import io
import itertools
import os
from datetime import date, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.server.core.errors import DonneesIndisponiblesError, DonneesNonPublieesError
from app.server.hambach import depot as module_depot
from app.server.main import app

besoin_base = pytest.mark.skipif(
    not os.getenv("LAKEBASE_PG_URL"),
    reason="LAKEBASE_PG_URL non défini : test d'intégration ignoré.",
)


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as instance:
        yield instance


@pytest.fixture(scope="module")
def magasin(client: TestClient) -> dict:
    return client.get("/api/hambach/perimetre").json()["magasins"][0]


@pytest.fixture(scope="module")
def q(magasin: dict) -> dict:
    return {"magasin": magasin["magasin"]}


@pytest.fixture(scope="module")
def jours(client: TestClient, q: dict) -> list[dict]:
    return client.get("/api/hambach/jours", params=q).json()["jours"]


@besoin_base
class TestPerimetre:
    def test_le_magasin_decrit_ses_sources_et_ses_bornes(self, magasin: dict) -> None:
        assert magasin["magasin"] == "DELESTAGE"
        assert magasin["logisticien"] and magasin["emplacement_erp"]
        assert magasin["date_min"] <= magasin["date_max"]
        assert magasin["nb_jours"] > 0 and magasin["nb_articles"] > 0
        assert magasin["categories"] == sorted(magasin["categories"])

    def test_les_libelles_de_statut_nomment_le_logisticien(self, magasin: dict) -> None:
        assert magasin["libelles_statut"]["LOGISTIQUE_SEUL"] == f"{magasin['logisticien']} seul"

    def test_la_fraicheur_est_celle_du_module(self, client: TestClient) -> None:
        perimetre = client.get("/api/hambach/perimetre").json()
        assert perimetre["derniere_ingestion"]
        assert perimetre["ingestion_en_echec"] == []

    def test_le_bandeau_du_backflush_ignore_les_tables_du_module(self, client: TestClient) -> None:
        tables = {t["table_name"] for t in client.get("/api/meta/fraicheur").json()["tables"]}
        assert tables and not any("hambach" in nom for nom in tables)


@besoin_base
class TestSyntheseParJour:
    def test_un_jour_se_decompose_en_quatre_statuts(self, jours: list[dict]) -> None:
        for jour in jours:
            assert jour["nb_articles"] == (
                jour["nb_concordants"] + jour["nb_ecart_quantite"]
                + jour["nb_erp_seul"] + jour["nb_logistique_seul"]
            )
            assert jour["nb_en_ecart"] == jour["nb_articles"] - jour["nb_concordants"]

    def test_les_taux_sont_en_points_de_pourcentage(self, jours: list[dict]) -> None:
        for jour in jours:
            assert 0 <= jour["taux_articles"] <= 100
            assert 0 <= jour["taux_quantite"] <= 100
            assert jour["taux_articles"] == pytest.approx(
                100 * jour["nb_concordants"] / jour["nb_articles"]
            )

    def test_l_ecart_net_est_la_difference_des_deux_stocks(self, jours: list[dict]) -> None:
        for jour in jours:
            assert jour["ecart_net"] == pytest.approx(
                jour["qte_logistique"] - jour["qte_erp"], abs=1e-3
            )
            assert jour["ecart_abs"] >= abs(jour["ecart_net"]) - 1e-3

    def test_les_jours_sont_chronologiques_et_uniques(self, jours: list[dict]) -> None:
        dates = [jour["stock_date"] for jour in jours]
        assert dates == sorted(set(dates))

    def test_un_jour_sans_photo_erp_est_signale(self, jours: list[dict]) -> None:
        sans_photo = [jour for jour in jours if not jour["photo_erp"]]
        assert sans_photo, "Le jeu de démonstration contient un jour sans photo ERP."
        for jour in sans_photo:
            assert jour["qte_erp"] == 0 and jour["nb_concordants"] == 0

    def test_la_periode_borne_la_serie(self, client: TestClient, q: dict, jours) -> None:
        pivot = jours[len(jours) // 2]["stock_date"]
        bornes = client.get("/api/hambach/jours", params={**q, "debut": pivot}).json()["jours"]
        assert bornes[0]["stock_date"] == pivot
        assert len(bornes) == len([j for j in jours if j["stock_date"] >= pivot])

    def test_un_filtre_de_categorie_reduit_le_perimetre(self, client, q, magasin, jours) -> None:
        categorie = magasin["categories"][0]
        filtres = client.get(
            "/api/hambach/jours", params={**q, "categories": [categorie]}
        ).json()["jours"]
        assert 0 < filtres[-1]["nb_articles"] < jours[-1]["nb_articles"]

    def test_une_periode_inversee_est_refusee(self, client: TestClient, q: dict) -> None:
        reponse = client.get(
            "/api/hambach/jours", params={**q, "debut": "2026-12-01", "fin": "2026-11-01"}
        )
        assert reponse.status_code == 422
        assert reponse.json()["type"] == "RequeteInvalideError"

    def test_le_magasin_est_obligatoire(self, client: TestClient) -> None:
        assert client.get("/api/hambach/jours").status_code == 422

    def test_un_magasin_inconnu_donne_une_serie_vide(self, client: TestClient) -> None:
        reponse = client.get("/api/hambach/jours", params={"magasin": "INCONNU"})
        assert reponse.status_code == 200 and reponse.json()["jours"] == []


@besoin_base
class TestArticlesDuJour:
    @pytest.fixture(scope="class")
    def dernier(self, jours: list[dict]) -> dict:
        return jours[-1]

    def _lignes(self, client, q, jour, **parametres) -> dict:
        reponse = client.get(
            f"/api/hambach/jours/{jour}/articles", params={**q, "taille": 500, **parametres}
        )
        assert reponse.status_code == 200, reponse.text
        return reponse.json()

    def test_la_vue_par_defaut_ne_montre_que_les_ecarts(self, client, q, dernier) -> None:
        page = self._lignes(client, q, dernier["stock_date"])
        assert page["total"] == dernier["nb_en_ecart"]
        assert all(ligne["statut"] != "CONCORDANT" for ligne in page["lignes"])

    def test_chaque_vue_retrouve_le_compte_de_la_synthese(self, client, q, dernier) -> None:
        attendus = {
            "tous": dernier["nb_articles"], "CONCORDANT": dernier["nb_concordants"],
            "ECART": dernier["nb_ecart_quantite"], "ERP_SEUL": dernier["nb_erp_seul"],
            "LOGISTIQUE_SEUL": dernier["nb_logistique_seul"],
        }
        for vue, attendu in attendus.items():
            assert self._lignes(client, q, dernier["stock_date"], vue=vue)["total"] == attendu, vue

    def test_le_tri_par_defaut_met_les_plus_gros_ecarts_en_tete(self, client, q, dernier) -> None:
        ecarts = [abs(ligne["ecart"]) for ligne in self._lignes(client, q, dernier["stock_date"])["lignes"]]
        assert ecarts == sorted(ecarts, reverse=True)

    def test_le_tri_demande_est_respecte(self, client, q, dernier) -> None:
        codes = [
            ligne["item_id"] for ligne in
            self._lignes(client, q, dernier["stock_date"], vue="tous", tri="item_id", sens="asc")["lignes"]
        ]
        assert codes == sorted(codes)

    def test_un_tri_inconnu_est_refuse_sans_toucher_la_base(self, client, q, dernier) -> None:
        reponse = client.get(
            f"/api/hambach/jours/{dernier['stock_date']}/articles",
            params={**q, "tri": "item_id; DROP TABLE fact_stock_hambach"},
        )
        assert reponse.status_code == 422
        assert "Colonnes triables" in reponse.json()["erreur"]

    def test_une_vue_inconnue_est_refusee(self, client, q, dernier) -> None:
        reponse = client.get(
            f"/api/hambach/jours/{dernier['stock_date']}/articles", params={**q, "vue": "x"}
        )
        assert reponse.status_code == 422

    def test_la_pagination_ne_perd_ni_ne_duplique_de_ligne(self, client, q, dernier) -> None:
        jour = dernier["stock_date"]
        tout = [ligne["item_id"] for ligne in self._lignes(client, q, jour, vue="tous")["lignes"]]
        pagine: list[str] = []
        for page in range(1, len(tout) // 25 + 2):
            pagine += [
                ligne["item_id"]
                for ligne in self._lignes(client, q, jour, vue="tous", taille=25, page=page)["lignes"]
            ]
        assert pagine == tout

    def test_la_recherche_porte_sur_le_code_et_la_designation(self, client, q, dernier) -> None:
        cible = self._lignes(client, q, dernier["stock_date"], vue="tous")["lignes"][0]
        par_code = self._lignes(
            client, q, dernier["stock_date"], vue="tous", recherche=cible["item_id"].lower()
        )
        assert cible["item_id"] in {ligne["item_id"] for ligne in par_code["lignes"]}

    def test_les_jokers_de_la_recherche_sont_pris_au_pied_de_la_lettre(self, client, q, dernier) -> None:
        page = self._lignes(client, q, dernier["stock_date"], vue="tous", recherche="%")
        assert page["total"] == 0

    def test_les_articles_hors_referentiel_sont_exclus(self, client, q, dernier) -> None:
        hors = {
            a["item_id"]
            for a in client.get("/api/hambach/qualite", params=q).json()["hors_referentiel"]
        }
        presents = {ligne["item_id"] for ligne in self._lignes(client, q, dernier["stock_date"], vue="tous")["lignes"]}
        assert hors and not (hors & presents)


@besoin_base
class TestParArticle:
    def test_la_liste_commence_par_le_moins_concordant(self, client, q) -> None:
        page = client.get("/api/hambach/articles", params={**q, "taille": 500}).json()
        taux = [ligne["taux_quantite"] for ligne in page["lignes"]]
        assert taux == sorted(taux)
        assert page["total"] == len(page["lignes"])

    def test_le_filtre_en_ecart_ne_garde_que_les_ecarts_du_dernier_jour(self, client, q, jours) -> None:
        page = client.get("/api/hambach/articles", params={**q, "en_ecart": True, "taille": 500}).json()
        assert page["total"] == jours[-1]["nb_en_ecart"]
        assert all(ligne["statut"] not in (None, "CONCORDANT") for ligne in page["lignes"])

    def test_la_fiche_resume_son_propre_historique(self, client, q) -> None:
        premier = client.get("/api/hambach/articles", params={**q, "taille": 1}).json()["lignes"][0]
        fiche = client.get(
            "/api/hambach/article", params={**q, "item_id": premier["item_id"]}
        ).json()
        historique = fiche["historique"]
        assert fiche["article"]["item_id"] == premier["item_id"]
        assert fiche["resume"]["nb_jours"] == len(historique) == premier["nb_jours"]
        assert fiche["resume"]["nb_jours_concordants"] == sum(
            ligne["statut"] == "CONCORDANT" for ligne in historique
        )
        assert fiche["resume"]["taux_quantite"] == pytest.approx(premier["taux_quantite"])
        assert fiche["resume"]["dernier_jour"] == historique[-1]["stock_date"]

    def test_un_article_inconnu_est_une_erreur_lisible(self, client, q) -> None:
        reponse = client.get("/api/hambach/article", params={**q, "item_id": "N-EXISTE-PAS"})
        assert reponse.status_code == 422
        assert "N-EXISTE-PAS" in reponse.json()["erreur"]


@besoin_base
class TestQualite:
    def test_les_trois_volets_sont_presents(self, client, q) -> None:
        qualite = client.get("/api/hambach/qualite", params=q).json()
        assert {c["severite"] for c in qualite["controles"]} <= {"ERREUR", "ALERTE", "INFO"}
        assert len(qualite["controles"]) >= 10
        assert qualite["jours"] and qualite["hors_referentiel"]

    def test_le_calendrier_est_continu(self, client, q, magasin) -> None:
        dates = [date.fromisoformat(j["stock_date"]) for j in
                 client.get("/api/hambach/qualite", params=q).json()["jours"]]
        assert dates[-1].isoformat() == magasin["date_max"]
        assert all(b - a == timedelta(days=1) for a, b in itertools.pairwise(dates))

    def test_le_compteur_de_vigilance_ignore_les_informations(self, client, q) -> None:
        controles = client.get("/api/hambach/qualite", params=q).json()["controles"]
        attendu = sum(c["en_anomalie"] and c["severite"] != "INFO" for c in controles)
        assert client.get("/api/hambach/perimetre").json()["nb_points_vigilance"] == attendu


@besoin_base
class TestExports:
    def test_le_csv_s_ouvre_dans_un_excel_francais(self, client, q, jours) -> None:
        reponse = client.get(
            "/api/hambach/export/jour.csv", params={**q, "jour": jours[-1]["stock_date"]}
        )
        assert reponse.status_code == 200
        assert reponse.content.startswith(b"\xef\xbb\xbf"), "Marque d'ordre d'octets attendue."
        lignes = reponse.content.decode("utf-8-sig").splitlines()
        assert lignes[0].startswith("Jour de stock;Article;")
        assert len(lignes) - 1 == jours[-1]["nb_en_ecart"]
        assert ".csv" in reponse.headers["content-disposition"]

    def test_le_classeur_complet_a_ses_trois_onglets_et_son_contexte(self, client, q, jours) -> None:
        from openpyxl import load_workbook

        reponse = client.get(
            "/api/hambach/export/classeur.xlsx", params={**q, "debut": jours[-5]["stock_date"]}
        )
        assert reponse.status_code == 200
        classeur = load_workbook(io.BytesIO(reponse.content), read_only=True)
        assert classeur.sheetnames == [
            "Synthèse par jour", "Détail jour x article", "Concordance par article", "Contexte",
        ]
        synthese = list(classeur["Synthèse par jour"].iter_rows(values_only=True))
        assert len(synthese) - 1 == 5
        # Classeur écrit au fil de l'eau : pas de dimension, on compte les lignes.
        detail = sum(1 for _ in classeur["Détail jour x article"].iter_rows())
        assert detail - 1 == sum(j["nb_articles"] for j in jours[-5:])

    def test_l_export_des_articles_reprend_le_filtre(self, client, q, jours) -> None:
        from openpyxl import load_workbook

        reponse = client.get("/api/hambach/export/articles.xlsx", params={**q, "en_ecart": True})
        feuille = load_workbook(io.BytesIO(reponse.content), read_only=True).worksheets[0]
        assert sum(1 for _ in feuille.iter_rows()) - 1 == jours[-1]["nb_en_ecart"]

    def test_un_format_inconnu_est_refuse(self, client, q, jours) -> None:
        reponse = client.get(
            "/api/hambach/export/jour.pdf", params={**q, "jour": jours[-1]["stock_date"]}
        )
        assert reponse.status_code in (404, 422)


class TestDonneesNonPubliees:
    """Module déployé, job pas encore exécuté : ni panne ni page blanche."""

    def test_une_table_absente_devient_un_message_d_exploitation(self) -> None:
        cause = psycopg.errors.UndefinedTable('relation "dim_magasin_hambach" does not exist')
        erreur = DonneesIndisponiblesError("Lecture impossible.")
        erreur.__cause__ = cause

        traduite = module_depot._traduire(erreur)

        assert isinstance(traduite, DonneesNonPublieesError)
        assert "backflush_pipeline" in str(traduite)

    def test_une_autre_panne_reste_une_panne(self) -> None:
        erreur = DonneesIndisponiblesError("Lecture impossible.")
        erreur.__cause__ = psycopg.OperationalError("connexion perdue")
        assert module_depot._traduire(erreur) is erreur

    def test_l_api_repond_503_avec_le_type_attendu_par_l_interface(self, client) -> None:
        class DepotSansTables:
            def perimetre(self):
                raise DonneesNonPublieesError("Les données ne sont pas encore publiées.")

        from app.server.hambach.routes import get_depot

        app.dependency_overrides[get_depot] = lambda: DepotSansTables()
        try:
            reponse = client.get("/api/hambach/perimetre")
        finally:
            app.dependency_overrides.pop(get_depot, None)
        assert reponse.status_code == 503
        assert reponse.json()["type"] == "DonneesNonPublieesError"
