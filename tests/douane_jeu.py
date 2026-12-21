"""Jeu de données du module douane, partagé entre ses tests.

Il reproduit la **structure** du transport qui a servi de modèle — celui du
classeur « FCA SERBIE » — sans en reprendre les documents : mêmes articles,
mêmes quantités, même piège de mise en page, mais des numéros d'unités
fabriqués. Les valeurs attendues sont celles du classeur rempli à la main :

* factures I000009130 et I000009131, commandes 98519409 et 98519410 ;
* 112 et 224 pièces, soit 15 657,6 kg à 46,6 kg l'unité ;
* 42 palettes X6115, soit 5 544 kg et 27 720 € de valeur en douane.

Le piège : l'article 1 tient sur deux pages et l'article 2 sur trois. L'ERP
réimprime l'en-tête de l'article — quantité « Expédié » comprise — en haut des
pages 2 et 4, et pas en haut de la page 5. Sommer « Expédié » donnerait
112 × 2 + 224 × 2 = 672 pièces au lieu de 336.
"""

from __future__ import annotations

import io
import json
from types import SimpleNamespace
from typing import Any

from app.server.douane.modeles import ExtractionBL, ExtractionFacture, InfosLecture

NUMERO_BL = "0000001152"
ARTICLE_1 = {"numero_article": "mass-00050668", "reference_client": "9880636980",
             "commande": "98519409", "designation": "MACHINE ELECTRIB"}
ARTICLE_2 = {"numero_article": "mass-00050703", "reference_client": "9880637080",
             "commande": "98519410", "designation": "MACHINE ELECTRIQ"}


def unites(prefixe: str, debut: int, nombre: int, quantite: float = 8) -> list[list[Any]]:
    """Lignes d'UC au format compact : ``[n° UC, quantité, n° ordre, n° UM]``."""
    return [
        [f"{prefixe}{rang:06d}", quantite, f"OF-{prefixe}-{rang % 12:02d}", f"{prefixe}{rang:06d}"]
        for rang in range(debut, debut + nombre)
    ]


def _bloc(article: dict[str, str] | None, page: int, lignes: list, **entete: Any) -> dict[str, Any]:
    if article is None:
        return {"page": page, "unites": lignes}
    return {"page": page, **article, "unite": "PCE", "type_uc": "X6115", **entete, "unites": lignes}


def blocs_bl() -> list[dict[str, Any]]:
    return [
        _bloc(ARTICLE_1, 1, unites("A", 1, 9), expedie=112, nombre_uc=14),
        _bloc(ARTICLE_1, 2, unites("A", 10, 5), expedie=112, nombre_uc=14),   # en-tête répété
        _bloc(ARTICLE_2, 3, unites("B", 1, 9), expedie=224, nombre_uc=28),
        _bloc(ARTICLE_2, 4, unites("B", 10, 9), expedie=224, nombre_uc=28),   # en-tête répété
        _bloc(None, 5, unites("B", 19, 10)),                                    # suite sans en-tête
    ]


def brut_bl(**remplacements: Any) -> dict[str, Any]:
    """Transcription du bordereau, telle que le modèle la rendrait."""
    return {
        "type_document": "bordereau_de_livraison",
        "numero_bl": NUMERO_BL,
        "date_bl": "14/12/2026",
        "client_livre": "C-000043",
        "destinataire": "FCA SRBIJA D.O.O. KRAGUJEVAC, KOSOVSKA 4, KRAGUJEVAC 34000, SRB",
        "incoterm": "FCA HAGONDANGE",
        "poids_brut_total_kg": 21245,
        "poids_net_total_kg": 15658,
        "nombre_total_um": 42,
        "blocs": blocs_bl(),
        **remplacements,
    }


def lecture(nom: str, pages: int, *, couche_texte: bool = True, alertes=()) -> InfosLecture:
    return InfosLecture(nom_fichier=nom, pages=pages, couche_texte=couche_texte, appels=1,
                        duree_s=0.1, alertes=list(alertes))


def bl_reference(**remplacements: Any) -> ExtractionBL:
    bl = ExtractionBL.model_validate(brut_bl(**remplacements))
    return bl.model_copy(update={"lecture": lecture("BL_1152.pdf", 6, couche_texte=False)})


def _ligne(numero: int, article: dict[str, str], quantite: float, prix: float, ordres: list[str],
           page: int = 1) -> dict[str, Any]:
    return {
        "page": page, "numero_ligne": numero, "numero_article": article["numero_article"],
        "description": article["designation"], "nomenclature_douaniere": "8501523090",
        "quantite": quantite, "unite": "PCE", "prix_unitaire": prix,
        "montant": round(quantite * prix, 2), "reference_client": article["reference_client"],
        "bon_de_livraison": NUMERO_BL, "numeros_ordre": ordres,
    }


def _ordres(prefixe: str) -> list[str]:
    return [f"OF-{prefixe}-{rang:02d}" for rang in range(12)]


def brut_facture_1(**remplacements: Any) -> dict[str, Any]:
    return {
        "type_document": "facture", "numero_facture": "I000009130", "date_facture": "14/12/2026",
        "commande_vente": "98519409", "devise": "EUR", "total_ht": 117699.68,
        "lignes": [_ligne(1, ARTICLE_1, 112, 1050.89, _ordres("A"))],
        **remplacements,
    }


def brut_facture_2(**remplacements: Any) -> dict[str, Any]:
    ordres = _ordres("B")
    return {
        "type_document": "facture", "numero_facture": "I000009131", "date_facture": "14/12/2026",
        "commande_vente": "98519410", "devise": "EUR", "total_ht": 236156.48,
        "lignes": [
            _ligne(1, ARTICLE_2, 8, 1054.27, ordres[:1]),
            _ligne(2, ARTICLE_2, 56, 1054.27, ordres[1:4]),
            # La liste des numéros d'ordre de la ligne 3 déborde sur la page 2.
            _ligne(3, ARTICLE_2, 136, 1054.27, ordres[4:7]),
            {"page": 2, "numero_ligne": None, "numeros_ordre": ordres[7:10]},
            _ligne(4, ARTICLE_2, 24, 1054.27, ordres[10:], page=2),
        ],
        **remplacements,
    }


def facture(brut: dict[str, Any], nom: str | None = None) -> ExtractionFacture:
    lue = ExtractionFacture.model_validate(brut)
    nom = nom or f"Facture_{lue.numero_facture or 'inconnue'}.pdf"
    return lue.model_copy(update={"lecture": lecture(nom, 2)})


def factures_reference() -> list[ExtractionFacture]:
    return [facture(brut_facture_1()), facture(brut_facture_2())]


TRANSPORT_REFERENCE: dict[str, Any] = {
    "numero_bl": NUMERO_BL,
    "factures": ["I000009130", "I000009131"],
    "commandes": ["98519409", "98519410"],
    "lignes": [
        {"reference_client": "9880636980", "designation": "SMART CAR 70 kw GUIDE ELECTR",
         "quantite": 112, "poids_brut_unitaire_kg": 46.6},
        {"reference_client": "9880637080", "designation": "SMART CAR 70 kw GUIDE ELECTR",
         "quantite": 224, "poids_brut_unitaire_kg": 46.6},
    ],
    "emballages": [
        {"type_uc": "X6115", "designation_packing": "PALLET RETURNABLE METAL PACKAGING X6115",
         "designation_proforma": "1 PALLET RETURNABLE METAL PACKAGING X6115",
         "quantite": 42, "poids_unitaire_kg": 132, "prix_unitaire": 660},
    ],
}


# ---------------------------------------------------------------------------
# PDF et modèle factices
# ---------------------------------------------------------------------------
def pdf_texte(pages: list[str]) -> bytes:
    """Un PDF avec couche texte : une chaîne par page."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas

    tampon = io.BytesIO()
    canevas = Canvas(tampon, pagesize=A4)
    for texte in pages:
        y = 800
        for ligne in texte.split("\n"):
            canevas.drawString(40, y, ligne)
            y -= 14
        canevas.showPage()
    canevas.save()
    return tampon.getvalue()


def pdf_image(pages: int) -> bytes:
    """Un PDF sans couche texte : chaque page n'est qu'une image, comme un document numérisé."""
    from PIL import Image, ImageDraw
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    tampon = io.BytesIO()
    canevas = Canvas(tampon, pagesize=A4)
    for numero in range(1, pages + 1):
        image = Image.new("L", (600, 850), 255)
        ImageDraw.Draw(image).text((40, 40), f"BORDEREAU page {numero}", fill=0)
        canevas.drawImage(ImageReader(image), 0, 0, width=A4[0], height=A4[1])
        canevas.showPage()
    canevas.save()
    return tampon.getvalue()


def pages_demandees(messages: list[dict[str, Any]]) -> list[int]:
    """Numéros des pages qu'un appel au modèle contient."""
    numeros = []
    for partie in messages[1]["content"]:
        if partie["type"] == "text" and partie["text"].startswith("=== PAGE "):
            numeros.append(int(partie["text"].split()[2]))
    return numeros


class FauxClient:
    """Client compatible OpenAI, dont les réponses sont fournies par une fonction.

    ``repondre(messages)`` rend le texte de la réponse, un couple
    ``(texte, finish_reason)``, ou lève une exception.
    """

    def __init__(self, repondre) -> None:
        self._repondre = repondre
        self.appels: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._creer))

    def _creer(self, **charge: Any) -> Any:
        self.appels.append(charge)
        reponse = self._repondre(charge["messages"])
        texte, fin = reponse if isinstance(reponse, tuple) else (reponse, "stop")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=texte), finish_reason=fin)]
        )


def repondeur_bl(messages: list[dict[str, Any]]) -> str:
    """Rend, pour les pages demandées, la part correspondante du bordereau de référence."""
    pages = pages_demandees(messages)
    brut = brut_bl()
    brut["blocs"] = [bloc for bloc in brut["blocs"] if bloc["page"] in pages]
    if 1 not in pages:
        for champ in ("numero_bl", "date_bl", "client_livre", "destinataire", "incoterm"):
            brut[champ] = None
    if 6 not in pages:
        for champ in ("poids_brut_total_kg", "poids_net_total_kg", "nombre_total_um"):
            brut[champ] = None
    return json.dumps(brut, ensure_ascii=False)
