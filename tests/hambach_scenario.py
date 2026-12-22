"""Scénario de rapprochement écrit à la main, et ce qu'on en attend.

Partagé par deux suites qui doivent dire la même chose :

* ``test_hambach_regles`` l'applique à l'implémentation Python de référence
  (``src.jobs.seed_hambach.rapprocher``) — toujours exécutée ;
* ``test_hambach_sql_spark`` l'applique au SQL du job, exécuté sur un Spark
  local — exécutée quand ``pyspark`` est installé.

Les attentes sont écrites une seule fois, dans ``ReglesDuRapprochement`` : une
règle métier qui change se corrige à un seul endroit, et un écart entre le SQL
et sa référence ne peut pas se cacher derrière deux jeux d'assertions.

Chaque suite fournit une fixture ``scenario`` : les tables produites, sous la
forme ``{table: [tuples]}``, colonnes dans l'ordre de ``lakebase_schema``, sans
la colonne ``loaded_at``.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from src.jobs.lakebase_schema import TABLES_HAMBACH
from src.jobs.seed_hambach import Article

DEBUT = date(2026, 9, 16)
D = Decimal

ARTICLES = {
    "A-CONCORDE": Article("Vis M6", "VIS", "M3", "PCE", D("0.120000")),
    "A-ECART": Article("Aimant N42", "AIMANTS", "M3", "PCE", D("2.500000")),
    "A-ERPSEUL": Article("Roulement 6204", "ROULEMENT", "K9", "PCE", D("4.000000")),
    "A-LOGSEUL": Article("Câble 2,5", "CABLE", "K9", "M", D("1.100000")),
    "A-SANSCOUT": Article("Résine", "RESINE", None, "L", None),
    "A-SERIE": Article("Tôle", "TOLE", "M2BEV", "PCE", D("3.333333")),
}


# =============================================================================
# Scénario écrit à la main
# =============================================================================
LUN, MAR, MER, JEU, VEN = (date(2026, 9, jour) for jour in (21, 22, 23, 24, 25))
DIM = date(2026, 9, 20)

RELEVE_MAIN = [
    # A-CONCORDE : égal tous les jours, en deux lignes le mardi (somme).
    ("DELESTAGE", LUN, "A-CONCORDE", D(100)),
    ("DELESTAGE", MAR, "A-CONCORDE", D(60)),
    ("DELESTAGE", MAR, "A-CONCORDE", D(40)),
    ("DELESTAGE", JEU, "A-CONCORDE", D(100)),
    # A-ECART : écart le lundi seulement.
    ("DELESTAGE", LUN, "A-ECART", D(8)),
    ("DELESTAGE", MAR, "A-ECART", D(10)),
    # A-LOGSEUL : jamais dans l'ERP.
    ("DELESTAGE", LUN, "A-LOGSEUL", D("12.5")),
    # A-SERIE : en écart lundi, mardi, jeudi — mercredi n'a pas de relevé, donc
    # lundi-mardi-jeudi sont trois jours de stock CONSÉCUTIFS.
    ("DELESTAGE", LUN, "A-SERIE", D(5)),
    ("DELESTAGE", MAR, "A-SERIE", D(5)),
    ("DELESTAGE", JEU, "A-SERIE", D(5)),
    # A-SANSCOUT : en écart, non valorisable.
    ("DELESTAGE", JEU, "A-SANSCOUT", D(3)),
    # Inconnu de la base article, et une ligne sans code article.
    ("DELESTAGE", JEU, "X-INCONNU", D(7)),
    ("DELESTAGE", JEU, None, D(99)),
    # Avant le début d'historique : ignoré.
    ("DELESTAGE", date(2026, 9, 1), "A-CONCORDE", D(1)),
]

PHOTO_MAIN = [
    # Photo de J-1 : dimanche pour lundi, lundi pour mardi, mercredi pour jeudi.
    ("B06HAMBACH", DIM, "A-CONCORDE", D(100)),
    ("B06HAMBACH", LUN, "A-CONCORDE", D(100)),
    ("B06HAMBACH", LUN, "A-CONCORDE", D(100)),      # doublon identique
    ("B06HAMBACH", MER, "A-CONCORDE", D(100)),
    ("B06HAMBACH", DIM, "A-ECART", D(10)),
    ("B06HAMBACH", LUN, "A-ECART", D(10)),
    ("B06HAMBACH", LUN, "A-ECART", D(9)),           # doublon divergent : MAX = 10
    ("B06HAMBACH", DIM, "A-ERPSEUL", D(0)),         # ERP seul, stock nul
    ("B06HAMBACH", DIM, "A-SERIE", D(6)),
    ("B06HAMBACH", LUN, "A-SERIE", D(6)),
    ("B06HAMBACH", MER, "A-SERIE", D(6)),
    ("B06HAMBACH", MER, "A-SANSCOUT", D(4)),
    # Photo du mardi : lue par mercredi, qui n'a pas de relevé → non comparée.
    ("B06HAMBACH", MAR, "A-CONCORDE", D(100)),
    # Autre emplacement : hors périmètre.
    ("B01PRODUCTION", DIM, "A-CONCORDE", D(5000)),
]


def _fait(scenario, jour: date, article: str) -> dict:
    colonnes = [nom for nom in TABLES_HAMBACH[1].column_names if nom != "loaded_at"]
    for ligne in scenario["fact_stock_hambach"]:
        if ligne[0] == jour and ligne[2] == article:
            return dict(zip(colonnes, ligne, strict=True))
    raise AssertionError(f"Aucune ligne pour {article} le {jour}.")


class ReglesDuRapprochement:
    """Attentes communes ; la sous-classe fournit la fixture ``scenario``."""

    def test_seuls_les_jours_avec_releve_sont_compares(self, scenario) -> None:
        jours = {ligne[0] for ligne in scenario["fact_stock_hambach"]}
        assert jours == {LUN, MAR, JEU}

    def test_le_releve_de_j_est_compare_a_la_photo_de_j_moins_1(self, scenario) -> None:
        lundi = _fait(scenario, LUN, "A-CONCORDE")
        assert lundi["qte_erp"] == 100 and lundi["qte_logistique"] == 100
        assert lundi["statut"] == "CONCORDANT"

    def test_les_lignes_du_releve_sont_sommees(self, scenario) -> None:
        mardi = _fait(scenario, MAR, "A-CONCORDE")
        assert mardi["qte_logistique"] == 100 and mardi["statut"] == "CONCORDANT"

    def test_un_ecart_est_signe_logisticien_moins_erp_et_valorise(self, scenario) -> None:
        lundi = _fait(scenario, LUN, "A-ECART")
        assert lundi["statut"] == "ECART"
        assert lundi["ecart"] == -2
        assert lundi["qte_commune"] == 8 and lundi["qte_max"] == 10
        assert lundi["ecart_valorise"] == D("-5.000000")

    def test_un_doublon_erp_divergent_retient_la_plus_grande_valeur(self, scenario) -> None:
        mardi = _fait(scenario, MAR, "A-ECART")
        assert mardi["qte_erp"] == 10 and mardi["statut"] == "CONCORDANT"
        assert mardi["statut_veille"] == "ECART"

    def test_un_article_d_un_seul_cote_garde_l_autre_quantite_vide(self, scenario) -> None:
        erp_seul = _fait(scenario, LUN, "A-ERPSEUL")
        assert erp_seul["statut"] == "ERP_SEUL"
        assert erp_seul["qte_logistique"] is None and erp_seul["ecart"] == 0

        logistique_seul = _fait(scenario, LUN, "A-LOGSEUL")
        assert logistique_seul["statut"] == "LOGISTIQUE_SEUL"
        assert logistique_seul["qte_erp"] is None
        assert logistique_seul["ecart"] == D("12.5")
        assert logistique_seul["qte_commune"] == 0

    def test_la_serie_d_ecart_compte_les_jours_de_stock_consecutifs(self, scenario) -> None:
        series = [_fait(scenario, jour, "A-SERIE")["jours_en_ecart"] for jour in (LUN, MAR, JEU)]
        assert series == [1, 2, 3], "Un jour sans relevé ne rompt pas la série."
        assert _fait(scenario, LUN, "A-SERIE")["statut_veille"] is None
        assert _fait(scenario, LUN, "A-CONCORDE")["jours_en_ecart"] == 0

    def test_un_article_hors_referentiel_est_conserve_et_marque(self, scenario) -> None:
        inconnu = _fait(scenario, JEU, "X-INCONNU")
        assert inconnu["dans_referentiel"] is False
        assert inconnu["categorie"] == "NON RENSEIGNE"
        assert _fait(scenario, JEU, "A-SANSCOUT")["dans_referentiel"] is True

    def test_un_ecart_sans_cout_standard_n_est_pas_valorise(self, scenario) -> None:
        ligne = _fait(scenario, JEU, "A-SANSCOUT")
        assert ligne["ecart"] == -1 and ligne["ecart_valorise"] is None
        assert ligne["programme"] == "NON RENSEIGNE"

    def test_la_couverture_quotidienne_distingue_les_sources(self, scenario) -> None:
        par_jour = {ligne[0]: ligne for ligne in scenario["dq_stock_hambach_jour"]}
        # (jour ouvré, relevé, photo ERP)
        assert par_jour[LUN][2:5] == (True, True, True)
        assert par_jour[MER][2:5] == (True, False, True), "Photo sans relevé."
        assert par_jour[date(2026, 9, 19)][2:5] == (False, False, False), "Samedi."
        assert min(par_jour) == DEBUT and max(par_jour) == JEU
        # Mardi lit la photo du lundi : 1 doublon identique, 1 divergent.
        assert par_jour[MAR][8:10] == (2, 1)

    def test_les_controles_mesurent_ce_qu_ils_annoncent(self, scenario) -> None:
        valeurs = {ligne[0]: ligne[3] for ligne in scenario["dq_controles_hambach"]}
        assert valeurs["aucun_releve_logistique"] == 0
        assert valeurs["grain_duplique"] == 0
        assert valeurs["reconciliation_releve"] == 0
        assert valeurs["articles_hors_referentiel"] == 1
        assert valeurs["ecarts_sans_cout_standard"] == 1
        assert valeurs["doublons_erp_divergents"] == 1
        assert valeurs["doublons_erp_identiques"] == 1
        assert valeurs["releve_sans_article"] == 1
        assert valeurs["photo_erp_absente"] == 0
        # Du 16 au 24 septembre : sept jours ouvrés, dont trois avec relevé.
        assert valeurs["jours_ouvres_sans_releve"] == 4

    def test_aucun_controle_bloquant_n_est_en_anomalie(self, scenario) -> None:
        bloquants = [
            ligne[0] for ligne in scenario["dq_controles_hambach"]
            if ligne[1] == "ERREUR" and ligne[5]
        ]
        assert bloquants == []
