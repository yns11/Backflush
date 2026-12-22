"""Exports du module : classeurs Excel et CSV.

Les classeurs s'appuient sur la brique commune de l'application
(``services.export_excel.ecrire_feuille``) : même en-tête, mêmes formats, même
onglet « Contexte » que les exports du backflush. Un export sans son contexte
— magasin, période, filtres, règle de comparaison — est ininterprétable trois
semaines plus tard.

Le CSV vise Excel en configuration française : séparateur point-virgule,
virgule décimale, marque d'ordre d'octets pour que les accents s'ouvrent
correctement d'un double-clic.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Iterator, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from openpyxl import Workbook

from app.server.domain.dictionary import Colonne
from app.server.hambach.modele import FiltresStock
from app.server.services.export_excel import ecrire_contexte, ecrire_feuille

TYPE_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
TYPE_CSV = "text/csv; charset=utf-8"

#: Une feuille du classeur : (titre de l'onglet, colonnes, lignes).
Feuille = tuple[str, Sequence[Colonne], Iterable[dict[str, Any]]]


def construire_classeur(
    feuilles: Sequence[Feuille],
    contexte: Sequence[tuple[str, Any]],
    *,
    lignes_max: int,
) -> io.BytesIO:
    """Classeur à un ou plusieurs onglets, suivi de son onglet « Contexte »."""
    classeur = Workbook(write_only=True)
    bilan: list[tuple[str, Any]] = []
    definitions: dict[str, str] = {}
    for titre, colonnes, lignes in feuilles:
        nb_lignes, tronque = ecrire_feuille(
            classeur, titre, colonnes, lignes, lignes_max=lignes_max
        )
        bilan.append((
            f"Onglet « {titre} »",
            f"{nb_lignes} ligne(s)" + (" — TRONQUÉ, réduisez la période" if tronque else ""),
        ))
        definitions.update({c.libelle: c.aide for c in colonnes if c.aide})

    ecrire_contexte(classeur, [
        *contexte,
        ("", ""),
        ("CONTENU", ""),
        *bilan,
        ("", ""),
        ("DÉFINITION DES COLONNES", ""),
        *definitions.items(),
    ])
    flux = io.BytesIO()
    classeur.save(flux)
    flux.seek(0)
    return flux


def lignes_contexte(filtres: FiltresStock, magasin: dict[str, Any] | None) -> list[tuple[str, Any]]:
    """En-tête de l'onglet « Contexte » : ce qui a été extrait, et selon quelle règle."""
    magasin = magasin or {}
    logisticien = magasin.get("logisticien") or "logisticien"
    return [
        ("Extraction", "MAF / Hambach — rapprochement du stock ERP et du relevé du logisticien"),
        ("Généré le", datetime.now().replace(microsecond=0)),
        ("", ""),
        ("RÈGLE DE COMPARAISON", ""),
        ("Jour de stock J",
         f"Relevé {logisticien} du jour J comparé à la photo ERP du jour J-1."),
        ("Emplacement ERP", magasin.get("emplacement_erp") or "—"),
        ("Périmètre", "Articles présents dans la base article."),
        ("Écart", f"{logisticien} − ERP ; un article absent d'un côté y compte pour 0."),
        ("", ""),
        ("FILTRES APPLIQUÉS", ""),
        ("Magasin", magasin.get("magasin_libelle") or filtres.magasin),
        ("Du", filtres.date_debut or "début de l'historique"),
        ("Au", filtres.date_fin or "dernier jour disponible"),
        ("Catégories", ", ".join(filtres.categories) or "toutes"),
        ("Programmes", ", ".join(filtres.programmes) or "tous"),
        ("Recherche", filtres.recherche or "—"),
    ]


def nom_fichier(sujet: str, filtres: FiltresStock, extension: str, jour: date | None = None) -> str:
    """Nom autodescriptif : contenu, période ou jour, horodatage."""
    if jour is not None:
        periode = jour.isoformat()
    elif filtres.date_debut and filtres.date_fin:
        periode = f"{filtres.date_debut.isoformat()}_{filtres.date_fin.isoformat()}"
    elif filtres.date_debut:
        periode = f"depuis-{filtres.date_debut.isoformat()}"
    elif filtres.date_fin:
        periode = f"jusqu-au-{filtres.date_fin.isoformat()}"
    else:
        periode = "historique"
    horodatage = datetime.now().strftime("%Y%m%d-%H%M")
    return f"hambach_{sujet}_{periode}_{horodatage}.{extension}"


# --- CSV ----------------------------------------------------------------------
def _valeur_csv(valeur: Any, colonne: Colonne) -> str:
    if valeur is None:
        return ""
    if isinstance(valeur, bool):
        return "Oui" if valeur else "Non"
    if isinstance(valeur, int | float | Decimal):
        if colonne.type == "entier":
            return str(int(valeur))
        decimales = colonne.decimales if colonne.type != "texte" else 6
        return f"{float(valeur):.{decimales}f}".replace(".", ",")
    if isinstance(valeur, datetime | date):
        return valeur.strftime("%d/%m/%Y")
    return str(valeur)


def flux_csv(colonnes: Sequence[Colonne], lignes: Iterable[dict[str, Any]]) -> Iterator[bytes]:
    """CSV produit au fil de l'eau : aucune limite de mémoire côté serveur."""
    tampon = io.StringIO()
    redacteur = csv.writer(tampon, delimiter=";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")

    def vider() -> bytes:
        contenu = tampon.getvalue()
        tampon.seek(0)
        tampon.truncate()
        return contenu.encode("utf-8")

    redacteur.writerow([colonne.libelle for colonne in colonnes])
    yield b"\xef\xbb\xbf" + vider()
    for numero, ligne in enumerate(lignes, start=1):
        redacteur.writerow([_valeur_csv(ligne.get(c.cle), c) for c in colonnes])
        if numero % 500 == 0:
            yield vider()
    reste = vider()
    if reste:
        yield reste
