"""Brouillon de courriel du transport, pièces jointes comprises.

Une application web ne peut pas ouvrir Outlook avec des pièces jointes : le
lien ``mailto:`` ne sait pas en porter, et le navigateur n'a aucun accès au
client de messagerie. Le contournement est un fichier ``.eml`` — un message au
format standard — marqué ``X-Unsent: 1`` : Outlook pour Windows l'ouvre comme
un **nouveau message à envoyer**, destinataires, objet, corps et pièces jointes
déjà en place. L'utilisateur relit, ajoute sa signature, envoie.

Limite connue, à ne pas découvrir en production : le « nouvel Outlook » et
Outlook sur le web ouvrent un ``.eml`` en lecture seule. Il faut alors
« Transférer » le message — ou passer par l'API Graph, ce qui supposerait une
inscription d'application Entra ID que ce module n'a pas.
"""

from __future__ import annotations

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from email.message import EmailMessage
from email.policy import SMTP

from app.server.douane.documents import format_date
from app.server.douane.modeles import Transport
from app.server.douane.parametres import VARIABLES_COURRIEL, ParametresDouane

_VARIABLE = re.compile(r"\{(\w+)\}")
_INTERDITS_DANS_UN_NOM = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


@dataclass(frozen=True, slots=True)
class PieceJointe:
    nom: str
    contenu: bytes


@dataclass(frozen=True, slots=True)
class Brouillon:
    nom_fichier: str
    contenu: bytes
    #: Noms des pièces effectivement jointes, dans l'ordre du message.
    pieces: tuple[str, ...]


def nom_de_fichier(nom: str, *, defaut: str = "document.pdf") -> str:
    """Nom de fichier sûr : ni chemin, ni caractère refusé par Windows."""
    propre = _INTERDITS_DANS_UN_NOM.sub("_", nom.replace("\\", "/").rsplit("/", 1)[-1]).strip(" .")
    return propre[:120] or defaut


def nom_packing_list(transport: Transport) -> str:
    return nom_de_fichier(f"Packing_List_{transport.numero_bl}.pdf")


def nom_proforma(transport: Transport) -> str:
    return nom_de_fichier(f"Proforma_Invoice_{transport.numero_bl}.pdf")


def substituer(gabarit: str, valeurs: dict[str, str]) -> str:
    """Remplace ``{variable}`` par sa valeur ; laisse intact ce qui n'en est pas une.

    Pas de ``str.format`` : un gabarit saisi par un utilisateur contient tôt ou
    tard une accolade isolée, ou un ``{0.__class__}`` — l'un lève une
    exception, l'autre lit des attributs. Ici, un nom inconnu reste tel quel.
    """
    return _VARIABLE.sub(lambda m: valeurs.get(m.group(1), m.group(0)), gabarit)


def preparer_courriel(
    transport: Transport,
    parametres: ParametresDouane,
    jour: date,
    *,
    bordereau: PieceJointe | None,
    factures: Sequence[PieceJointe],
    packing_list: bytes,
    proforma: bytes | None,
) -> Brouillon:
    """Compose le brouillon : gabarit du paramétrage, pièces choisies par lui."""
    gabarit = parametres.courriel
    choix = gabarit.pieces_jointes

    pieces: list[PieceJointe] = []
    if choix.bordereau and bordereau is not None:
        pieces.append(bordereau)
    if choix.factures:
        pieces.extend(factures)
    if choix.packing_list:
        pieces.append(PieceJointe(nom_packing_list(transport), packing_list))
    if choix.proforma and proforma is not None:
        pieces.append(PieceJointe(nom_proforma(transport), proforma))
    pieces = _noms_uniques(pieces)

    valeurs = {
        "numero_bl": transport.numero_bl,
        "factures": ", ".join(transport.factures),
        "commandes": ", ".join(transport.commandes),
        "date": format_date(jour),
        "nombre_palettes": str(transport.nombre_emballages),
        "pieces_jointes": "\n".join(f"- {piece.nom}" for piece in pieces),
    }
    assert valeurs.keys() == VARIABLES_COURRIEL.keys(), "Variables du gabarit désynchronisées."

    message = EmailMessage(policy=SMTP)
    # Un objet ne porte pas de saut de ligne : la bibliothèque le refuserait,
    # et c'est par là que s'injecte un en-tête.
    message["Subject"] = " ".join(substituer(gabarit.objet, valeurs).split())
    if gabarit.destinataires:
        message["To"] = ", ".join(gabarit.destinataires)
    if gabarit.copie:
        message["Cc"] = ", ".join(gabarit.copie)
    message["X-Unsent"] = "1"

    corps = substituer(gabarit.corps, valeurs)
    message.set_content(corps)
    # Outlook compose en HTML : sans cette variante, le brouillon s'ouvre en
    # texte brut, police à chasse fixe, et la signature de l'utilisateur perd
    # sa mise en forme.
    message.add_alternative(
        '<html><body style="font-family:Calibri,Arial,sans-serif;font-size:11pt">'
        + "".join(f"<div>{html.escape(ligne) or '&nbsp;'}</div>" for ligne in corps.split("\n"))
        + "</body></html>",
        subtype="html",
    )
    for piece in pieces:
        message.add_attachment(
            piece.contenu, maintype="application", subtype="pdf", filename=piece.nom
        )

    return Brouillon(
        nom_fichier=nom_de_fichier(f"Transport_{transport.numero_bl}.eml", defaut="Transport.eml"),
        contenu=message.as_bytes(),
        pieces=tuple(piece.nom for piece in pieces),
    )


def _noms_uniques(pieces: Sequence[PieceJointe]) -> list[PieceJointe]:
    """Nettoie les noms et départage les homonymes : deux pièces de même nom,
    et Outlook n'en montre qu'une."""
    vus: set[str] = set()
    resultat = []
    for piece in pieces:
        nom = nom_de_fichier(piece.nom)
        if not nom.lower().endswith(".pdf"):
            nom += ".pdf"
        base, rang = nom[:-4], 2
        while nom.casefold() in vus:
            nom = f"{base} ({rang}).pdf"
            rang += 1
        vus.add(nom.casefold())
        resultat.append(PieceJointe(nom, piece.contenu))
    return resultat
