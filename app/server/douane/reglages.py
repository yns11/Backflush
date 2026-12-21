"""Réglages techniques du module douane, lus depuis l'environnement.

Séparés des paramètres métier (``parametres.py``) : ceux-ci se modifient dans
l'application et se stockent en base ; ceux-là dimensionnent le traitement et
se règlent au déploiement, par des variables préfixées ``DOUANE_``.

⚠️ Aucun n'est repris dans ``app/app.yaml``, et c'est voulu : une variable
posée dans le manifeste écrase le défaut du code, et l'écart ne se voit qu'en
production. N'y déclarer une variable que pour s'écarter du défaut.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class ReglagesDouane(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="DOUANE_", env_file=".env", extra="ignore", case_sensitive=False
    )

    # --- Garde-fous sur les fichiers chargés ---------------------------------
    taille_max_fichier_mo: float = Field(
        default=15.0, gt=0, description="Taille maximale d'un PDF chargé."
    )
    factures_max: int = Field(default=20, ge=1, description="Factures par transport.")
    pages_max: int = Field(
        default=40, ge=1, description="Pages lues par document ; au-delà, le fichier est refusé."
    )

    # --- Lecture par le modèle -----------------------------------------------
    #: Pages envoyées par appel. Un bordereau de vingt palettes par page produit
    #: une réponse proportionnelle : quatre pages gardent chaque appel sous la
    #: minute, et les lots d'un même document partent en parallèle.
    pages_par_appel: int = Field(default=4, ge=1, le=20)
    appels_paralleles: int = Field(default=4, ge=1, le=8)
    #: Plus grand côté de l'image d'une page, en pixels. Les modèles Claude
    #: réduisent d'eux-mêmes toute image plus grande : au-delà, on paie le
    #: transport sans gagner en netteté.
    long_cote_px: int = Field(default=1568, ge=600, le=4000)
    llm_max_tokens: int = Field(
        default=8_000, ge=500, description="Plafond de la réponse d'un appel de lecture."
    )
    delai_appel_s: float = Field(
        default=100.0, gt=0, description="Délai d'un appel au endpoint de serving."
    )

    # --- Documents produits --------------------------------------------------
    #: La date des documents est celle du jour ; encore faut-il dire où.
    #: Un conteneur tourne en UTC : à 23 h 30 à Paris en hiver, il est déjà
    #: demain pour lui — et le document porterait la mauvaise date.
    fuseau: str = "Europe/Paris"

    @property
    def taille_max_octets(self) -> int:
        return int(self.taille_max_fichier_mo * 1024 * 1024)


@lru_cache(maxsize=1)
def get_reglages() -> ReglagesDouane:
    return ReglagesDouane()
