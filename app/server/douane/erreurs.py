"""Erreurs propres au module douane.

Elles héritent de :class:`BackflushError` : le gestionnaire d'erreurs de
l'application les traduit donc en réponse HTTP sans rien savoir du module.
"""

from __future__ import annotations

from app.server.core.errors import BackflushError


class DocumentIllisibleError(BackflushError):
    """Le fichier chargé n'est pas un PDF exploitable."""

    status_code = 422
    message = "Ce fichier n'est pas un PDF lisible."


class ExtractionImpossibleError(BackflushError):
    """Le modèle a répondu, mais sa réponse n'est pas exploitable.

    Distincte d'une panne de endpoint (:class:`AssistantIndisponibleError`) :
    ici la chaîne technique fonctionne, c'est le contenu qui ne convient pas —
    réponse tronquée, JSON invalide après une seconde tentative. Le remède n'est
    pas le même, donc le message non plus.
    """

    status_code = 502
    message = "Le modèle n'a pas su lire ce document."


class PersistanceIndisponibleError(BackflushError):
    """Le paramétrage ne peut pas être enregistré dans Lakebase."""

    status_code = 503
    message = "Le paramétrage ne peut pas être enregistré pour le moment."
