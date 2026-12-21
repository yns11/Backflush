"""Mise en page des documents et brouillon de courriel.

Les PDF produits sont relus par la bibliothèque qui lit ceux de l'ERP : ce qui
est vérifié est ce qu'un destinataire lira, pas ce que le code croit avoir écrit.
"""

from __future__ import annotations

import copy
import email
from datetime import date
from email import policy

import pypdfium2 as pdfium
import pytest

from app.server.douane.courriel import (
    PieceJointe,
    nom_de_fichier,
    preparer_courriel,
    substituer,
)
from app.server.douane.documents import (
    format_entier,
    format_nombre,
    generer_packing_list,
    generer_proforma,
)
from app.server.douane.modeles import Transport
from app.server.douane.parametres import (
    VARIABLES_COURRIEL,
    Courriel,
    ParametresDouane,
    parametres_par_defaut,
)
from tests.douane_jeu import TRANSPORT_REFERENCE

JOUR = date(2026, 12, 21)
TRANSPORT = Transport.model_validate(TRANSPORT_REFERENCE)
PARAMETRES = parametres_par_defaut()


def pages(pdf: bytes) -> list[str]:
    document = pdfium.PdfDocument(pdf)
    try:
        return [document[i].get_textpage().get_text_bounded() for i in range(len(document))]
    finally:
        document.close()


class TestFormats:
    @pytest.mark.parametrize(
        "valeur, attendu",
        [(15657.6, "15,657.6"), (224, "224"), (46.6, "46.6"), (132.0, "132"), (0.125, "0.125")],
    )
    def test_les_nombres_perdent_leurs_zeros_inutiles(self, valeur: float, attendu: str) -> None:
        assert format_nombre(valeur) == attendu

    @pytest.mark.parametrize(
        "valeur, attendu", [(15657.6, "15,658"), (5544, "5,544"), (0.5, "1"), (2.5, "3")]
    )
    def test_l_arrondi_a_l_unite_est_commercial(self, valeur: float, attendu: str) -> None:
        assert format_entier(valeur) == attendu


class TestPackingList:
    def test_la_page_marchandise_porte_les_valeurs_du_classeur(self) -> None:
        marchandise, _ = pages(generer_packing_list(TRANSPORT, PARAMETRES, JOUR))
        for attendu in (
            "PAGE 1/2", "PACKING LIST", "Invoice Number(s)", "I000009130", "I000009131",
            "21/12/2026", "15,658 KGS", "98519409/ 98519410", "FCA TREMERY/FRANCE",
            "HS code: 85015350", "1910x1150mm", "9880636980", "9880637080",
            "SMART CAR 70 kw GUIDE ELECTR", "112", "224", "46.6 KGS",
            "FCA SRBIJA D.D.O. KRAGUJEVAC", "accounting@emotors.com", "RCS Versailles 840 539 357",
        ):
            assert attendu in marchandise, attendu
        assert "\n42\r\n" in marchandise or "42" in marchandise.split()

    def test_la_page_emballages(self) -> None:
        _, emballages = pages(generer_packing_list(TRANSPORT, PARAMETRES, JOUR))
        for attendu in (
            "PAGE 2/2", "Proforma invoice Number", "0000001152", "5,544 KGS",
            "RETURNABLE PACKAGING", "HS code: 73269040", "TEMPORARY EXPORTATION", "X6115",
            "PALLET RETURNABLE METAL PACKAGING X6115", "132 KGS",
        ):
            assert attendu in emballages, attendu
        assert "I000009130" not in emballages

    def test_sans_emballage_la_packing_list_tient_en_une_page(self) -> None:
        transport = TRANSPORT.model_copy(update={"emballages": []})
        (page,) = pages(generer_packing_list(transport, PARAMETRES, JOUR))
        assert "PAGE 1/1" in page

    def test_un_grand_nombre_de_lignes_se_poursuit_sur_la_page_suivante(self) -> None:
        brut = copy.deepcopy(TRANSPORT_REFERENCE)
        brut["lignes"] = [
            {"reference_client": f"REF{rang:04d}", "designation": f"Article {rang}",
             "quantite": rang, "poids_brut_unitaire_kg": 1}
            for rang in range(1, 61)
        ]
        lues = pages(generer_packing_list(Transport.model_validate(brut), PARAMETRES, JOUR))
        assert len(lues) == 4  # trois pages de marchandise, une d'emballages
        assert "PAGE 1/4" in lues[0] and "PAGE 4/4" in lues[3]
        references = [mot for page in lues[:3] for mot in page.split() if mot.startswith("REF")]
        assert references == [f"REF{rang:04d}" for rang in range(1, 61)]  # ni perte ni doublon

    def test_la_numerotation_des_lignes_est_une_option(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        sans = pages(generer_packing_list(TRANSPORT, parametres, JOUR))[0]
        parametres.mentions.numeroter_lignes = True
        avec = pages(generer_packing_list(TRANSPORT, parametres, JOUR))[0]
        assert len(avec.split()) == len(sans.split()) + 2

    def test_un_texte_trop_long_ou_hors_jeu_de_caracteres_ne_casse_rien(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.client.adresse_postale = "PREDUZEĆE ČAČAK Đ\n" + "Très longue ligne " * 30
        brut = copy.deepcopy(TRANSPORT_REFERENCE)
        brut["lignes"][0]["designation"] = "Désignation interminable " * 8
        brut["factures"] = [f"I{rang:09d}" for rang in range(20)]
        page = pages(generer_packing_list(Transport.model_validate(brut), parametres, JOUR))[0]
        assert "PREDUZECE CACAK D" in page  # translittéré, pas remplacé par un carré
        assert "I000000019" in page


class TestProforma:
    def test_la_proforma_porte_la_valeur_en_douane(self) -> None:
        (page,) = pages(generer_proforma(TRANSPORT, PARAMETRES, JOUR))
        for attendu in (
            "PAGE 1/1", "PROFORMA INVOICE", "0000001152", "21/12/2026", "5,544 KGS",
            "HS code: 73269040", "PACKAGING WITHOUT COMMERCIAL VALUE (RETURNABLE)",
            "VALUE FOR CUSTOMS ONLY =", "27,720 €", "660 €",
            "1 PALLET RETURNABLE METAL PACKAGING X6115", "TEMPORARY EXPORTATION",
            "customs only",
        ):
            assert attendu in page, attendu

    def test_le_parametrage_se_retrouve_sur_le_document(self) -> None:
        parametres = copy.deepcopy(PARAMETRES)
        parametres.expedition.incoterm = "DAP KRAGUJEVAC"
        parametres.expedition.hs_code_emballage = "73269098"
        parametres.client.code_client = "C-000043"
        (page,) = pages(generer_proforma(TRANSPORT, parametres, JOUR))
        assert "DAP KRAGUJEVAC" in page and "HS code: 73269098" in page and "C-000043" in page


class TestCourriel:
    def brouillon(self, parametres: ParametresDouane | None = None, **pieces):
        parametres = parametres or self.parametres()
        pieces.setdefault("bordereau", PieceJointe("BL_1152.pdf", b"%PDF-bl"))
        pieces.setdefault("factures", [PieceJointe("Facture_I000009130.pdf", b"%PDF-f1"),
                                       PieceJointe("Facture_I000009131.pdf", b"%PDF-f2")])
        return preparer_courriel(
            TRANSPORT, parametres, JOUR, packing_list=b"%PDF-pl", proforma=b"%PDF-pf", **pieces
        )

    @staticmethod
    def parametres(**courriel) -> ParametresDouane:
        parametres = parametres_par_defaut()
        parametres.courriel = Courriel(
            destinataires=["douane@exemple.fr", "transit@exemple.fr"],
            copie=["logistique@exemple.fr"],
            **courriel,
        )
        return parametres

    @staticmethod
    def relire(contenu: bytes):
        return email.message_from_bytes(contenu, policy=policy.default)

    def test_le_brouillon_s_ouvre_en_redaction_avec_tout_en_place(self) -> None:
        brouillon = self.brouillon()
        message = self.relire(brouillon.contenu)
        assert brouillon.nom_fichier == "Transport_0000001152.eml"
        assert message["X-Unsent"] == "1"
        assert message["To"] == "douane@exemple.fr, transit@exemple.fr"
        assert message["Cc"] == "logistique@exemple.fr"
        assert message["Subject"] == "Transport 0000001152 – Packing List & Proforma Invoice"
        assert message["From"] is None  # Outlook y met le compte de l'utilisateur
        corps = message.get_body(("plain",)).get_content()
        assert "transport 0000001152 (42 palettes)" in corps
        assert "Factures : I000009130, I000009131" in corps
        assert "- Packing_List_0000001152.pdf" in corps
        assert "{" not in corps
        assert "<div>Bonjour,</div>" in message.get_body(("html",)).get_content()

    def test_les_pieces_jointes_sont_les_quatre_familles_de_documents(self) -> None:
        brouillon = self.brouillon()
        jointes = list(self.relire(brouillon.contenu).iter_attachments())
        assert [piece.get_filename() for piece in jointes] == [
            "BL_1152.pdf", "Facture_I000009130.pdf", "Facture_I000009131.pdf",
            "Packing_List_0000001152.pdf", "Proforma_Invoice_0000001152.pdf",
        ]
        assert {piece.get_content_type() for piece in jointes} == {"application/pdf"}
        assert jointes[3].get_content() == b"%PDF-pl"
        assert brouillon.pieces == tuple(piece.get_filename() for piece in jointes)

    def test_la_liste_des_pieces_jointes_est_un_parametre(self) -> None:
        parametres = self.parametres()
        parametres.courriel.pieces_jointes.bordereau = False
        parametres.courriel.pieces_jointes.factures = False
        assert self.brouillon(parametres).pieces == (
            "Packing_List_0000001152.pdf", "Proforma_Invoice_0000001152.pdf",
        )

    def test_deux_fichiers_de_meme_nom_restent_deux_pieces(self) -> None:
        brouillon = self.brouillon(
            factures=[PieceJointe("facture.pdf", b"1"), PieceJointe("Facture.PDF", b"2"),
                      PieceJointe("C:\\Users\\x\\..\\scan", b"3")]
        )
        assert brouillon.pieces[1:4] == ("facture.pdf", "Facture (2).pdf", "scan.pdf")

    def test_un_gabarit_malmene_ne_fait_ni_erreur_ni_fuite(self) -> None:
        parametres = self.parametres(
            objet="BL {numero_bl} {inconnue} {",
            corps="{0.__class__} {numero_bl.__class__} }{ {date}",
        )
        message = self.relire(self.brouillon(parametres).contenu)
        assert message["Subject"] == "BL 0000001152 {inconnue} {"
        corps = message.get_body(("plain",)).get_content()
        assert "{0.__class__} {numero_bl.__class__} }{ 21/12/2026" in corps

    def test_un_numero_de_bordereau_ne_peut_pas_injecter_d_en_tete(self) -> None:
        transport = TRANSPORT.model_copy(update={"numero_bl": "1152\r\nBcc: pirate@exemple.fr"})
        message = self.relire(
            preparer_courriel(transport, self.parametres(), JOUR, bordereau=None, factures=[],
                              packing_list=b"x", proforma=b"y").contenu
        )
        assert message["Bcc"] is None
        assert "Bcc: pirate@exemple.fr" in message["Subject"]

    def test_les_variables_documentees_sont_exactement_celles_qui_sont_remplacees(self) -> None:
        gabarit = " ".join(f"{{{nom}}}" for nom in VARIABLES_COURRIEL)
        assert "{" not in substituer(gabarit, dict.fromkeys(VARIABLES_COURRIEL, "x"))
        corps = self.relire(self.brouillon(self.parametres(corps=gabarit)).contenu)
        assert "{" not in corps.get_body(("plain",)).get_content()

    @pytest.mark.parametrize(
        "nom, attendu",
        [("../../etc/passwd", "passwd"), ('a<b>:"c".pdf', "a_b_c_.pdf"), ("  ", "document.pdf")],
    )
    def test_les_noms_de_fichier_sont_assainis(self, nom: str, attendu: str) -> None:
        assert nom_de_fichier(nom) == attendu


class TestParametres:
    def test_les_valeurs_d_origine_sont_celles_du_classeur(self) -> None:
        assert PARAMETRES.article("9880636980").poids_brut_unitaire_kg == 46.6
        assert PARAMETRES.emballage("x6115").prix_unitaire == 660
        assert PARAMETRES.expedition.hs_code_marchandise == "85015350"

    def test_une_cle_en_double_est_refusee(self) -> None:
        brut = PARAMETRES.model_dump()
        brut["articles"].append(brut["articles"][0])
        with pytest.raises(ValueError, match="figure deux fois"):
            ParametresDouane.model_validate(brut)

    @pytest.mark.parametrize("adresse", ["pas-une-adresse", "a@b.fr\nBcc: x@y.fr", "a b@c.fr"])
    def test_une_adresse_de_messagerie_invalide_est_refusee(self, adresse: str) -> None:
        with pytest.raises(ValueError):
            Courriel(destinataires=[adresse])

    def test_un_document_enregistre_par_une_autre_version_reste_lisible(self) -> None:
        relu = ParametresDouane.model_validate(
            {"expedition": {"incoterm": "DAP", "champ_futur": 1}, "inconnu": True}
        )
        assert relu.expedition.incoterm == "DAP"
        assert relu.expedition.hs_code_emballage == "73269040"  # défaut conservé
