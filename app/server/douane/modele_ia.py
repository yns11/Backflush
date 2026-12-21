"""Appel au modèle de fondation, par le endpoint de serving de l'application.

Le module ne sait rien des documents : il envoie des messages, rend un texte et
dit si la réponse a été tronquée. Il utilise le même endpoint que l'assistant
(``LLM_ENDPOINT``), sans dépendre de son code — le module douane doit pouvoir
évoluer sans que l'analytique le remarque.

Aucune température n'est transmise : les modèles Claude servis par Databricks
la refusent (``400 … does not support the temperature parameter``), et une
transcription n'en a pas besoin.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.server.core.config import Settings
from app.server.core.errors import AssistantIndisponibleError
from app.server.douane.reglages import ReglagesDouane

LOGGER = logging.getLogger("backflush.douane.modele")

Messages = list[dict[str, Any]]

#: Formulations par lesquelles un fournisseur signale un paramètre non
#: supporté. Restrictif à dessein : un ``400`` pour une autre raison ne doit
#: pas faire retirer un paramètre.
_REFUS_DE_PARAMETRE = re.compile(
    r"does not support|not supported|unsupported (?:parameter|value)|"
    r"unrecognized (?:request )?argument",
    re.I,
)


@dataclass(frozen=True, slots=True)
class ReponseModele:
    texte: str
    #: Vrai si le modèle s'est arrêté sur le plafond de jetons : le texte est
    #: alors incomplet, et un JSON coupé en deux ne se répare pas.
    tronquee: bool


class ModeleIA:
    """Client paresseux du endpoint de serving.

    ``fabrique_client`` rend un client compatible OpenAI ; les tests y
    substituent un faux. Par défaut c'est celui du SDK Databricks, authentifié
    par le principal de service de l'application.
    """

    def __init__(
        self,
        settings: Settings,
        reglages: ReglagesDouane,
        fabrique_client: Callable[[], Any] | None = None,
    ) -> None:
        self._settings = settings
        self._reglages = reglages
        self._fabrique = fabrique_client or _client_databricks
        self._client: Any = None
        self._verrou = threading.Lock()
        #: Appris à l'usage : si le endpoint refuse ``max_tokens``, il est
        #: retiré des appels suivants plutôt que de faire échouer chaque lecture.
        self._sans_max_tokens = False

    @property
    def active(self) -> bool:
        return self._settings.llm_enabled

    @property
    def endpoint(self) -> str:
        return self._settings.llm_endpoint

    def completer(self, messages: Messages) -> ReponseModele:
        """Un appel au modèle. Lève :class:`AssistantIndisponibleError` s'il échoue."""
        client = self._obtenir_client()
        charge: dict[str, Any] = {
            "model": self.endpoint,
            "messages": messages,
            "timeout": self._reglages.delai_appel_s,
        }
        if not self._sans_max_tokens:
            charge["max_tokens"] = self._reglages.llm_max_tokens
        try:
            reponse = client.chat.completions.create(**charge)
        except Exception as exc:
            if "max_tokens" in charge and _refuse_max_tokens(exc):
                LOGGER.warning("Le endpoint « %s » refuse max_tokens : retiré.", self.endpoint)
                self._sans_max_tokens = True
                return self.completer(messages)
            cause = _cause_lisible(exc)
            LOGGER.error("Appel au endpoint « %s » en échec : %s", self.endpoint, cause, exc_info=True)
            raise AssistantIndisponibleError(
                f"Le endpoint « {self.endpoint} » n'a pas répondu. {_remede_probable(exc)}",
                detail=cause,
            ) from exc

        try:
            choix = reponse.choices[0]
        except (AttributeError, IndexError, TypeError) as exc:
            raise AssistantIndisponibleError(
                f"Le endpoint « {self.endpoint} » a rendu une réponse vide.",
                detail="Aucun choix dans la réponse.",
            ) from exc
        return ReponseModele(
            texte=_texte_du_message(choix.message),
            tronquee=getattr(choix, "finish_reason", None) == "length",
        )

    def _obtenir_client(self) -> Any:
        if not self.active:
            raise AssistantIndisponibleError(
                "Le modèle IA est désactivé sur cette instance.",
                detail="LLM_ENABLED vaut false : saisissez le transport à la main.",
            )
        with self._verrou:
            if self._client is None:
                try:
                    self._client = self._fabrique()
                except Exception as exc:
                    LOGGER.error("Client de serving indisponible : %s", exc, exc_info=True)
                    raise AssistantIndisponibleError(
                        "Impossible de joindre le endpoint de serving. Vérifiez la ressource "
                        "« serving endpoint » de l'application et les droits du principal "
                        "de service.",
                        detail=_cause_lisible(exc),
                    ) from exc
            return self._client


def _client_databricks() -> Any:
    from databricks.sdk import WorkspaceClient

    return WorkspaceClient().serving_endpoints.get_open_ai_client()


def _texte_du_message(message: Any) -> str:
    """Texte d'une réponse, que le contenu soit une chaîne ou une liste de blocs.

    Les endpoints Claude rendent une liste de blocs dès que le raisonnement
    étendu est actif ; seuls les blocs de type ``text`` portent la réponse.
    """
    contenu = getattr(message, "content", None)
    if isinstance(contenu, str):
        return contenu
    if isinstance(contenu, list):
        morceaux = []
        for bloc in contenu:
            if isinstance(bloc, dict):
                type_bloc, texte = bloc.get("type"), bloc.get("text")
            else:
                type_bloc, texte = getattr(bloc, "type", None), getattr(bloc, "text", None)
            if type_bloc == "text" and isinstance(texte, str):
                morceaux.append(texte)
        return "".join(morceaux)
    return ""


def _cause_lisible(exc: Exception) -> str:
    """Réduit une exception de fournisseur à son code et à son message."""
    statut = getattr(exc, "status_code", None)
    corps = getattr(exc, "body", None)
    message = None
    if isinstance(corps, dict):
        message = corps.get("message") or corps.get("error_code")
    message = message or getattr(exc, "message", None) or str(exc) or type(exc).__name__
    message = " ".join(str(message).split())[:400]
    return f"HTTP {statut} — {message}" if statut else message


def _refuse_max_tokens(exc: Exception) -> bool:
    if getattr(exc, "status_code", None) != 400:
        return False
    message = _cause_lisible(exc)
    return bool(_REFUS_DE_PARAMETRE.search(message)) and "max_tokens" in message.lower()


def _remede_probable(exc: Exception) -> str:
    """Traduit l'échec en geste de correction : aucun ne se règle en réessayant, sauf deux."""
    statut = getattr(exc, "status_code", None)
    if statut == 404:
        return (
            "Endpoint introuvable : vérifiez LLM_ENDPOINT, qui doit nommer un endpoint "
            "de cet espace de travail."
        )
    if statut in (401, 403):
        return (
            "Droits insuffisants : le principal de service de l'application doit avoir "
            "« Can Query » sur le endpoint."
        )
    if statut == 400:
        return (
            "Requête refusée par le fournisseur — le détail nomme la cause. Vérifiez "
            "notamment que le endpoint accepte les images."
        )
    if statut == 413:
        return "Document trop volumineux pour un seul appel : réduisez DOUANE_PAGES_PAR_APPEL."
    if statut == 429:
        return "Quota atteint : relancez l'analyse de ce document dans un instant."
    if "timeout" in type(exc).__name__.lower() or "timed out" in str(exc).lower():
        return (
            "Délai dépassé : relancez l'analyse de ce document, ou réduisez "
            "DOUANE_PAGES_PAR_APPEL."
        )
    return "Relancez l'analyse de ce document ; si l'échec persiste, saisissez le transport à la main."
