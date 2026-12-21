"""Façade du module douane : ce que les routes ont le droit d'appeler.

Elle assemble le dépôt de paramètres, l'extracteur et la mise en page, et fixe
les deux choses qui ne doivent se décider qu'à un endroit : quel paramétrage
est en vigueur, et quel jour on est.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from app.server.douane import documents, rapprochement
from app.server.douane.courriel import Brouillon, PieceJointe, preparer_courriel
from app.server.douane.depot import DepotParametresDouane, EtatParametres
from app.server.douane.extraction import ExtracteurDocuments
from app.server.douane.modele_ia import ModeleIA
from app.server.douane.modeles import ExtractionBL, ExtractionFacture, Rapprochement, Transport
from app.server.douane.parametres import ParametresDouane
from app.server.douane.reglages import ReglagesDouane


class ServiceDouane:
    def __init__(
        self,
        depot: DepotParametresDouane,
        modele: ModeleIA,
        reglages: ReglagesDouane,
        horloge: Callable[[], datetime] | None = None,
    ) -> None:
        self._depot = depot
        self._modele = modele
        self._reglages = reglages
        self._extracteur = ExtracteurDocuments(modele, reglages)
        self._fuseau = ZoneInfo(reglages.fuseau)
        #: Rend l'instant présent, avec son fuseau. Injectable : un test qui
        #: fixe l'heure vérifie le passage de minuit sans attendre minuit.
        self._horloge = horloge or (lambda: datetime.now(UTC))

    @property
    def reglages(self) -> ReglagesDouane:
        return self._reglages

    def aujourd_hui(self) -> date:
        """La date portée par les documents : celle du jour, au fuseau configuré."""
        return self._horloge().astimezone(self._fuseau).date()

    def etat(self) -> dict:
        """Ce que l'interface doit savoir avant d'afficher le module."""
        return {
            "ia": {"active": self._modele.active, "endpoint": self._modele.endpoint},
            "limites": {
                "taille_max_fichier_mo": self._reglages.taille_max_fichier_mo,
                "factures_max": self._reglages.factures_max,
                "pages_max": self._reglages.pages_max,
            },
            "date_du_jour": self.aujourd_hui().isoformat(),
        }

    # -- Paramétrage ---------------------------------------------------------
    def parametres(self) -> EtatParametres:
        return self._depot.lire()

    def enregistrer_parametres(
        self, parametres: ParametresDouane, *, utilisateur: str | None
    ) -> EtatParametres:
        return self._depot.enregistrer(parametres, utilisateur=utilisateur)

    # -- Analyse -------------------------------------------------------------
    def lire_bl(self, contenu: bytes, nom_fichier: str) -> ExtractionBL:
        return self._extracteur.lire_bl(contenu, nom_fichier)

    def lire_facture(self, contenu: bytes, nom_fichier: str) -> ExtractionFacture:
        return self._extracteur.lire_facture(contenu, nom_fichier)

    def rapprocher(self, bl: ExtractionBL, factures: Sequence[ExtractionFacture]) -> Rapprochement:
        return rapprochement.rapprocher(bl, factures, self.parametres().parametres)

    # -- Documents -----------------------------------------------------------
    def packing_list(self, transport: Transport) -> bytes:
        return documents.generer_packing_list(
            transport, self.parametres().parametres, self.aujourd_hui()
        )

    def proforma(self, transport: Transport) -> bytes:
        return documents.generer_proforma(
            transport, self.parametres().parametres, self.aujourd_hui()
        )

    def courriel(
        self,
        transport: Transport,
        *,
        bordereau: PieceJointe | None,
        factures: Sequence[PieceJointe],
    ) -> Brouillon:
        # Un seul paramétrage et une seule date pour le message et ses pièces :
        # lus deux fois, ils pourraient différer d'un document à l'autre.
        parametres = self.parametres().parametres
        jour = self.aujourd_hui()
        return preparer_courriel(
            transport,
            parametres,
            jour,
            bordereau=bordereau,
            factures=factures,
            packing_list=documents.generer_packing_list(transport, parametres, jour),
            proforma=(
                documents.generer_proforma(transport, parametres, jour)
                if transport.emballages
                else None
            ),
        )
