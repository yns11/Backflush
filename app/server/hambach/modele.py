"""Vocabulaire et règles du module — sans SQL ni HTTP, donc testable seul.

Les statuts et les mesures par ligne viennent tout faits de la table de faits
(voir ``src/sql/hambach/10_fact_stock_hambach.sql``). Ce module porte ce qui se
calcule **sur un ensemble de lignes**, et qui dépend donc des filtres de
l'écran : les deux taux de concordance et les indicateurs d'un jour.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.server.domain.dictionary import Colonne

# --- Statuts de rapprochement (valeurs de la colonne `statut`) ----------------
CONCORDANT = "CONCORDANT"
ECART = "ECART"
ERP_SEUL = "ERP_SEUL"
LOGISTIQUE_SEUL = "LOGISTIQUE_SEUL"

Statut = Literal["CONCORDANT", "ECART", "ERP_SEUL", "LOGISTIQUE_SEUL"]

#: Sous-ensemble de lignes affiché dans la table d'un jour.
#: ``ecarts`` — tout ce qui n'est pas concordant — est la vue par défaut : c'est
#: la liste de travail, celle qu'on vient chercher.
VueLignes = Literal["ecarts", "tous", "ECART", "ERP_SEUL", "LOGISTIQUE_SEUL", "CONCORDANT"]


def libelles_statut(logisticien: str) -> dict[str, str]:
    """Libellés affichés, au nom du logisticien du magasin."""
    return {
        CONCORDANT: "Concordant",
        ECART: "Écart de quantité",
        ERP_SEUL: "ERP seul",
        LOGISTIQUE_SEUL: f"{logisticien} seul",
    }


class FiltresStock(BaseModel):
    """Sélection commune à tous les écrans du module."""

    magasin: str = Field(min_length=1, max_length=64)
    date_debut: date | None = None
    date_fin: date | None = None
    categories: list[str] = Field(default_factory=list, max_length=200)
    programmes: list[str] = Field(default_factory=list, max_length=200)
    recherche: str | None = Field(default=None, max_length=120)

    def sans_criteres_article(self) -> FiltresStock:
        """Même magasin et même période, sans les filtres portant sur l'article.

        La fiche d'un article se lit sur toute la période, que l'article
        corresponde ou non à la recherche saisie dans une autre table.
        """
        return FiltresStock(
            magasin=self.magasin, date_debut=self.date_debut, date_fin=self.date_fin
        )


# --- Taux de concordance -------------------------------------------------------
def taux_articles(nb_concordants: int, nb_articles: int) -> float | None:
    """Part des articles concordants, en points de pourcentage."""
    if not nb_articles:
        return None
    return 100.0 * nb_concordants / nb_articles


def taux_quantite(qte_commune: float, qte_max: float, nb_articles: int) -> float | None:
    """Part du stock sur laquelle les deux sources s'accordent, en points.

    Σ min(ERP, logisticien) / Σ max(ERP, logisticien) : chaque article pèse
    par son volume, là où le taux par article donne le même poids à une vis et
    à un stator. Un ensemble non vide dont le stock est nul des deux côtés
    concorde à 100 % ; un ensemble vide n'a pas de taux.
    """
    if not nb_articles:
        return None
    if not qte_max:
        return 100.0
    return 100.0 * qte_commune / qte_max


def completer_jour(ligne: dict[str, Any]) -> dict[str, Any]:
    """Ajoute à un agrégat journalier ses deux taux et son nombre d'écarts."""
    nb_articles = int(ligne["nb_articles"])
    nb_concordants = int(ligne["nb_concordants"])
    return {
        **ligne,
        "nb_en_ecart": nb_articles - nb_concordants,
        "taux_articles": taux_articles(nb_concordants, nb_articles),
        "taux_quantite": taux_quantite(
            float(ligne["qte_commune"] or 0), float(ligne["qte_max"] or 0), nb_articles
        ),
    }


def completer_article(ligne: dict[str, Any]) -> dict[str, Any]:
    """Ajoute à la synthèse d'un article ses taux sur la période."""
    nb_jours = int(ligne["nb_jours"])
    return {
        **ligne,
        "taux_jours": taux_articles(int(ligne["nb_jours_concordants"]), nb_jours),
        "taux_quantite": taux_quantite(
            float(ligne["qte_commune"] or 0), float(ligne["qte_max"] or 0), nb_jours
        ),
    }


def resumer_article(historique: list[dict[str, Any]]) -> dict[str, Any]:
    """Synthèse d'un article à partir de son historique jour par jour."""
    nb_jours = len(historique)
    concordants = sum(1 for jour in historique if jour["statut"] == CONCORDANT)
    dernier = historique[-1] if historique else None
    return {
        "nb_jours": nb_jours,
        "nb_jours_concordants": concordants,
        "taux_jours": taux_articles(concordants, nb_jours),
        "taux_quantite": taux_quantite(
            sum(float(jour["qte_commune"] or 0) for jour in historique),
            sum(float(jour["qte_max"] or 0) for jour in historique),
            nb_jours,
        ),
        "ecart_abs_cumule": sum(abs(float(jour["ecart"] or 0)) for jour in historique),
        "dernier_jour": dernier["stock_date"] if dernier else None,
        "ecart_dernier_jour": dernier["ecart"] if dernier else None,
        "statut_dernier_jour": dernier["statut"] if dernier else None,
        "jours_en_ecart": dernier["jours_en_ecart"] if dernier else 0,
        "ecart_valorise_dernier_jour": dernier["ecart_valorise"] if dernier else None,
    }


# --- Colonnes des exports ------------------------------------------------------
# Déclarées avec le même objet que les grilles du backflush : le générateur de
# classeur ne connaît qu'un format de colonne, quel que soit le module.
def _qte(cle: str, libelle: str, aide: str = "") -> Colonne:
    return Colonne(cle=cle, libelle=libelle, type="decimal", alignement="droite",
                   decimales=3, largeur=110, aide=aide)


def _entier(cle: str, libelle: str, aide: str = "") -> Colonne:
    return Colonne(cle=cle, libelle=libelle, type="entier", alignement="droite",
                   largeur=95, aide=aide)


def _taux(cle: str, libelle: str, aide: str = "") -> Colonne:
    return Colonne(cle=cle, libelle=libelle, type="pourcent", alignement="droite",
                   decimales=1, largeur=110, aide=aide)


def _euro(cle: str, libelle: str, aide: str = "") -> Colonne:
    return Colonne(cle=cle, libelle=libelle, type="euro", alignement="droite",
                   decimales=2, largeur=120, aide=aide)


_JOUR = Colonne(cle="stock_date", libelle="Jour de stock", type="date", largeur=100,
                aide="Jour J : relevé du logisticien de J, photo ERP de J-1.")
_ARTICLE = Colonne(cle="item_id", libelle="Article", type="texte", largeur=140)
_DESIGNATION = Colonne(cle="item_name", libelle="Désignation", type="texte", largeur=260)
_CATEGORIE = Colonne(cle="categorie", libelle="Catégorie", type="texte", largeur=120)
_PROGRAMME = Colonne(cle="programme", libelle="Programme", type="texte", largeur=110)


def colonnes_jours(logisticien: str) -> list[Colonne]:
    """Une ligne par jour de stock."""
    return [
        _JOUR,
        _taux("taux_quantite", "Concordance quantités",
              "Σ min(ERP, logisticien) / Σ max(ERP, logisticien)."),
        _taux("taux_articles", "Concordance articles",
              "Articles concordants / articles suivis ce jour-là."),
        _entier("nb_articles", "Articles suivis"),
        _entier("nb_concordants", "Concordants"),
        _entier("nb_ecart_quantite", "Écart de quantité"),
        _entier("nb_erp_seul", "ERP seul"),
        _entier("nb_logistique_seul", f"{logisticien} seul"),
        _qte("qte_erp", "Stock ERP (J-1)"),
        _qte("qte_logistique", f"Stock {logisticien} (J)"),
        _qte("ecart_net", "Écart net", "Σ (logisticien − ERP)."),
        _qte("ecart_abs", "Écart absolu", "Σ |logisticien − ERP|."),
        _euro("ecart_abs_valorise", "Écart absolu valorisé",
              "Σ |écart| × coût standard ; les articles sans coût n'y entrent pas."),
        _entier("nb_nouveaux_ecarts", "Nouveaux écarts",
                "Articles en écart ce jour-là qui ne l'étaient pas la veille."),
        _entier("nb_ecarts_resolus", "Écarts résolus",
                "Articles concordants ce jour-là qui étaient en écart la veille."),
        Colonne(cle="photo_erp", libelle="Photo ERP présente", type="booleen", largeur=90,
                aide="Non : la photo ERP de la veille manquait, la comparaison n'est pas "
                     "significative."),
    ]


def colonnes_lignes(logisticien: str) -> list[Colonne]:
    """Une ligne par jour de stock et article."""
    return [
        _JOUR, _ARTICLE, _DESIGNATION, _CATEGORIE, _PROGRAMME,
        Colonne(cle="unite", libelle="Unité", type="texte", largeur=70),
        _qte("qte_erp", "ERP (J-1)", "Vide : article absent de la photo ERP."),
        _qte("qte_logistique", f"{logisticien} (J)", "Vide : article absent du relevé."),
        _qte("ecart", "Écart", "Logisticien − ERP, côté absent compté 0."),
        _taux("taux_quantite", "Concordance qté"),
        Colonne(cle="statut_libelle", libelle="Statut", type="texte", largeur=140),
        _entier("jours_en_ecart", "Jours en écart",
                "Jours de stock consécutifs en écart, celui-ci compris."),
        _euro("cout_standard", "Coût standard"),
        _euro("ecart_valorise", "Écart valorisé", "Écart × coût standard."),
    ]


def colonnes_articles(logisticien: str) -> list[Colonne]:
    """Une ligne par article, sur la période."""
    return [
        _ARTICLE, _DESIGNATION, _CATEGORIE, _PROGRAMME,
        _taux("taux_quantite", "Concordance quantités",
              "Σ min / Σ max sur les jours où l'article est suivi."),
        _taux("taux_jours", "Jours concordants (%)"),
        _entier("nb_jours_concordants", "Jours concordants"),
        _entier("nb_jours", "Jours suivis"),
        _qte("ecart_abs_cumule", "Écart absolu cumulé", "Σ |écart| sur la période."),
        _qte("qte_erp", "ERP dernier jour"),
        _qte("qte_logistique", f"{logisticien} dernier jour"),
        _qte("ecart", "Écart dernier jour"),
        Colonne(cle="statut_libelle", libelle="Statut dernier jour", type="texte", largeur=140),
        _entier("jours_en_ecart", "Jours en écart",
                "Jours de stock consécutifs en écart au dernier jour."),
        _euro("ecart_valorise", "Écart valorisé dernier jour"),
    ]
