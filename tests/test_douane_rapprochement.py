"""Rapprochement du bordereau et des factures.

Deux familles de tests. La première vérifie que le transport de référence
redonne, sans aucune alerte, les valeurs du classeur rempli à la main. La
seconde abîme ce transport, une incohérence à la fois, et vérifie que chacune
est relevée — et relevée sous son vrai nom.
"""

from __future__ import annotations

import copy

import pytest

from app.server.douane.modeles import ExtractionBL, Transport
from app.server.douane.parametres import parametres_par_defaut
from app.server.douane.rapprochement import (
    cle,
    cle_document,
    consolider_bl,
    consolider_factures,
    rapprocher,
)
from tests.douane_jeu import (
    ARTICLE_1,
    ARTICLE_2,
    bl_reference,
    blocs_bl,
    brut_bl,
    brut_facture_1,
    brut_facture_2,
    facture,
    factures_reference,
    lecture,
    unites,
)

PARAMETRES = parametres_par_defaut()


def codes(rapprochement, niveau: str | None = None) -> list[str]:
    return [c.code for c in rapprochement.controles if niveau is None or c.niveau == niveau]


def un_controle(rapprochement, code: str):
    trouves = [c for c in rapprochement.controles if c.code == code]
    assert len(trouves) == 1, f"{code} : {len(trouves)} contrôle(s), {codes(rapprochement)}"
    return trouves[0]


class TestCles:
    @pytest.mark.parametrize("a, b", [("mass-00050668", "MASS 00050668"), ("X6115", " x6115 ")])
    def test_la_casse_et_la_ponctuation_ne_distinguent_pas(self, a: str, b: str) -> None:
        assert cle(a) == cle(b)

    def test_les_zeros_de_tete_d_un_numero_de_document_sont_ignores(self) -> None:
        assert cle_document("0000001152") == cle_document("1152")
        assert cle_document("0000001152") != cle_document("1153")


class TestTransportDeReference:
    def test_aucune_anomalie_ni_avertissement(self) -> None:
        resultat = rapprocher(bl_reference(), factures_reference(), PARAMETRES)
        assert codes(resultat, "anomalie") == []
        assert codes(resultat, "avertissement") == []

    def test_la_proposition_redonne_les_valeurs_du_classeur(self) -> None:
        proposition = rapprocher(bl_reference(), factures_reference(), PARAMETRES).proposition
        assert proposition.numero_bl == "0000001152"
        assert proposition.factures == ["I000009130", "I000009131"]
        assert proposition.commandes == ["98519409", "98519410"]
        assert [(ligne.reference_client, ligne.quantite) for ligne in proposition.lignes] == [
            ("9880636980", 112), ("9880637080", 224),
        ]
        assert {ligne.designation for ligne in proposition.lignes} == {"SMART CAR 70 kw GUIDE ELECTR"}
        assert proposition.poids_brut_marchandise_kg == pytest.approx(15657.6)
        assert [(e.type_uc, e.quantite) for e in proposition.emballages] == [("X6115", 42)]
        assert proposition.poids_emballages_kg == 5544
        assert proposition.valeur_douane_emballages == 27720

    def test_la_proposition_est_validable_telle_quelle(self) -> None:
        proposition = rapprocher(bl_reference(), factures_reference(), PARAMETRES).proposition
        transport = Transport.model_validate(proposition.model_dump())
        assert transport.nombre_emballages == 42

    def test_les_constats_sans_ecart_restent_des_informations(self) -> None:
        resultat = rapprocher(bl_reference(), factures_reference(), PARAMETRES)
        # Bordereau numérisé, et nomenclature de facture (850152…) différente
        # du HS code du classeur (850153…) : deux constats, aucun blocage.
        assert sorted(codes(resultat)) == ["bl_image", "hs_code_different"]


class TestEnTeteRepete:
    """Le piège du bordereau : l'en-tête d'article réimprimé à chaque page."""

    def test_la_quantite_est_la_somme_des_unites_pas_celle_de_la_colonne_expedie(self) -> None:
        bl = bl_reference()
        assert sum(bloc.expedie or 0 for bloc in bl.blocs) == 672  # la somme naïve
        articles, controles = consolider_bl(bl)
        assert [article.quantite for article in articles] == [112, 224]
        assert controles == []

    def test_un_article_reparti_sur_plusieurs_pages_reste_un_article(self) -> None:
        articles, _ = consolider_bl(bl_reference())
        assert [article.pages for article in articles] == [[1, 2], [3, 4, 5]]
        assert [article.nombre_uc for article in articles] == [14, 28]
        assert [article.expedie_annonce for article in articles] == [[112], [224]]

    def test_un_bloc_sans_en_tete_se_rattache_a_l_article_precedent(self) -> None:
        articles, _ = consolider_bl(bl_reference())
        assert articles[1].reference_client == ARTICLE_2["reference_client"]
        assert articles[1].uc_par_type == {"X6115": 28}

    def test_un_en_tete_lu_avec_la_seule_reference_client_est_reconnu(self) -> None:
        blocs = blocs_bl()
        blocs[1]["numero_article"] = None  # illisible sur la page 2
        articles, controles = consolider_bl(bl_reference(blocs=blocs))
        assert [article.quantite for article in articles] == [112, 224]
        assert controles == []

    def test_un_article_qui_revient_plus_loin_n_est_pas_dedouble(self) -> None:
        blocs = blocs_bl()
        blocs.append(blocs.pop(1))  # la suite de l'article 1 arrive après l'article 2
        articles, _ = consolider_bl(bl_reference(blocs=blocs))
        assert [article.quantite for article in articles] == [112, 224]

    def test_des_unites_sans_aucun_en_tete_sont_gardees_et_signalees(self) -> None:
        bl = bl_reference(blocs=[{"page": 1, "unites": unites("Z", 1, 3)}], nombre_total_um=3)
        articles, controles = consolider_bl(bl)
        assert articles[0].quantite == 24
        assert [c.code for c in controles] == ["bl_article_sans_reference"]


class TestIncoherencesDuBordereau:
    def test_une_unite_manquante_contredit_la_colonne_expedie(self) -> None:
        blocs = blocs_bl()
        blocs[0]["unites"].pop()
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        assert "104" in un_controle(resultat, "bl_somme_expedie").detail
        assert "112" in un_controle(resultat, "bl_somme_expedie").detail
        un_controle(resultat, "bl_nombre_uc")
        un_controle(resultat, "bl_total_um")
        # La proposition retient la somme des unités, et l'écart avec la facture ressort.
        assert resultat.proposition.lignes[0].quantite == 104
        assert un_controle(resultat, "quantite_differente").niveau == "anomalie"

    def test_une_unite_relue_ne_compte_qu_une_fois(self) -> None:
        blocs = blocs_bl()
        blocs[1]["unites"].insert(0, blocs[0]["unites"][-1])  # dernière ligne de la page 1 répétée
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        assert resultat.proposition.lignes[0].quantite == 112
        assert un_controle(resultat, "bl_uc_en_double").niveau == "avertissement"
        assert codes(resultat, "anomalie") == []

    def test_une_quantite_illisible_est_une_anomalie(self) -> None:
        blocs = blocs_bl()
        blocs[0]["unites"][0][1] = None
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        un_controle(resultat, "bl_quantite_illisible")

    def test_une_quantite_expedie_qui_change_d_une_page_a_l_autre(self) -> None:
        blocs = blocs_bl()
        blocs[1]["expedie"] = 40
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        un_controle(resultat, "bl_expedie_variable")
        # 112 reste annoncé sur la page 1 : la somme des unités n'est pas contredite.
        assert "bl_somme_expedie" not in codes(resultat)

    def test_sans_numero_ni_ligne_le_bordereau_est_inexploitable(self) -> None:
        resultat = rapprocher(
            bl_reference(numero_bl=None, blocs=[], nombre_total_um=None), [], PARAMETRES
        )
        assert {"bl_numero_absent", "bl_sans_ligne", "aucune_facture"} <= set(codes(resultat))
        assert resultat.proposition.lignes == []

    def test_un_fichier_qui_n_est_pas_un_bordereau(self) -> None:
        resultat = rapprocher(bl_reference(type_document="facture"), factures_reference(), PARAMETRES)
        assert "facture" in un_controle(resultat, "bl_type_document").detail

    def test_les_alertes_de_lecture_remontent(self) -> None:
        bl = bl_reference().model_copy(
            update={"lecture": lecture("BL.pdf", 6, alertes=["Le numéro de bordereau change."])}
        )
        resultat = rapprocher(bl, factures_reference(), PARAMETRES)
        assert un_controle(resultat, "lecture_incertaine").documents == ["BL.pdf"]


class TestIncoherencesEntreDocuments:
    def test_une_facture_d_un_autre_bordereau(self) -> None:
        brut = brut_facture_1()
        brut["lignes"][0]["bon_de_livraison"] = "0000001153"
        resultat = rapprocher(bl_reference(), [facture(brut), facture(brut_facture_2())], PARAMETRES)
        controle = un_controle(resultat, "facture_autre_bl")
        assert controle.niveau == "anomalie"
        assert "0000001153" in controle.detail and "0000001152" in controle.detail
        assert controle.documents == ["BL_1152.pdf", "Facture_I000009130.pdf"]

    def test_le_numero_de_bordereau_se_compare_sans_les_zeros_de_tete(self) -> None:
        brut = brut_facture_1()
        brut["lignes"][0]["bon_de_livraison"] = "1152"
        resultat = rapprocher(bl_reference(), [facture(brut), facture(brut_facture_2())], PARAMETRES)
        assert "facture_autre_bl" not in codes(resultat)

    def test_une_facture_qui_ne_cite_aucun_bordereau(self) -> None:
        brut = brut_facture_1()
        brut["lignes"][0]["bon_de_livraison"] = None
        resultat = rapprocher(bl_reference(), [facture(brut), facture(brut_facture_2())], PARAMETRES)
        assert un_controle(resultat, "facture_sans_bl").niveau == "avertissement"

    def test_des_quantites_differentes_par_article(self) -> None:
        brut = brut_facture_2()
        brut["lignes"][0]["quantite"] = 16
        brut["lignes"][0]["montant"] = round(16 * 1054.27, 2)
        brut["total_ht"] = round(232 * 1054.27, 2)
        resultat = rapprocher(bl_reference(), [facture(brut_facture_1()), facture(brut)], PARAMETRES)
        controle = un_controle(resultat, "quantite_differente")
        assert "224" in controle.detail and "232" in controle.detail
        # Le bordereau fait foi : la proposition ne suit pas la facture.
        assert resultat.proposition.lignes[1].quantite == 224

    def test_une_facture_manquante(self) -> None:
        resultat = rapprocher(bl_reference(), [facture(brut_facture_1())], PARAMETRES)
        controle = un_controle(resultat, "article_non_facture")
        assert ARTICLE_2["reference_client"] in controle.titre

    def test_un_article_facture_absent_du_bordereau(self) -> None:
        bl = bl_reference(blocs=blocs_bl()[:2], nombre_total_um=14)
        resultat = rapprocher(bl, factures_reference(), PARAMETRES)
        controle = un_controle(resultat, "article_non_livre")
        assert "I000009131" in controle.detail

    def test_une_facture_chargee_deux_fois_ne_double_pas_les_quantites(self) -> None:
        factures = [*factures_reference(), facture(brut_facture_1(), "copie.pdf")]
        resultat = rapprocher(bl_reference(), factures, PARAMETRES)
        controle = un_controle(resultat, "facture_en_double")
        assert controle.documents == ["Facture_I000009130.pdf", "copie.pdf"]
        assert "quantite_differente" not in codes(resultat)
        assert resultat.proposition.factures == ["I000009130", "I000009131"]

    def test_une_reference_client_differente_pour_le_meme_article(self) -> None:
        brut = brut_facture_1()
        brut["lignes"][0]["reference_client"] = "9880636999"
        resultat = rapprocher(bl_reference(), [facture(brut), facture(brut_facture_2())], PARAMETRES)
        assert un_controle(resultat, "reference_client_differente").niveau == "anomalie"

    def test_une_commande_differente(self) -> None:
        resultat = rapprocher(
            bl_reference(),
            [facture(brut_facture_1(commande_vente="98519999")), facture(brut_facture_2())],
            PARAMETRES,
        )
        assert un_controle(resultat, "commande_differente").niveau == "avertissement"
        # Les commandes du bordereau d'abord, celle que seule la facture cite ensuite.
        assert resultat.proposition.commandes == ["98519409", "98519410", "98519999"]

    def test_un_numero_d_ordre_du_bordereau_absent_des_factures(self) -> None:
        blocs = blocs_bl()
        blocs[0]["unites"][0][2] = "OF-INCONNU"
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        assert "OF-INCONNU" in un_controle(resultat, "ordre_absent_facture").detail

    def test_un_fichier_charge_comme_facture_qui_n_en_est_pas_une(self) -> None:
        brut = brut_facture_1(type_document="bordereau_de_livraison")
        resultat = rapprocher(bl_reference(), [facture(brut), facture(brut_facture_2())], PARAMETRES)
        un_controle(resultat, "facture_type_document")


class TestFactures:
    def test_les_lignes_d_un_meme_article_s_additionnent(self) -> None:
        articles, controles = consolider_factures(factures_reference())
        assert [(a.numero_article, a.quantite) for a in articles] == [
            (ARTICLE_1["numero_article"], 112), (ARTICLE_2["numero_article"], 224),
        ]
        assert articles[1].montant == pytest.approx(236156.48)
        assert controles == []

    def test_la_suite_d_une_liste_de_numeros_d_ordre_rejoint_sa_ligne(self) -> None:
        articles, _ = consolider_factures([facture(brut_facture_2())])
        assert len(articles[0].numeros_ordre) == 12

    def test_un_montant_de_ligne_incoherent(self) -> None:
        brut = brut_facture_1()
        brut["lignes"][0]["prix_unitaire"] = 1005.89  # un chiffre mal lu
        _, controles = consolider_factures([facture(brut)])
        assert [c.code for c in controles] == ["facture_calcul_ligne"]

    def test_un_total_qui_n_est_pas_la_somme_des_lignes(self) -> None:
        brut = brut_facture_2()
        del brut["lignes"][-1]  # une ligne omise à la lecture
        _, controles = consolider_factures([facture(brut)])
        assert [c.code for c in controles] == ["facture_calcul_total"]

    def test_une_facture_sans_numero(self) -> None:
        _, controles = consolider_factures([facture(brut_facture_1(numero_facture=None), "x.pdf")])
        assert controles[0].code == "facture_numero_absent"
        assert controles[0].documents == ["x.pdf"]


class TestParametrage:
    def test_un_article_absent_du_parametrage(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.articles.pop(0)
        resultat = rapprocher(bl_reference(), factures_reference(), parametres)
        controle = un_controle(resultat, "article_non_parametre")
        assert ARTICLE_1["reference_client"] in controle.titre
        ligne = resultat.proposition.lignes[0]
        # À défaut de désignation paramétrée, celle du bordereau ; le poids reste à saisir.
        assert (ligne.designation, ligne.poids_brut_unitaire_kg) == ("MACHINE ELECTRIB", 0)
        # Poids incomplet : la comparaison avec le bordereau n'aurait aucun sens.
        assert "poids_net" not in codes(resultat)

    def test_un_emballage_absent_du_parametrage(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.emballages.clear()
        resultat = rapprocher(bl_reference(), factures_reference(), parametres)
        assert "X6115" in un_controle(resultat, "emballage_non_parametre").titre
        assert resultat.proposition.emballages[0].quantite == 42

    def test_un_type_d_uc_illisible(self) -> None:
        blocs = blocs_bl()
        for bloc in blocs[:2]:
            bloc["type_uc"] = None
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        assert un_controle(resultat, "emballage_non_parametre").titre == "Type d'emballage illisible"
        assert {e.type_uc: e.quantite for e in resultat.proposition.emballages} == {
            "": 14, "X6115": 28,
        }

    def test_un_poids_hors_tolerance(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.articles[0].poids_brut_unitaire_kg = 56.6
        resultat = rapprocher(bl_reference(), factures_reference(), parametres)
        assert {"poids_net", "poids_brut"} <= set(codes(resultat, "avertissement"))

    def test_la_tolerance_de_poids_est_parametrable(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.articles[0].poids_brut_unitaire_kg = 56.6
        parametres.controles.tolerance_poids_pct = 20
        resultat = rapprocher(bl_reference(), factures_reference(), parametres)
        assert codes(resultat, "avertissement") == []

    def test_un_incoterm_different_de_celui_du_bordereau(self) -> None:
        resultat = rapprocher(
            bl_reference(incoterm="DAP KRAGUJEVAC"), factures_reference(), PARAMETRES
        )
        un_controle(resultat, "incoterm_different")

    def test_le_lieu_de_l_incoterm_ne_declenche_rien(self) -> None:
        # Bordereau « FCA HAGONDANGE », paramétrage « FCA TREMERY/FRANCE » : même règle.
        resultat = rapprocher(bl_reference(), factures_reference(), PARAMETRES)
        assert "incoterm_different" not in codes(resultat)

    def test_un_hs_code_coherent_avec_les_factures_ne_dit_rien(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.expedition.hs_code_marchandise = "85015230"
        resultat = rapprocher(bl_reference(), factures_reference(), parametres)
        assert "hs_code_different" not in codes(resultat)


class TestLectureTolerante:
    def test_les_nombres_ecrits_a_la_francaise_sont_compris(self) -> None:
        brut = brut_bl()
        brut["poids_brut_total_kg"] = "21 245,00 kg"
        brut["blocs"][0]["expedie"] = "112,00"
        brut["blocs"][0]["unites"][0][1] = "8,000"
        bl = ExtractionBL.model_validate(brut)
        assert (bl.poids_brut_total_kg, bl.blocs[0].expedie, bl.blocs[0].unites[0].quantite) == (
            21245, 112, 8,
        )

    def test_un_numero_lu_comme_un_nombre_redevient_une_chaine(self) -> None:
        bl = ExtractionBL.model_validate(brut_bl(numero_bl=1152))
        assert bl.numero_bl == "1152"

    def test_les_controles_sont_tries_par_gravite(self) -> None:
        blocs = blocs_bl()
        blocs[0]["unites"].pop()
        resultat = rapprocher(bl_reference(blocs=blocs), factures_reference(), PARAMETRES)
        niveaux = [c.niveau for c in resultat.controles]
        assert niveaux == sorted(niveaux, key=["anomalie", "avertissement", "information"].index)
