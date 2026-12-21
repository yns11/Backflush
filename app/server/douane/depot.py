"""Stockage du paramétrage douane dans Lakebase.

Une table, une ligne : le document de paramétrage entier, en JSON. Ce choix
tient à ce qu'est ce paramétrage — un formulaire, lu et enregistré d'un bloc,
dont les champs évolueront. Le découper en colonnes ferait de chaque nouveau
champ une migration de schéma, pour une donnée que personne n'interroge en SQL.

Le module doit rester utilisable quand la base ne l'est pas : la table peut ne
pas exister encore (elle est créée par le job d'ingestion, comme les autres
tables de paramétrage), ou Lakebase peut être injoignable. La **lecture** se
replie alors sur les valeurs d'origine, en disant pourquoi ; seule
l'**écriture** échoue, avec le geste qui la débloque. Générer les documents
d'un transport ne doit pas dépendre d'une table de confort.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.server.core.errors import ConfigurationError, DonneesIndisponiblesError
from app.server.core.lakebase import LakebasePool
from app.server.douane.erreurs import PersistanceIndisponibleError
from app.server.douane.parametres import ParametresDouane, parametres_par_defaut

LOGGER = logging.getLogger("backflush.douane.depot")

#: Table de paramétrage. Déclarée dans ``src/jobs/lakebase_schema.py`` — c'est
#: le job d'ingestion qui la crée et y accorde l'écriture.
TABLE_PARAM_DOUANE = "param_douane"
#: Clé de l'unique ligne. La colonne existe pour qu'un second document — un
#: autre client, un autre flux — puisse cohabiter sans changer la table.
CLE_PARAMETRES = "parametres"

_TABLE_ABSENTE = (
    f"La table « {TABLE_PARAM_DOUANE} » n'existe pas encore dans Lakebase. Elle est créée par "
    "le job d'ingestion : exécutez-le une fois, puis réessayez."
)


@dataclass(frozen=True)
class EtatParametres:
    """Le paramétrage, et d'où il vient."""

    parametres: ParametresDouane
    #: ``base`` : lu dans Lakebase. ``defaut`` : valeurs d'origine.
    source: str
    #: Vrai si un enregistrement a une chance d'aboutir.
    persistance: bool
    #: Pourquoi le paramétrage affiché n'est pas celui de la base, le cas échéant.
    message: str | None = None
    modifie_par: str | None = None
    modifie_le: datetime | None = None


class DepotParametresDouane:
    """Lecture et écriture du document de paramétrage."""

    def __init__(self, pool: LakebasePool) -> None:
        self._pool = pool

    def lire(self) -> EtatParametres:
        """Paramétrage en vigueur ; les valeurs d'origine si la base ne répond pas."""
        try:
            with self._pool.connection() as conn:
                try:
                    with conn.cursor(row_factory=dict_row) as cur:
                        cur.execute(
                            f"SELECT valeur, modifie_par, modifie_le FROM {TABLE_PARAM_DOUANE} "
                            "WHERE cle = %s",
                            (CLE_PARAMETRES,),
                        )
                        ligne = cur.fetchone()
                except psycopg.errors.UndefinedTable:
                    # Sans cette annulation, la connexion retournerait au pool
                    # dans une transaction en échec, et la requête suivante —
                    # sans rapport — la trouverait inutilisable.
                    conn.rollback()
                    return self._defaut(persistance=False, message=_TABLE_ABSENTE)
        except ConfigurationError:
            return self._defaut(
                persistance=False,
                message="Lakebase n'est pas configuré : le paramétrage affiché est celui "
                "d'origine, et ne peut pas être modifié.",
            )
        except DonneesIndisponiblesError:
            return self._defaut(
                persistance=False,
                message="Lakebase est momentanément injoignable : le paramétrage affiché est "
                "celui d'origine.",
            )

        if ligne is None:
            # Table présente, jamais renseignée : premier lancement.
            return self._defaut(persistance=True)
        return EtatParametres(
            # La validation remplit les champs absents par leur défaut : un
            # document enregistré avant l'ajout d'un champ reste lisible.
            parametres=ParametresDouane.model_validate(ligne["valeur"]),
            source="base",
            persistance=True,
            modifie_par=ligne["modifie_par"],
            modifie_le=ligne["modifie_le"],
        )

    def enregistrer(self, parametres: ParametresDouane, *, utilisateur: str | None) -> EtatParametres:
        """Remplace le paramétrage. L'auteur et la date sont tracés."""
        maintenant = datetime.now(UTC)
        try:
            with self._pool.connexion_ecriture() as conn:
                conn.execute(
                    f"""
                    INSERT INTO {TABLE_PARAM_DOUANE} (cle, valeur, modifie_par, modifie_le)
                    VALUES (%s, %s, %s, %s)
                    ON CONFLICT (cle) DO UPDATE
                    SET valeur = EXCLUDED.valeur,
                        modifie_par = EXCLUDED.modifie_par,
                        modifie_le = EXCLUDED.modifie_le
                    """,
                    (CLE_PARAMETRES, Jsonb(parametres.model_dump(mode="json")), utilisateur, maintenant),
                )
        except ConfigurationError as exc:
            raise PersistanceIndisponibleError(
                "Lakebase n'est pas configuré : le paramétrage ne peut pas être enregistré."
            ) from exc
        except DonneesIndisponiblesError as exc:
            # Le pool enveloppe toute erreur Postgres dans la même exception :
            # la cause d'origine dit, elle, ce qu'il faut faire.
            cause = exc.__cause__
            if isinstance(cause, psycopg.errors.UndefinedTable):
                raise PersistanceIndisponibleError(_TABLE_ABSENTE) from exc
            if isinstance(cause, psycopg.errors.InsufficientPrivilege):
                raise PersistanceIndisponibleError(
                    f"Le principal de service de l'application n'a pas le droit d'écrire dans "
                    f"« {TABLE_PARAM_DOUANE} ». Le job d'ingestion accorde ce droit : "
                    "exécutez-le une fois, puis réessayez."
                ) from exc
            raise PersistanceIndisponibleError() from exc

        LOGGER.info("Paramétrage douane enregistré par %s.", utilisateur or "un utilisateur inconnu")
        return EtatParametres(
            parametres=parametres,
            source="base",
            persistance=True,
            modifie_par=utilisateur,
            modifie_le=maintenant,
        )

    @staticmethod
    def _defaut(*, persistance: bool, message: str | None = None) -> EtatParametres:
        return EtatParametres(
            parametres=parametres_par_defaut(),
            source="defaut",
            persistance=persistance,
            message=message,
        )
