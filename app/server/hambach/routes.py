"""Routes du module MAF / Hambach — la seule couche du paquet qui connaît HTTP.

Toutes en lecture (``GET``) : le module ne fait que consulter ce que le job a
publié. Les filtres passent par la chaîne de requête, ce qui rend chaque écran
partageable par son adresse et chaque export téléchargeable par un simple lien.
"""

from __future__ import annotations

import urllib.parse
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from app.server.api.deps import SettingsDep
from app.server.core.errors import RequeteInvalideError
from app.server.hambach import export
from app.server.hambach.depot import DepotStock
from app.server.hambach.modele import (
    FiltresStock,
    VueLignes,
    colonnes_articles,
    colonnes_jours,
    colonnes_lignes,
)

routeur = APIRouter(prefix="/api/hambach", tags=["hambach"])

#: Taille de page maximale des deux tables.
TAILLE_PAGE_MAX = 500

Sens = Literal["asc", "desc"]
Format = Literal["xlsx", "csv"]


def get_depot(request: Request) -> DepotStock:
    return request.app.state.hambach


def get_filtres(
    magasin: Annotated[str, Query(min_length=1, max_length=64)],
    debut: Annotated[date | None, Query(description="Premier jour de stock inclus")] = None,
    fin: Annotated[date | None, Query(description="Dernier jour de stock inclus")] = None,
    categories: Annotated[list[str] | None, Query()] = None,
    programmes: Annotated[list[str] | None, Query()] = None,
    recherche: Annotated[str | None, Query(max_length=120)] = None,
) -> FiltresStock:
    if debut and fin and debut > fin:
        raise RequeteInvalideError("La date de début est postérieure à la date de fin.")
    try:
        return FiltresStock(
            magasin=magasin, date_debut=debut, date_fin=fin,
            categories=categories or [], programmes=programmes or [], recherche=recherche,
        )
    except ValidationError as exc:
        raise RequeteInvalideError("Filtres invalides.") from exc


DepotDep = Annotated[DepotStock, Depends(get_depot)]
FiltresDep = Annotated[FiltresStock, Depends(get_filtres)]
PageDep = Annotated[int, Query(ge=1, le=100_000)]
TailleDep = Annotated[int, Query(ge=1, le=TAILLE_PAGE_MAX)]


# ---------------------------------------------------------------------------
# Consultation
# ---------------------------------------------------------------------------
@routeur.get("/perimetre", summary="Magasins, bornes, valeurs de filtre, fraîcheur")
def perimetre(depot: DepotDep) -> dict:
    return depot.perimetre()


@routeur.get("/jours", summary="Synthèse par jour de stock")
def jours(depot: DepotDep, filtres: FiltresDep) -> dict:
    return {"jours": depot.serie_journaliere(filtres)}


@routeur.get("/jours/{jour}/articles", summary="Articles d'un jour de stock")
def articles_du_jour(
    depot: DepotDep,
    filtres: FiltresDep,
    jour: date,
    vue: VueLignes = "ecarts",
    tri: str = "",
    sens: Sens = "desc",
    page: PageDep = 1,
    taille: TailleDep = 100,
) -> dict:
    return depot.lignes_jour(
        filtres, jour, vue=vue, tri=tri, sens=sens, page=page, taille=taille
    )


@routeur.get("/articles", summary="Concordance par article sur la période")
def articles(
    depot: DepotDep,
    filtres: FiltresDep,
    en_ecart: Annotated[
        bool, Query(description="Seulement les articles en écart au dernier jour")
    ] = False,
    tri: str = "",
    sens: Sens = "asc",
    page: PageDep = 1,
    taille: TailleDep = 100,
) -> dict:
    return depot.synthese_articles(
        filtres, en_ecart=en_ecart, tri=tri, sens=sens, page=page, taille=taille
    )


@routeur.get("/article", summary="Historique jour par jour d'un article")
def article(
    depot: DepotDep,
    filtres: FiltresDep,
    item_id: Annotated[str, Query(min_length=1, max_length=120)],
) -> dict:
    # Le code article passe par la chaîne de requête et non par le chemin : une
    # référence peut contenir « / », qu'un segment de chemin ne transporte pas.
    fiche = depot.fiche_article(filtres, item_id)
    if fiche is None:
        raise RequeteInvalideError(
            f"L'article « {item_id} » n'a aucun jour de stock sur cette sélection."
        )
    return fiche


@routeur.get("/qualite", summary="Contrôles, couverture des sources, articles hors référentiel")
def qualite(depot: DepotDep, magasin: Annotated[str, Query(min_length=1, max_length=64)]) -> dict:
    return depot.qualite(magasin)


# ---------------------------------------------------------------------------
# Exports
# ---------------------------------------------------------------------------
def _piece_jointe(nom: str) -> dict[str, str]:
    """En-têtes de téléchargement. RFC 5987 : le nom peut porter des accents."""
    return {
        "Content-Disposition": (
            f"attachment; filename=\"{nom}\"; filename*=UTF-8''{urllib.parse.quote(nom)}"
        ),
        "Cache-Control": "no-store",
    }


def _magasin(depot: DepotStock, code: str) -> dict | None:
    return next((m for m in depot.magasins() if m["magasin"] == code), None)


def _repondre(
    format_: Format, titre: str, colonnes, lignes, *, depot: DepotStock,
    filtres: FiltresStock, nom: str, plafond: int,
) -> StreamingResponse:
    """Sert une table dans le format demandé."""
    if format_ == "csv":
        return StreamingResponse(
            export.flux_csv(colonnes, lignes), media_type=export.TYPE_CSV,
            headers=_piece_jointe(nom),
        )
    classeur = export.construire_classeur(
        [(titre, colonnes, lignes)],
        export.lignes_contexte(filtres, _magasin(depot, filtres.magasin)),
        lignes_max=plafond,
    )
    return StreamingResponse(classeur, media_type=export.TYPE_XLSX, headers=_piece_jointe(nom))


@routeur.get("/export/jour.{format_}", summary="Export des articles d'un jour")
def exporter_jour(
    depot: DepotDep,
    settings: SettingsDep,
    filtres: FiltresDep,
    format_: Format,
    jour: date,
    vue: VueLignes = "ecarts",
    tri: str = "",
    sens: Sens = "desc",
) -> StreamingResponse:
    plafond = settings.export_rows_max
    logisticien = depot.logisticien(filtres.magasin)
    lignes = depot.flux_lignes(filtres, jour=jour, vue=vue, tri=tri, sens=sens, limite=plafond)
    return _repondre(
        format_, f"Articles du {jour:%d-%m-%Y}", colonnes_lignes(logisticien), lignes,
        depot=depot, filtres=filtres, plafond=plafond,
        nom=export.nom_fichier("jour", filtres, format_, jour=jour),
    )


@routeur.get("/export/articles.{format_}", summary="Export de la concordance par article")
def exporter_articles(
    depot: DepotDep,
    settings: SettingsDep,
    filtres: FiltresDep,
    format_: Format,
    en_ecart: bool = False,
    tri: str = "",
    sens: Sens = "asc",
) -> StreamingResponse:
    plafond = settings.export_rows_max
    logisticien = depot.logisticien(filtres.magasin)
    lignes = depot.flux_articles(filtres, en_ecart=en_ecart, tri=tri, sens=sens, limite=plafond)
    return _repondre(
        format_, "Concordance par article", colonnes_articles(logisticien), lignes,
        depot=depot, filtres=filtres, plafond=plafond,
        nom=export.nom_fichier("articles", filtres, format_),
    )


@routeur.get("/export/classeur.xlsx", summary="Classeur complet de la période")
def exporter_classeur(
    depot: DepotDep, settings: SettingsDep, filtres: FiltresDep
) -> StreamingResponse:
    """Trois onglets : synthèse par jour, détail jour × article, concordance par article.

    Le détail est borné par ``export_rows_max`` ; s'il est tronqué, l'onglet
    « Contexte » le dit, et la période est à réduire.
    """
    plafond = settings.export_rows_max
    logisticien = depot.logisticien(filtres.magasin)
    classeur = export.construire_classeur(
        [
            ("Synthèse par jour", colonnes_jours(logisticien), depot.serie_journaliere(filtres)),
            ("Détail jour x article", colonnes_lignes(logisticien),
             depot.flux_lignes(filtres, vue="tous", limite=plafond)),
            ("Concordance par article", colonnes_articles(logisticien),
             depot.flux_articles(filtres, limite=plafond)),
        ],
        export.lignes_contexte(filtres, _magasin(depot, filtres.magasin)),
        lignes_max=plafond,
    )
    return StreamingResponse(
        classeur, media_type=export.TYPE_XLSX,
        headers=_piece_jointe(export.nom_fichier("classeur", filtres, "xlsx")),
    )
