"""Ouverture d'un PDF : la couche texte et une image par page.

Les deux, parce que les documents de l'ERP n'arrivent pas tous dans le même
état. Une facture exportée porte une couche texte exacte ; un bordereau
imprimé puis numérisé n'est qu'une image. Le modèle reçoit donc toujours
l'image de la page — elle seule montre la mise en colonnes — et, quand elle
existe, la couche texte, qui lui épargne de déchiffrer des chiffres qu'on
possède déjà au caractère près.

PDFium n'est pas ré-entrant : deux rendus simultanés dans le même processus
peuvent corrompre la mémoire. Les routes de l'application s'exécutant dans un
pool de fils, tout accès à la bibliothèque passe par un verrou de module.
"""

from __future__ import annotations

import io
import threading
from dataclasses import dataclass

from app.server.douane.erreurs import DocumentIllisibleError
from app.server.douane.reglages import ReglagesDouane

_VERROU_PDFIUM = threading.Lock()

#: En deçà, une page est tenue pour une image : quelques caractères isolés
#: (un numéro de page incrusté par un scanner) ne font pas une couche texte.
_SEUIL_TEXTE = 40


@dataclass(frozen=True, slots=True)
class PagePDF:
    numero: int
    """Numéro de page, à partir de 1 — celui que l'utilisateur lit."""
    texte: str
    image_png: bytes

    @property
    def a_du_texte(self) -> bool:
        return len(self.texte.strip()) >= _SEUIL_TEXTE


@dataclass(frozen=True, slots=True)
class DocumentPDF:
    nom_fichier: str
    pages: tuple[PagePDF, ...]

    @property
    def couche_texte(self) -> bool:
        """Vrai si chaque page porte du texte extractible."""
        return bool(self.pages) and all(page.a_du_texte for page in self.pages)


def lire_pdf(contenu: bytes, nom_fichier: str, reglages: ReglagesDouane) -> DocumentPDF:
    """Ouvre un PDF chargé par l'utilisateur et en prépare la lecture.

    Lève :class:`DocumentIllisibleError` — avec un message qui dit quoi faire —
    si le fichier est vide, trop gros, protégé, trop long ou n'est pas un PDF.
    """
    if not contenu:
        raise DocumentIllisibleError(f"« {nom_fichier} » est vide.")
    if len(contenu) > reglages.taille_max_octets:
        raise DocumentIllisibleError(
            f"« {nom_fichier} » dépasse {reglages.taille_max_fichier_mo:g} Mo.",
            detail="Réexportez le document depuis l'ERP plutôt que de le numériser.",
        )
    # La signature peut être précédée de quelques octets (BOM, en-tête de
    # messagerie) : la norme la tolère dans les 1024 premiers.
    if b"%PDF-" not in contenu[:1024]:
        raise DocumentIllisibleError(
            f"« {nom_fichier} » n'est pas un fichier PDF.",
            detail="Seuls les PDF édités par l'ERP sont acceptés.",
        )

    # Import différé : pypdfium2 charge une bibliothèque native de plusieurs
    # mégaoctets, inutile aux workers qui ne servent que l'analytique.
    import pypdfium2 as pdfium

    with _VERROU_PDFIUM:
        try:
            document = pdfium.PdfDocument(contenu)
        except pdfium.PdfiumError as exc:
            protege = "password" in str(exc).lower()
            raise DocumentIllisibleError(
                f"« {nom_fichier} » est protégé par un mot de passe."
                if protege
                else f"« {nom_fichier} » est endommagé ou n'est pas un PDF valide.",
                detail=str(exc),
            ) from exc
        try:
            nombre = len(document)
            if nombre == 0:
                raise DocumentIllisibleError(f"« {nom_fichier} » ne contient aucune page.")
            if nombre > reglages.pages_max:
                raise DocumentIllisibleError(
                    f"« {nom_fichier} » compte {nombre} pages ; la limite est de "
                    f"{reglages.pages_max}.",
                    detail="Vérifiez qu'il s'agit bien d'un seul bordereau ou d'une seule facture.",
                )
            pages = tuple(
                _lire_page(document, indice, reglages.long_cote_px) for indice in range(nombre)
            )
        except pdfium.PdfiumError as exc:
            raise DocumentIllisibleError(
                f"« {nom_fichier} » n'a pas pu être lu jusqu'au bout.", detail=str(exc)
            ) from exc
        finally:
            document.close()
    return DocumentPDF(nom_fichier=nom_fichier, pages=pages)


def _lire_page(document, indice: int, long_cote_px: int) -> PagePDF:
    page = document[indice]
    try:
        page_texte = page.get_textpage()
        try:
            texte = page_texte.get_text_bounded()
        finally:
            page_texte.close()

        largeur, hauteur = page.get_size()
        # L'échelle vise le grand côté demandé, sans jamais dépasser 300 ppp :
        # une étiquette de dix centimètres n'a pas à devenir une image de
        # 1568 pixels, floue et lourde.
        echelle = min(long_cote_px / max(largeur, hauteur, 1.0), 300 / 72)
        image = page.render(scale=echelle, grayscale=True).to_pil()
        tampon = io.BytesIO()
        image.save(tampon, format="PNG", optimize=True)
        return PagePDF(numero=indice + 1, texte=texte or "", image_png=tampon.getvalue())
    finally:
        page.close()
