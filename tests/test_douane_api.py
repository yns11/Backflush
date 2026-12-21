"""Module douane vu de l'extérieur : les routes, et le stockage du paramétrage.

Le modèle est remplacé par un faux client ; tout le reste est l'application
réelle. Les tests d'écriture exigent un Postgres (``LAKEBASE_PG_URL``) et sont
marqués comme tels ; les autres doivent passer sans base — c'est une promesse
du module, pas une commodité de test.
"""

from __future__ import annotations

import email
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime
from email import policy

import pypdfium2 as pdfium
import pytest
from fastapi.testclient import TestClient

from app.server.core.config import Settings
from app.server.core.errors import ConfigurationError, DonneesIndisponiblesError
from app.server.douane import depot as module_depot
from app.server.douane.depot import DepotParametresDouane
from app.server.douane.erreurs import PersistanceIndisponibleError
from app.server.douane.modele_ia import ModeleIA
from app.server.douane.parametres import parametres_par_defaut
from app.server.douane.reglages import ReglagesDouane
from app.server.douane.service import ServiceDouane
from app.server.main import app
from tests.douane_jeu import (
    TRANSPORT_REFERENCE,
    FauxClient,
    brut_facture_1,
    brut_facture_2,
    pdf_image,
    pdf_texte,
    repondeur_bl,
)

BASE_DISPONIBLE = bool(os.getenv("LAKEBASE_PG_URL"))
besoin_base = pytest.mark.skipif(
    not BASE_DISPONIBLE, reason="LAKEBASE_PG_URL non défini : test d'intégration ignoré."
)
PDF = "application/pdf"


def repondre(messages) -> str:
    """Faux modèle : reconnaît le document demandé à la consigne et au texte fourni."""
    if "BORDEREAU DE LIVRAISON" in messages[0]["content"]:
        return repondeur_bl(messages)
    texte = " ".join(p.get("text", "") for p in messages[1]["content"])
    return json.dumps(brut_facture_2() if "I000009131" in texte else brut_facture_1())


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as instance:
        reel = app.state.douane
        reglages = ReglagesDouane(_env_file=None, taille_max_fichier_mo=1)
        faux = FauxClient(repondre)
        app.state.douane = ServiceDouane(
            DepotParametresDouane(app.state.pool),
            ModeleIA(Settings(_env_file=None), reglages, fabrique_client=lambda: faux),
            reglages,
            # 23 h 30 UTC le 20 décembre : à Paris, on est déjà le 21, et c'est
            # la date de Paris que les documents doivent porter.
            horloge=lambda: datetime(2026, 12, 20, 23, 30, tzinfo=UTC),
        )
        try:
            yield instance
        finally:
            app.state.douane = reel


@pytest.fixture
def table_vide():
    """Vide la table de paramétrage avant et après le test."""
    def raz() -> None:
        with app.state.pool.connexion_ecriture() as conn:
            conn.execute("DELETE FROM param_douane")

    raz()
    yield
    raz()


def analyser(client: TestClient) -> dict:
    """Parcours complet d'analyse : un bordereau, deux factures, un rapprochement."""
    bl = client.post("/api/douane/extraction/bl", files={"fichier": ("BL_1152.pdf", pdf_image(6), PDF)})
    assert bl.status_code == 200, bl.text
    factures = []
    for numero in ("I000009130", "I000009131"):
        reponse = client.post(
            "/api/douane/extraction/facture",
            files={"fichier": (f"Facture_{numero}.pdf", pdf_texte([f"FACTURE {numero} " * 5]), PDF)},
        )
        assert reponse.status_code == 200, reponse.text
        factures.append(reponse.json())
    reponse = client.post("/api/douane/rapprochement", json={"bl": bl.json(), "factures": factures})
    assert reponse.status_code == 200, reponse.text
    return reponse.json()


class TestParcours:
    def test_l_etat_annonce_le_modele_les_limites_et_la_date(self, client: TestClient) -> None:
        etat = client.get("/api/douane/etat").json()
        assert etat["ia"] == {"active": True, "endpoint": "databricks-claude-opus-4-8"}
        assert etat["limites"]["factures_max"] == 20
        assert etat["date_du_jour"] == "2026-12-21"

    def test_de_l_analyse_aux_documents(self, client: TestClient) -> None:
        rapprochement = analyser(client)
        assert [c["niveau"] for c in rapprochement["controles"]] == ["information", "information"]
        proposition = rapprochement["proposition"]
        assert proposition["poids_brut_marchandise_kg"] == pytest.approx(15657.6)
        assert proposition["valeur_douane_emballages"] == 27720

        # La proposition repart telle quelle : c'est ce que fait l'écran de confirmation.
        packing = client.post("/api/douane/documents/packing-list.pdf", json=proposition)
        assert packing.status_code == 200, packing.text
        assert packing.headers["content-type"] == PDF
        assert 'filename="Packing_List_0000001152.pdf"' in packing.headers["content-disposition"]
        assert packing.headers["cache-control"] == "no-store"
        document = pdfium.PdfDocument(packing.content)
        assert len(document) == 2
        assert "21/12/2026" in document[0].get_textpage().get_text_bounded()

        proforma = client.post("/api/douane/documents/proforma.pdf", json=proposition)
        assert proforma.status_code == 200
        assert "27,720" in pdfium.PdfDocument(proforma.content)[0].get_textpage().get_text_bounded()

    def test_le_courriel_reprend_les_originaux_et_les_documents_edites(
        self, client: TestClient
    ) -> None:
        reponse = client.post(
            "/api/douane/courriel",
            data={"transport": json.dumps(TRANSPORT_REFERENCE)},
            files=[
                ("bordereau", ("BL_1152.pdf", pdf_image(1), PDF)),
                ("factures", ("Facture_I000009130.pdf", pdf_texte(["a"]), PDF)),
                ("factures", ("Facture_I000009131.pdf", pdf_texte(["b"]), PDF)),
            ],
        )
        assert reponse.status_code == 200, reponse.text
        assert reponse.headers["content-type"] == "message/rfc822"
        assert 'attachment; filename="Transport_0000001152.eml"' in reponse.headers["content-disposition"]
        message = email.message_from_bytes(reponse.content, policy=policy.default)
        assert message["X-Unsent"] == "1"
        jointes = list(message.iter_attachments())
        assert [piece.get_filename() for piece in jointes] == [
            "BL_1152.pdf", "Facture_I000009130.pdf", "Facture_I000009131.pdf",
            "Packing_List_0000001152.pdf", "Proforma_Invoice_0000001152.pdf",
        ]
        assert jointes[3].get_content().startswith(b"%PDF")

    def test_le_courriel_se_prepare_aussi_sans_les_originaux(self, client: TestClient) -> None:
        # Saisie manuelle : aucun fichier n'a été chargé.
        reponse = client.post("/api/douane/courriel", data={"transport": json.dumps(TRANSPORT_REFERENCE)})
        assert reponse.status_code == 200, reponse.text
        message = email.message_from_bytes(reponse.content, policy=policy.default)
        assert len(list(message.iter_attachments())) == 2


class TestRefus:
    def test_un_fichier_qui_n_est_pas_un_pdf(self, client: TestClient) -> None:
        reponse = client.post(
            "/api/douane/extraction/bl", files={"fichier": ("notes.txt", b"bonjour", "text/plain")}
        )
        assert reponse.status_code == 422
        assert reponse.json()["erreur"] == "« notes.txt » n'est pas un fichier PDF."

    def test_un_fichier_trop_gros_est_refuse_avant_d_etre_lu(self, client: TestClient) -> None:
        reponse = client.post(
            "/api/douane/extraction/facture",
            files={"fichier": ("gros.pdf", b"%PDF-" + b"0" * (1024 * 1024 + 10), PDF)},
        )
        assert reponse.status_code == 422
        assert "dépasse 1 Mo" in reponse.json()["erreur"]

    def test_un_transport_incomplet_n_est_pas_edite(self, client: TestClient) -> None:
        incomplet = {**TRANSPORT_REFERENCE, "numero_bl": " ", "lignes": []}
        assert client.post("/api/douane/documents/packing-list.pdf", json=incomplet).status_code == 422
        reponse = client.post("/api/douane/courriel", data={"transport": json.dumps(incomplet)})
        assert reponse.status_code == 422
        assert reponse.json()["erreur"] == "Le transport transmis est incomplet."

    def test_une_quantite_nulle_est_refusee(self, client: TestClient) -> None:
        transport = json.loads(json.dumps(TRANSPORT_REFERENCE))
        transport["lignes"][0]["quantite"] = 0
        assert client.post("/api/douane/documents/packing-list.pdf", json=transport).status_code == 422

    def test_pas_de_proforma_sans_emballage(self, client: TestClient) -> None:
        reponse = client.post(
            "/api/douane/documents/proforma.pdf", json={**TRANSPORT_REFERENCE, "emballages": []}
        )
        assert reponse.status_code == 422
        assert "aucun" in reponse.json()["erreur"]

    def test_un_parametrage_invalide_n_est_pas_enregistre(self, client: TestClient) -> None:
        parametres = parametres_par_defaut().model_dump(mode="json")
        parametres["courriel"]["destinataires"] = ["pas-une-adresse"]
        assert client.put("/api/douane/parametres", json=parametres).status_code == 422

    def test_une_route_inconnue_du_module_n_est_pas_servie_par_l_interface(
        self, client: TestClient
    ) -> None:
        reponse = client.get("/api/douane/inexistante")
        assert reponse.status_code == 404
        assert "text/html" not in reponse.headers.get("content-type", "")

    @pytest.mark.parametrize(
        "chemin",
        ["/..%2f..%2frequirements.txt", "/%2e%2e/%2e%2e/requirements.txt", "/..%2fmain.py"],
    )
    def test_l_interface_ne_sert_aucun_fichier_hors_de_son_dossier(
        self, client: TestClient, chemin: str
    ) -> None:
        """Le chemin décodé contient « ../ » : il ne doit jamais sortir du bundle.

        Sans bundle compilé, la route n'existe pas et la réponse est un 404 ;
        avec, c'est la page de l'application. Dans les deux cas, pas le fichier.
        """
        reponse = client.get(chemin)
        assert "Dépendances" not in reponse.text
        assert "FastAPI(" not in reponse.text
        if reponse.status_code == 200:
            assert "text/html" in reponse.headers["content-type"]


class TestParametrageSansBase:
    """Le dépôt, face à une base absente ou en panne."""

    class _Pool:
        def __init__(self, erreur: Exception) -> None:
            self._erreur = erreur

        @contextmanager
        def connection(self):
            raise self._erreur
            yield

        connexion_ecriture = connection

    def test_sans_configuration_la_lecture_rend_les_valeurs_d_origine(self) -> None:
        etat = DepotParametresDouane(self._Pool(ConfigurationError())).lire()
        assert (etat.source, etat.persistance) == ("defaut", False)
        assert etat.parametres == parametres_par_defaut()
        assert "n'est pas configuré" in etat.message

    def test_base_injoignable_la_lecture_tient_et_l_ecriture_le_dit(self) -> None:
        depot = DepotParametresDouane(self._Pool(DonneesIndisponiblesError()))
        assert depot.lire().source == "defaut"
        with pytest.raises(PersistanceIndisponibleError):
            depot.enregistrer(parametres_par_defaut(), utilisateur="x")

    def test_les_valeurs_d_origine_sont_servies_sans_base(self, client: TestClient) -> None:
        defauts = client.get("/api/douane/parametres/defauts").json()
        assert defauts["expedition"]["incoterm"] == "FCA TREMERY/FRANCE"
        corps = client.get("/api/douane/parametres").json()
        assert set(corps["variables_courriel"]) >= {"numero_bl", "pieces_jointes"}


@besoin_base
class TestParametrageEnBase:
    def test_une_table_jamais_renseignee_rend_les_valeurs_d_origine(
        self, client: TestClient, table_vide
    ) -> None:
        corps = client.get("/api/douane/parametres").json()
        assert (corps["source"], corps["persistance"], corps["message"]) == ("defaut", True, None)

    def test_un_enregistrement_est_relu_trace_et_applique_aux_documents(
        self, client: TestClient, table_vide
    ) -> None:
        parametres = parametres_par_defaut().model_dump(mode="json")
        parametres["expedition"]["incoterm"] = "DAP KRAGUJEVAC"
        parametres["articles"][0]["poids_brut_unitaire_kg"] = 50
        reponse = client.put(
            "/api/douane/parametres", json=parametres,
            headers={"x-forwarded-email": "key.user@exemple.fr"},
        )
        assert reponse.status_code == 200, reponse.text

        relu = client.get("/api/douane/parametres").json()
        assert relu["source"] == "base"
        assert relu["modifie_par"] == "key.user@exemple.fr"
        assert datetime.fromisoformat(relu["modifie_le"]).tzinfo is not None
        assert relu["parametres"]["expedition"]["incoterm"] == "DAP KRAGUJEVAC"

        # Le rapprochement et les documents suivent le paramétrage en vigueur.
        assert analyser(client)["proposition"]["lignes"][0]["poids_brut_unitaire_kg"] == 50
        packing = client.post("/api/douane/documents/packing-list.pdf", json=TRANSPORT_REFERENCE)
        assert "DAP KRAGUJEVAC" in pdfium.PdfDocument(packing.content)[0].get_textpage().get_text_bounded()

    def test_un_second_enregistrement_remplace_le_premier(self, client: TestClient, table_vide) -> None:
        parametres = parametres_par_defaut().model_dump(mode="json")
        for incoterm in ("DAP", "EXW"):
            parametres["expedition"]["incoterm"] = incoterm
            assert client.put("/api/douane/parametres", json=parametres).status_code == 200
        with app.state.pool.connection() as conn:
            lignes = conn.execute(
                "SELECT valeur->'expedition'->>'incoterm' AS incoterm FROM param_douane"
            ).fetchall()
        assert [ligne["incoterm"] for ligne in lignes] == ["EXW"]

    def test_table_absente_la_lecture_tient_et_l_ecriture_dit_quoi_faire(
        self, client: TestClient, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(module_depot, "TABLE_PARAM_DOUANE", "param_douane_absente")
        depot = DepotParametresDouane(app.state.pool)
        etat = depot.lire()
        assert (etat.source, etat.persistance) == ("defaut", False)
        assert "job d'ingestion" in etat.message
        with pytest.raises(PersistanceIndisponibleError, match="job d'ingestion"):
            depot.enregistrer(parametres_par_defaut(), utilisateur=None)
        # La connexion rendue au pool n'est pas restée dans une transaction en échec.
        assert client.get("/api/health").status_code == 200
        with app.state.pool.connection() as conn:
            assert conn.execute("SELECT 1").fetchone() is not None

    def test_la_date_d_enregistrement_est_en_temps_universel(
        self, client: TestClient, table_vide
    ) -> None:
        etat = DepotParametresDouane(app.state.pool).enregistrer(
            parametres_par_defaut(), utilisateur=None
        )
        assert etat.modifie_le.tzinfo == UTC
