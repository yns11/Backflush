"""Lecture des PDF et transcription par le modèle.

Le modèle est remplacé par un faux client : ces tests ne vérifient pas que le
modèle lit bien — seul un essai sur le vrai endpoint le dit — mais que tout ce
qui l'entoure tient : découpage en lots, fusion, relance, réponse tronquée,
pannes de endpoint.
"""

from __future__ import annotations

import json
import threading

import pytest

from app.server.core.config import Settings
from app.server.core.errors import AssistantIndisponibleError
from app.server.douane.erreurs import DocumentIllisibleError, ExtractionImpossibleError
from app.server.douane.extraction import ExtracteurDocuments, _objet_json, _ReponseInexploitable
from app.server.douane.lecture_pdf import lire_pdf
from app.server.douane.modele_ia import ModeleIA
from app.server.douane.rapprochement import consolider_bl
from app.server.douane.reglages import ReglagesDouane
from tests.douane_jeu import (
    FauxClient,
    brut_facture_1,
    pages_demandees,
    pdf_image,
    pdf_texte,
    repondeur_bl,
)

REGLAGES = ReglagesDouane(_env_file=None)


def extracteur(repondre, **reglages) -> tuple[ExtracteurDocuments, FauxClient]:
    client = FauxClient(repondre)
    regles = ReglagesDouane(_env_file=None, **reglages)
    modele = ModeleIA(Settings(_env_file=None), regles, fabrique_client=lambda: client)
    return ExtracteurDocuments(modele, regles), client


class TestLecturePdf:
    def test_un_pdf_avec_couche_texte(self) -> None:
        document = lire_pdf(pdf_texte(["FACTURE I000009130 " * 5, "Suite de la facture " * 5]),
                            "f.pdf", REGLAGES)
        assert [page.numero for page in document.pages] == [1, 2]
        assert document.couche_texte
        assert "I000009130" in document.pages[0].texte
        assert document.pages[0].image_png.startswith(b"\x89PNG")

    def test_un_pdf_image_n_a_pas_de_couche_texte(self) -> None:
        document = lire_pdf(pdf_image(2), "bl.pdf", REGLAGES)
        assert len(document.pages) == 2
        assert not document.couche_texte

    @pytest.mark.parametrize(
        "contenu, extrait",
        [
            (b"", "est vide"),
            (b"PK\x03\x04 ceci est un classeur", "n'est pas un fichier PDF"),
            (b"%PDF-1.7\n ceci n'en est pas un", "endommagé"),
        ],
    )
    def test_les_fichiers_inexploitables_sont_refuses_avec_leur_raison(
        self, contenu: bytes, extrait: str
    ) -> None:
        with pytest.raises(DocumentIllisibleError) as erreur:
            lire_pdf(contenu, "x.pdf", REGLAGES)
        assert extrait in erreur.value.message

    def test_les_plafonds_de_taille_et_de_pages(self) -> None:
        pdf = pdf_texte(["page"] * 3)
        with pytest.raises(DocumentIllisibleError, match="3 pages"):
            lire_pdf(pdf, "x.pdf", ReglagesDouane(_env_file=None, pages_max=2))
        with pytest.raises(DocumentIllisibleError, match="dépasse"):
            lire_pdf(pdf, "x.pdf", ReglagesDouane(_env_file=None, taille_max_fichier_mo=0.0001))

    def test_les_lectures_simultanees_ne_se_marchent_pas_dessus(self) -> None:
        pdf, erreurs = pdf_texte(["texte de la page " * 6] * 3), []

        def lire() -> None:
            try:
                assert len(lire_pdf(pdf, "x.pdf", REGLAGES).pages) == 3
            except Exception as exc:
                erreurs.append(exc)

        fils = [threading.Thread(target=lire) for _ in range(8)]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join()
        assert erreurs == []


class TestMessages:
    def test_chaque_page_part_en_image_et_la_couche_texte_quand_elle_existe(self) -> None:
        service, client = extracteur(lambda _: json.dumps(brut_facture_1()))
        service.lire_facture(pdf_texte(["FACTURE I000009130 " * 5]), "f.pdf")
        contenu = client.appels[0]["messages"][1]["content"]
        assert [p["type"] for p in contenu] == ["text", "image_url", "text", "text"]
        assert contenu[1]["image_url"]["url"].startswith("data:image/png;base64,")
        assert "I000009130" in contenu[2]["text"]

    def test_un_pdf_image_part_sans_couche_texte(self) -> None:
        service, client = extracteur(repondeur_bl)
        service.lire_bl(pdf_image(1), "bl.pdf")
        assert [p["type"] for p in client.appels[0]["messages"][1]["content"]] == [
            "text", "image_url", "text",
        ]

    def test_aucune_temperature_n_est_transmise(self) -> None:
        # Les modèles Claude servis par Databricks la refusent par un 400.
        service, client = extracteur(repondeur_bl)
        service.lire_bl(pdf_image(1), "bl.pdf")
        assert "temperature" not in client.appels[0]
        assert client.appels[0]["model"] == Settings(_env_file=None).llm_endpoint


class TestLots:
    def test_un_bordereau_de_six_pages_est_lu_en_deux_lots_et_fusionne(self) -> None:
        service, client = extracteur(repondeur_bl)
        bl = service.lire_bl(pdf_image(6), "bl.pdf")
        assert sorted(pages_demandees(a["messages"]) for a in client.appels) == [
            [1, 2, 3, 4], [5, 6],
        ]
        # En-tête lu dans le premier lot, pied dans le second, blocs dans l'ordre.
        assert (bl.numero_bl, bl.nombre_total_um, bl.poids_brut_total_kg) == ("0000001152", 42, 21245)
        assert [bloc.page for bloc in bl.blocs] == [1, 2, 3, 4, 5]
        assert bl.lecture.model_dump(exclude={"duree_s"}) == {
            "nom_fichier": "bl.pdf", "pages": 6, "couche_texte": False, "appels": 2, "alertes": [],
        }
        # Et le bloc sans en-tête de la page 5, arrivé par un autre lot, retrouve son article.
        assert [article.quantite for article in consolider_bl(bl)[0]] == [112, 224]

    def test_une_reponse_tronquee_fait_couper_le_lot_en_deux(self) -> None:
        def repondre(messages):
            pages = pages_demandees(messages)
            return ("{", "length") if len(pages) > 2 else repondeur_bl(messages)

        service, client = extracteur(repondre)
        bl = service.lire_bl(pdf_image(4), "bl.pdf")
        assert [pages_demandees(a["messages"]) for a in client.appels] == [
            [1, 2, 3, 4], [1, 2], [3, 4],
        ]
        assert [bloc.page for bloc in bl.blocs] == [1, 2, 3, 4]
        assert bl.lecture.appels == 3

    def test_une_page_seule_tronquee_est_une_erreur_qui_dit_quoi_regler(self) -> None:
        service, _ = extracteur(lambda _: ("{", "length"))
        with pytest.raises(ExtractionImpossibleError) as erreur:
            service.lire_bl(pdf_image(1), "bl.pdf")
        assert "DOUANE_LLM_MAX_TOKENS" in erreur.value.detail

    def test_des_numeros_discordants_d_un_lot_a_l_autre_donnent_une_alerte(self) -> None:
        def repondre(messages):
            brut = json.loads(repondeur_bl(messages))
            brut["numero_bl"] = "0000001152" if 1 in pages_demandees(messages) else "0000009999"
            return json.dumps(brut)

        service, _ = extracteur(repondre)
        bl = service.lire_bl(pdf_image(6), "bl.pdf")
        assert bl.numero_bl == "0000001152"
        assert "0000009999" in bl.lecture.alertes[0]


class TestReponsesDuModele:
    @pytest.mark.parametrize(
        "texte",
        ['{"a": 1}', '```json\n{"a": 1}\n```', 'Voici la transcription :\n{"a": 1}\nBonne journée.'],
    )
    def test_le_json_est_retrouve_meme_entoure(self, texte: str) -> None:
        assert _objet_json(texte) == {"a": 1}

    @pytest.mark.parametrize("texte", ["", "Je ne peux pas lire ce document.", '{"a": ', "[1, 2]"])
    def test_une_reponse_sans_objet_json_est_inexploitable(self, texte: str) -> None:
        with pytest.raises(_ReponseInexploitable):
            _objet_json(texte)

    def test_une_reponse_inexploitable_donne_lieu_a_une_relance_corrective(self) -> None:
        reponses = iter(['Voici : {"numero_facture": }', json.dumps(brut_facture_1())])
        service, client = extracteur(lambda _: next(reponses))
        facture = service.lire_facture(pdf_texte(["FACTURE " * 10]), "f.pdf")
        assert facture.numero_facture == "I000009130"
        assert facture.lecture.appels == 2
        relance = client.appels[1]["messages"]
        assert [m["role"] for m in relance] == ["system", "user", "assistant", "user"]
        assert "JSON invalide" in relance[3]["content"]

    def test_deux_reponses_inexploitables_arretent_la_lecture(self) -> None:
        service, client = extracteur(lambda _: "illisible")
        with pytest.raises(ExtractionImpossibleError):
            service.lire_facture(pdf_texte(["FACTURE " * 10]), "f.pdf")
        assert len(client.appels) == 2  # une relance, pas davantage

    def test_un_contenu_en_blocs_est_lu_comme_un_texte(self) -> None:
        blocs = [{"type": "reasoning", "summary": []},
                 {"type": "text", "text": json.dumps(brut_facture_1())}]
        service, _ = extracteur(lambda _: (blocs, "stop"))
        assert service.lire_facture(pdf_texte(["FACTURE " * 10]), "f.pdf").total_ht == 117699.68


class _ErreurHttp(Exception):
    def __init__(self, statut: int, message: str) -> None:
        super().__init__(message)
        self.status_code = statut
        self.body = {"message": message}


class TestPannes:
    def test_une_panne_de_endpoint_nomme_le_endpoint_et_le_remede(self) -> None:
        def repondre(_):
            raise _ErreurHttp(403, "PERMISSION_DENIED: no Can Query")

        service, _ = extracteur(repondre)
        with pytest.raises(AssistantIndisponibleError) as erreur:
            service.lire_bl(pdf_image(1), "bl.pdf")
        assert "databricks-claude-opus-4-8" in erreur.value.message
        assert "Can Query" in erreur.value.message
        assert erreur.value.detail == "HTTP 403 — PERMISSION_DENIED: no Can Query"

    def test_un_refus_de_max_tokens_est_appris_et_l_appel_rejoue(self) -> None:
        def repondre(messages):
            if "max_tokens" in client.appels[-1]:
                raise _ErreurHttp(400, "Model x does not support the max_tokens parameter.")
            return repondeur_bl(messages)

        service, client = extracteur(repondre)
        assert service.lire_bl(pdf_image(1), "bl.pdf").numero_bl == "0000001152"
        assert ["max_tokens" in appel for appel in client.appels] == [True, False]

    def test_un_modele_desactive_le_dit_sans_appeler_personne(self) -> None:
        client = FauxClient(repondeur_bl)
        modele = ModeleIA(Settings(_env_file=None, llm_enabled=False), REGLAGES, lambda: client)
        with pytest.raises(AssistantIndisponibleError, match="désactivé"):
            ExtracteurDocuments(modele, REGLAGES).lire_bl(pdf_image(1), "bl.pdf")
        assert client.appels == []

    def test_un_fichier_refuse_ne_coute_aucun_appel(self) -> None:
        service, client = extracteur(repondeur_bl)
        with pytest.raises(DocumentIllisibleError):
            service.lire_bl(b"pas un pdf", "x.txt")
        assert client.appels == []
