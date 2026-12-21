"""Routes du module douane — la seule couche du paquet qui connaît HTTP.

Le parcours est découpé en appels courts, que le navigateur enchaîne :

1. ``POST /extraction/bl`` et ``POST /extraction/facture`` — un document par
   appel. Une lecture dure de quelques secondes à une minute : un appel unique
   pour tout le transport dépasserait le délai du proxy, et l'échec d'une
   facture ferait relire les autres ;
2. ``POST /rapprochement`` — instantané, rejouable après chaque retrait ou
   ajout de document ;
3. ``POST /documents/…`` et ``POST /courriel`` — à partir du transport validé.

Le serveur ne garde **rien** d'un appel à l'autre : ni fichier, ni transport.
Les originaux sont renvoyés par le navigateur au moment de composer le
courriel. Rien à purger, rien qui fuie d'un utilisateur à l'autre, et les deux
workers de l'application n'ont pas d'état à partager.
"""

from __future__ import annotations

from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, ValidationError

from app.server.api.deps import UtilisateurDep
from app.server.core.errors import RequeteInvalideError
from app.server.douane.courriel import PieceJointe, nom_packing_list, nom_proforma
from app.server.douane.depot import EtatParametres
from app.server.douane.erreurs import DocumentIllisibleError
from app.server.douane.modeles import ExtractionBL, ExtractionFacture, Rapprochement, Transport
from app.server.douane.parametres import (
    VARIABLES_COURRIEL,
    ParametresDouane,
    parametres_par_defaut,
)
from app.server.douane.service import ServiceDouane

routeur = APIRouter(prefix="/api/douane", tags=["douane"])


def get_service(request: Request) -> ServiceDouane:
    return request.app.state.douane


ServiceDep = Annotated[ServiceDouane, Depends(get_service)]


# ---------------------------------------------------------------------------
# État et paramétrage
# ---------------------------------------------------------------------------
@routeur.get("/etat", summary="Disponibilité du modèle, limites, date du jour")
def etat(service: ServiceDep) -> dict:
    return service.etat()


def _etat_parametres(etat_parametres: EtatParametres) -> dict:
    return {
        "parametres": etat_parametres.parametres.model_dump(mode="json"),
        "source": etat_parametres.source,
        "persistance": etat_parametres.persistance,
        "message": etat_parametres.message,
        "modifie_par": etat_parametres.modifie_par,
        "modifie_le": (
            etat_parametres.modifie_le.isoformat() if etat_parametres.modifie_le else None
        ),
        "variables_courriel": VARIABLES_COURRIEL,
    }


@routeur.get("/parametres", summary="Paramétrage en vigueur")
def lire_parametres(service: ServiceDep) -> dict:
    return _etat_parametres(service.parametres())


@routeur.get("/parametres/defauts", summary="Paramétrage d'origine")
def parametres_defauts() -> ParametresDouane:
    return parametres_par_defaut()


@routeur.put("/parametres", summary="Enregistre le paramétrage")
def enregistrer_parametres(
    parametres: ParametresDouane, service: ServiceDep, utilisateur: UtilisateurDep
) -> dict:
    # L'auteur vient du proxy, jamais du corps de la requête.
    auteur = utilisateur.get("email") or utilisateur.get("utilisateur")
    return _etat_parametres(service.enregistrer_parametres(parametres, utilisateur=auteur))


# ---------------------------------------------------------------------------
# Analyse
# ---------------------------------------------------------------------------
def _lire_fichier(fichier: UploadFile, service: ServiceDouane) -> tuple[bytes, str]:
    """Contenu et nom d'un fichier chargé, borné en taille.

    La lecture s'arrête un octet après la limite : un fichier de 2 Go n'est
    jamais monté en mémoire pour apprendre qu'il est trop gros.
    """
    nom = (fichier.filename or "document.pdf").replace("\\", "/").rsplit("/", 1)[-1][:150]
    limite = service.reglages.taille_max_octets
    contenu = fichier.file.read(limite + 1)
    if len(contenu) > limite:
        raise DocumentIllisibleError(
            f"« {nom} » dépasse {service.reglages.taille_max_fichier_mo:g} Mo.",
            detail="Réexportez le document depuis l'ERP plutôt que de le numériser.",
        )
    return contenu, nom


@routeur.post("/extraction/bl", summary="Lit un bordereau de livraison")
def extraire_bl(service: ServiceDep, fichier: Annotated[UploadFile, File()]) -> ExtractionBL:
    contenu, nom = _lire_fichier(fichier, service)
    return service.lire_bl(contenu, nom)


@routeur.post("/extraction/facture", summary="Lit une facture")
def extraire_facture(
    service: ServiceDep, fichier: Annotated[UploadFile, File()]
) -> ExtractionFacture:
    contenu, nom = _lire_fichier(fichier, service)
    return service.lire_facture(contenu, nom)


class RequeteRapprochement(BaseModel):
    bl: ExtractionBL
    factures: list[ExtractionFacture] = Field(default_factory=list, max_length=100)


@routeur.post("/rapprochement", summary="Propose le transport et relève les incohérences")
def rapprocher(requete: RequeteRapprochement, service: ServiceDep) -> Rapprochement:
    return service.rapprocher(requete.bl, requete.factures)


# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
def _piece(contenu: bytes, nom: str, type_mime: str, *, en_ligne: bool) -> Response:
    """Réponse binaire, au nom de fichier lisible même s'il porte des accents."""
    disposition = "inline" if en_ligne else "attachment"
    ascii_seul = nom.encode("ascii", "replace").decode("ascii").replace('"', "_")
    return Response(
        content=contenu,
        media_type=type_mime,
        headers={
            "Content-Disposition": (
                f"{disposition}; filename=\"{ascii_seul}\"; filename*=UTF-8''{quote(nom)}"
            ),
            # Un document douanier ne se met pas en cache : c'est la date du
            # jour qu'il porte, et le transport peut être corrigé entre deux éditions.
            "Cache-Control": "no-store",
        },
    )


@routeur.post("/documents/packing-list.pdf", summary="Édite la Packing List")
def packing_list(transport: Transport, service: ServiceDep) -> Response:
    return _piece(
        service.packing_list(transport), nom_packing_list(transport), "application/pdf",
        en_ligne=True,
    )


@routeur.post("/documents/proforma.pdf", summary="Édite la Proforma Invoice")
def proforma(transport: Transport, service: ServiceDep) -> Response:
    if not transport.emballages:
        raise RequeteInvalideError(
            "La Proforma Invoice porte sur les emballages : ce transport n'en déclare aucun."
        )
    return _piece(
        service.proforma(transport), nom_proforma(transport), "application/pdf", en_ligne=True
    )


@routeur.post("/courriel", summary="Prépare le brouillon de courriel (.eml)")
def courriel(
    service: ServiceDep,
    transport: Annotated[str, Form(description="Transport validé, en JSON.")],
    bordereau: Annotated[UploadFile | None, File()] = None,
    factures: Annotated[list[UploadFile] | None, File()] = None,
) -> Response:
    try:
        valide = Transport.model_validate_json(transport)
    except ValidationError as exc:
        erreur = exc.errors()[0]
        raise RequeteInvalideError(
            "Le transport transmis est incomplet.",
            detail=f"{'.'.join(str(e) for e in erreur['loc'])} : {erreur['msg']}",
        ) from exc

    fichiers = factures or []
    if len(fichiers) > service.reglages.factures_max:
        raise RequeteInvalideError(
            f"Un transport porte au plus {service.reglages.factures_max} factures."
        )

    def piece(fichier: UploadFile) -> PieceJointe:
        contenu, nom = _lire_fichier(fichier, service)
        return PieceJointe(nom, contenu)

    brouillon = service.courriel(
        valide,
        bordereau=piece(bordereau) if bordereau is not None else None,
        factures=[piece(fichier) for fichier in fichiers],
    )
    return _piece(brouillon.contenu, brouillon.nom_fichier, "message/rfc822", en_ligne=False)
