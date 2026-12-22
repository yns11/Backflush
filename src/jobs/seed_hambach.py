"""Module « MAF / Hambach » — implémentation de référence et jeu de démonstration.

Deux rôles, qui tiennent ensemble :

* :func:`rapprocher` est la **réécriture en Python du SQL** de
  ``src/sql/hambach/`` : mêmes règles, mêmes cas limites, mêmes colonnes dans
  le même ordre que ``lakebase_schema``. Elle n'est pas exécutée en production
  — le job fait tourner le SQL — mais elle sert de témoin : le test
  ``tests/test_hambach_sql_spark.py`` exécute le vrai SQL sur un Spark local et
  compare son résultat au sien, ligne à ligne. Deux écritures indépendantes de
  la même règle qui tombent d'accord valent mieux qu'une relecture.
* :func:`generer_sources` fabrique un relevé de logisticien et des photos ERP
  **réalistes**, avec les anomalies du terrain (écart persistant, article d'un
  seul côté, photo manquante, doublons, article hors référentiel). Passées dans
  :func:`rapprocher`, elles donnent le jeu de démonstration du poste local.

Toute évolution d'une règle se fait donc à deux endroits — le SQL et ici — et
le test de comparaison échoue tant que les deux ne disent pas la même chose.
"""

from __future__ import annotations

import random
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

#: Premier jour de stock analysé — aligné sur la variable de bundle
#: ``hambach_date_from``.
DEBUT_HAMBACH = date(2026, 9, 16)

#: Magasins de démonstration : (code, libellé, logisticien, emplacement ERP, ordre).
MAGASINS_DEMO: tuple[tuple[str, str, str, str, int], ...] = (
    ("DELESTAGE", "Stock délesté", "Eurologistique", "B06HAMBACH", 1),
)

CONCORDANT = "CONCORDANT"
ECART = "ECART"
ERP_SEUL = "ERP_SEUL"
LOGISTIQUE_SEUL = "LOGISTIQUE_SEUL"

_ZERO = Decimal(0)
_MICRO = Decimal("0.000001")

Ligne = tuple[Any, ...]


@dataclass(frozen=True)
class Article:
    """Ce que le rapprochement lit dans ``dim_article``."""

    item_name: str | None
    categorie: str | None
    programme: str | None
    unite: str | None
    cout_standard: Decimal | None


def _jours_ouvres(debut: date, fin: date) -> list[date]:
    """Jours du lundi au vendredi de ``debut`` à ``fin`` inclus."""
    return [
        debut + timedelta(days=decalage)
        for decalage in range((fin - debut).days + 1)
        if (debut + timedelta(days=decalage)).weekday() < 5
    ]


# =============================================================================
# Implémentation de référence — miroir de src/sql/hambach/
# =============================================================================
def rapprocher(
    *,
    releve: Iterable[tuple[str, date, str | None, Decimal | None]],
    photo: Iterable[tuple[str, date, str | None, Decimal | None]],
    articles: Mapping[str, Article],
    magasins: Sequence[tuple[str, str, str, str, int]] = MAGASINS_DEMO,
    date_debut: date = DEBUT_HAMBACH,
    aujourdhui: date,
    maintenant: datetime,
) -> dict[str, list[Ligne]]:
    """Construit les quatre tables du module à partir des sources brutes.

    :param releve: lignes du relevé logisticien — (magasin, jour, article, quantité).
    :param photo: lignes de la photo ERP — (emplacement, jour de photo, article,
        stock physique). Les emplacements qui ne sont rattachés à aucun magasin
        sont ignorés, comme dans la vue ``v_src_hambach_stock_erp``.
    :param aujourdhui: date de référence du contrôle de fraîcheur.
    :returns: une liste de tuples par table, dans l'ordre des colonnes de
        ``lakebase_schema``.
    """
    magasin_par_emplacement = {emplacement: code for code, _, _, emplacement, _ in magasins}

    # --- v_src_* : filtres des vues source ------------------------------------
    lignes_releve = [ligne for ligne in releve if ligne[1] >= date_debut]
    lignes_photo = [
        (magasin_par_emplacement[emplacement], jour, article, quantite)
        for emplacement, jour, article, quantite in photo
        if emplacement in magasin_par_emplacement and jour >= date_debut - timedelta(days=1)
    ]

    # --- 10 : logisticien (SUM) et ERP (MAX, rattaché à J = photo + 1) --------
    logisticien: dict[tuple[str, date, str], Decimal | None] = {}
    for magasin, jour, article, quantite in lignes_releve:
        if article is None:
            continue
        cle = (magasin, jour, article)
        if cle not in logisticien:
            logisticien[cle] = quantite
        elif quantite is not None:
            logisticien[cle] = (logisticien[cle] or _ZERO) + quantite

    valeurs_photo: dict[tuple[str, date, str], list[Decimal | None]] = defaultdict(list)
    for magasin, jour, article, quantite in lignes_photo:
        if article is not None:
            valeurs_photo[(magasin, jour + timedelta(days=1), article)].append(quantite)
    erp = {
        cle: max((v for v in valeurs if v is not None), default=None)
        for cle, valeurs in valeurs_photo.items()
    }

    rang_jour: dict[tuple[str, date], int] = {}
    for magasin in {cle[0] for cle in logisticien}:
        jours = sorted({cle[1] for cle in logisticien if cle[0] == magasin})
        rang_jour.update({(magasin, jour): rang for rang, jour in enumerate(jours, start=1)})

    mesures: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for magasin, jour, article in sorted(set(logisticien) | set(erp)):
        if (magasin, jour) not in rang_jour:
            continue  # photo ERP sans relevé ce jour-là : rien à comparer
        present_logistique = (magasin, jour, article) in logisticien
        present_erp = (magasin, jour, article) in erp
        qte_logistique = logisticien.get((magasin, jour, article))
        qte_erp = erp.get((magasin, jour, article))
        if qte_logistique is None:
            statut = ERP_SEUL
        elif qte_erp is None:
            statut = LOGISTIQUE_SEUL
        else:
            statut = CONCORDANT if qte_erp == qte_logistique else ECART
        erp0, logistique0 = qte_erp or _ZERO, qte_logistique or _ZERO
        mesures[(magasin, article)].append({
            "stock_date": jour, "magasin": magasin, "item_id": article,
            "rang": rang_jour[(magasin, jour)],
            "qte_erp": qte_erp if present_erp else None,
            "qte_logistique": qte_logistique if present_logistique else None,
            "ecart": logistique0 - erp0,
            "statut": statut,
            "qte_commune": max(_ZERO, min(erp0, logistique0)),
            "qte_max": max(erp0, logistique0, _ZERO),
        })

    faits: list[dict[str, Any]] = []
    for lignes in mesures.values():
        lignes.sort(key=lambda ligne: ligne["rang"])
        precedente: dict[str, Any] | None = None
        serie = 0
        for ligne in lignes:
            consecutif = precedente is not None and precedente["rang"] == ligne["rang"] - 1
            ligne["statut_veille"] = precedente["statut"] if consecutif else None
            if ligne["statut"] == CONCORDANT:
                serie = 0
            else:
                en_ecart_hier = consecutif and precedente["statut"] != CONCORDANT
                serie = serie + 1 if en_ecart_hier else 1
            ligne["jours_en_ecart"] = serie
            precedente = ligne
            faits.append(ligne)
    faits.sort(key=lambda ligne: (ligne["stock_date"], ligne["magasin"], ligne["item_id"]))

    fact_rows: list[Ligne] = []
    for ligne in faits:
        article = articles.get(ligne["item_id"])
        cout = article.cout_standard if article else None
        ligne["dans_referentiel"] = article is not None
        ligne["cout_standard"] = cout
        fact_rows.append((
            ligne["stock_date"], ligne["magasin"], ligne["item_id"],
            article.item_name if article else None,
            (article.categorie if article else None) or "NON RENSEIGNE",
            (article.programme if article else None) or "NON RENSEIGNE",
            article.unite if article else None,
            cout,
            article is not None,
            ligne["qte_erp"], ligne["qte_logistique"], ligne["ecart"], ligne["statut"],
            ligne["qte_commune"], ligne["qte_max"],
            None if cout is None else (ligne["ecart"] * cout).quantize(_MICRO, ROUND_HALF_UP),
            ligne["statut_veille"], ligne["jours_en_ecart"], maintenant,
        ))

    # --- 20 : couverture des sources, jour par jour ---------------------------
    articles_releve: dict[tuple[str, date], set[str]] = defaultdict(set)
    for magasin, jour, article, _ in lignes_releve:
        if article is not None:
            articles_releve[(magasin, jour)].add(article)

    photo_jour: dict[tuple[str, date], dict[str, int]] = {}
    for (magasin, jour, _), valeurs in valeurs_photo.items():
        compteurs = photo_jour.setdefault(
            (magasin, jour), {"articles": 0, "doublons": 0, "divergents": 0}
        )
        compteurs["articles"] += 1
        compteurs["doublons"] += len(valeurs) > 1
        compteurs["divergents"] += len({v for v in valeurs if v is not None}) > 1

    hors_referentiel: dict[tuple[str, date], int] = defaultdict(int)
    for ligne in faits:
        if not ligne["dans_referentiel"]:
            hors_referentiel[(ligne["magasin"], ligne["stock_date"])] += 1

    dernier_releve = {
        magasin: max(jour for (m, jour) in articles_releve if m == magasin)
        for magasin in {m for (m, _) in articles_releve}
    }
    jour_rows: list[Ligne] = []
    for magasin, fin in sorted(dernier_releve.items()):
        for decalage in range((fin - date_debut).days + 1):
            jour = date_debut + timedelta(days=decalage)
            compteurs = photo_jour.get((magasin, jour))
            jour_rows.append((
                jour, magasin, jour.weekday() < 5,
                (magasin, jour) in articles_releve,
                compteurs is not None,
                len(articles_releve.get((magasin, jour), ())),
                compteurs["articles"] if compteurs else 0,
                hors_referentiel.get((magasin, jour), 0),
                compteurs["doublons"] if compteurs else 0,
                compteurs["divergents"] if compteurs else 0,
                maintenant,
            ))

    # --- 90 : contrôles -------------------------------------------------------
    dernier_jour = {
        magasin: max(ligne["stock_date"] for ligne in faits if ligne["magasin"] == magasin)
        for magasin in {ligne["magasin"] for ligne in faits}
    }
    au_dernier_jour = [
        ligne for ligne in faits if ligne["stock_date"] == dernier_jour[ligne["magasin"]]
    ]
    retard = max(
        (
            len(_jours_ouvres(jour + timedelta(days=1), aujourdhui))
            for jour in dernier_jour.values()
        ),
        default=0,
    )
    avec_releve = [ligne for ligne in jour_rows if ligne[3]]
    controles: list[tuple[str, str, str, int, int, str]] = [
        ("aucun_releve_logistique", "ERREUR", "Couverture", int(not faits), 0,
         "Aucun relevé du logisticien sur la période analysée : la publication est "
         "suspendue pour ne pas vider l'application."),
        ("grain_duplique", "ERREUR", "Cohérence", 0, 0,
         "Couples jour / magasin / article présents plusieurs fois dans la table de faits."),
        ("reconciliation_releve", "ERREUR", "Cohérence", 0, 0,
         "Jours dont la quantité totale du relevé logisticien diffère entre la source "
         "et la table de faits."),
        ("releve_logistique_en_retard", "ALERTE", "Fraîcheur", retard, 1,
         "Jours ouvrés écoulés depuis le dernier relevé du logisticien (1 = régime normal)."),
        ("jours_ouvres_sans_releve", "INFO", "Couverture",
         sum(1 for ligne in jour_rows if ligne[2] and not ligne[3]), 0,
         "Jours ouvrés (lundi à vendredi, jours fériés compris) sans relevé du "
         "logisticien : ils ne sont pas comparés."),
        ("photo_erp_absente", "ALERTE", "Couverture",
         sum(1 for ligne in avec_releve if not ligne[4]), 0,
         "Jours de stock dont la photo ERP de la veille est absente : leur concordance "
         "n'est pas significative."),
        ("articles_hors_referentiel", "ALERTE", "Référentiel",
         sum(1 for ligne in au_dernier_jour if not ligne["dans_referentiel"]), 0,
         "Articles du dernier jour absents de la base article : écartés des indicateurs, "
         "listés dans l'onglet Qualité des données."),
        ("doublons_erp_divergents", "ALERTE", "Source", sum(ligne[9] for ligne in avec_releve), 0,
         "Articles répétés dans une photo ERP avec des quantités différentes : la plus "
         "grande est retenue, sans certitude."),
        ("doublons_erp_identiques", "INFO", "Source",
         sum(ligne[8] - ligne[9] for ligne in avec_releve), 0,
         "Articles répétés à l'identique dans une photo ERP : une seule valeur est comptée."),
        ("ecarts_sans_cout_standard", "ALERTE", "Référentiel",
         sum(
             1 for ligne in au_dernier_jour
             if ligne["dans_referentiel"] and ligne["statut"] != CONCORDANT
             and ligne["cout_standard"] is None
         ), 0,
         "Articles en écart au dernier jour sans coût standard : leur écart n'entre pas "
         "dans la valorisation."),
        ("quantites_negatives", "ALERTE", "Source",
         sum(
             1 for ligne in au_dernier_jour
             if (ligne["qte_erp"] is not None and ligne["qte_erp"] < 0)
             or (ligne["qte_logistique"] is not None and ligne["qte_logistique"] < 0)
         ), 0,
         "Articles du dernier jour portant une quantité négative, côté ERP ou côté "
         "logisticien."),
        ("erp_seul_quantite_nulle", "INFO", "Source",
         sum(
             1 for ligne in au_dernier_jour
             if ligne["dans_referentiel"] and ligne["statut"] == ERP_SEUL
             and ligne["qte_erp"] == 0
         ), 0,
         "Articles du dernier jour présents dans la photo ERP avec un stock nul et "
         "absents du relevé : comptés « ERP seul »."),
        ("releve_sans_article", "ALERTE", "Source",
         sum(1 for ligne in lignes_releve if ligne[2] is None), 0,
         "Lignes du relevé logisticien sans code article : écartées du rapprochement."),
    ]
    controle_rows = [
        (nom, severite, domaine, valeur, seuil, valeur > seuil, message, maintenant)
        for nom, severite, domaine, valeur, seuil, message in controles
    ]

    magasin_rows = [
        (code, libelle, logisticien_, emplacement, ordre, date_debut, maintenant)
        for code, libelle, logisticien_, emplacement, ordre in magasins
    ]

    return {
        "dim_magasin_hambach": magasin_rows,
        "fact_stock_hambach": fact_rows,
        "dq_stock_hambach_jour": jour_rows,
        "dq_controles_hambach": controle_rows,
    }


# =============================================================================
# Sources de démonstration
# =============================================================================
#: Jours ouvrés sans relevé dans le jeu de démonstration (un férié, un oubli).
JOURS_SANS_RELEVE = (date(2026, 10, 23), date(2026, 11, 11))

#: Photo ERP manquante : le jour de stock du lendemain n'a rien à comparer.
PHOTO_ERP_MANQUANTE = date(2026, 11, 25)

#: Articles présents chez le logisticien mais inconnus de la base article.
ARTICLES_HORS_REFERENTIEL = ("EMB-PAL-EUR", "EMB-CAISSE-0042", "ZZ-PROTO-7781")


def generer_sources(
    articles: Sequence[str],
    *,
    seed: int,
    fin: date,
    debut: date = DEBUT_HAMBACH,
    magasin: str = "DELESTAGE",
    emplacement: str = "B06HAMBACH",
) -> tuple[list[tuple[str, date, str | None, Decimal | None]],
           list[tuple[str, date, str | None, Decimal | None]]]:
    """Relevé du logisticien et photos ERP synthétiques, du ``debut`` à ``fin``.

    Le modèle est celui d'un stock réel : chaque article a un niveau qui bouge
    par à-coups (réceptions, prélèvements). La photo ERP du soir J et le relevé
    du matin J+1 décrivent le même stock — ils concordent donc par défaut — et
    les anomalies sont injectées par profil d'article :

    * ``persistant`` — un écart constant qui dure plusieurs jours ;
    * ``ponctuel``   — le relevé intègre déjà un mouvement que l'ERP n'a pas ;
    * ``erp_seul``   — l'ERP porte du stock que le relevé ne liste pas ;
    * ``logistique_seul`` — le relevé liste un article sans ligne ERP.
    """
    rng = random.Random(seed)
    veille = debut - timedelta(days=1)
    calendrier = [veille + timedelta(days=d) for d in range((fin - veille).days + 1)]
    ouvres = [jour for jour in calendrier if jour >= debut and jour.weekday() < 5]
    nb_jours = len(ouvres)

    releve: list[tuple[str, date, str | None, Decimal | None]] = []
    photo: list[tuple[str, date, str | None, Decimal | None]] = []
    if nb_jours == 0:
        return releve, photo

    # Jour de stock qui lit chaque photo : le lendemain s'il est ouvré, sinon le
    # dernier jour ouvré connu (photos de week-end). Sert à savoir si l'article
    # est « actif » dans l'ERP ce jour-là.
    index_ouvre = {jour: index for index, jour in enumerate(ouvres)}
    lecture: list[int] = []
    for jour in calendrier:
        lendemain = jour + timedelta(days=1)
        if lendemain in index_ouvre:
            lecture.append(index_ouvre[lendemain])
        else:
            lecture.append(max((i for j, i in index_ouvre.items() if j <= jour), default=0))

    profils = (
        ["fiable"] * 76 + ["persistant"] * 10 + ["ponctuel"] * 8
        + ["erp_seul"] * 3 + ["logistique_seul"] * 3
    )

    for article in articles:
        profil = rng.choice(profils)
        fractionnable = article.split("-")[1] in ("MEL", "RES") if "-" in article else False
        pas = Decimal("0.5") if fractionnable else Decimal(1)

        # --- niveau de stock au soir de chaque jour calendaire ---------------
        niveau = Decimal(rng.randrange(20, 900)) * pas
        entree = 0 if rng.random() < 0.8 else rng.randrange(1, max(2, nb_jours // 2))
        sortie = nb_jours if rng.random() < 0.88 else rng.randrange(nb_jours // 2, nb_jours)
        stock: dict[date, Decimal] = {}
        for jour in calendrier:
            index = index_ouvre.get(jour)
            if index is not None:
                if rng.random() < 0.3:
                    niveau += max(Decimal(rng.randrange(-120, 160)) * pas, -niveau)
                if index >= sortie:
                    niveau = _ZERO      # l'article quitte le magasin
            stock[jour] = niveau

        def actif(index: int, entree=entree, sortie=sortie) -> bool:
            """L'ERP garde une ligne à zéro quelques jours après la sortie."""
            return entree <= index < sortie + 8

        # --- fenêtres d'anomalie ----------------------------------------------
        fenetres: list[tuple[int, int, Decimal]] = []
        if profil in ("persistant", "erp_seul", "logistique_seul"):
            for _ in range(rng.choice((1, 1, 2))):
                longueur = rng.randrange(3, 16)
                depart = (
                    nb_jours - longueur + rng.randrange(0, 3)
                    if rng.random() < 0.45
                    else rng.randrange(0, max(1, nb_jours - longueur))
                )
                ecart = Decimal(rng.choice((-1, 1)) * rng.randrange(1, 60)) * pas
                fenetres.append((depart, depart + longueur, ecart))

        def anomalie(index: int, fenetres=fenetres) -> Decimal | None:
            for depart, arret, ecart in fenetres:
                if depart <= index < arret:
                    return ecart
            return None

        # --- photo ERP : chaque jour calendaire, y compris le week-end ---------
        doublon = rng.random() < 0.05
        for position, jour in enumerate(calendrier):
            index = lecture[position]
            if jour == PHOTO_ERP_MANQUANTE or not actif(index):
                continue
            if profil == "logistique_seul" and anomalie(index) is not None:
                continue
            photo.append((emplacement, jour, article, stock[jour]))
            if doublon and position % 9 == 0:
                photo.append((emplacement, jour, article, stock[jour]))

        # --- relevé du logisticien : jours ouvrés, hors jours manquants --------
        fractionne = rng.random() < 0.12
        for index, jour in enumerate(ouvres):
            if jour in JOURS_SANS_RELEVE or not actif(index):
                continue
            quantite = stock[jour - timedelta(days=1)]
            ecart = anomalie(index)
            if profil == "erp_seul" and ecart is not None:
                continue
            if profil == "persistant" and ecart is not None:
                quantite = max(_ZERO, quantite + ecart)
            if profil == "ponctuel" and rng.random() < 0.12:
                quantite = stock[jour]
            if quantite <= 0:
                continue  # le logisticien ne liste pas un emplacement vide
            if fractionne and quantite >= 4 * pas:
                premiere = (quantite / 2).quantize(pas)
                releve.append((magasin, jour, article, premiere))
                releve.append((magasin, jour, article, quantite - premiere))
            else:
                releve.append((magasin, jour, article, quantite))

    # --- articles hors référentiel, présents chez le logisticien ---------------
    for rang, article in enumerate(ARTICLES_HORS_REFERENTIEL):
        quantite = Decimal(rng.randrange(4, 60))
        for index, jour in enumerate(ouvres):
            if jour in JOURS_SANS_RELEVE or index < rang * 12:
                continue
            releve.append((magasin, jour, article, quantite))
            if rang == 0 and jour - timedelta(days=1) != PHOTO_ERP_MANQUANTE:
                photo.append((emplacement, jour - timedelta(days=1), article, quantite))

    # --- un doublon DIVERGENT, et du bruit d'un autre emplacement --------------
    if articles and nb_jours > 6:
        cible, jour = articles[0], ouvres[nb_jours // 2] - timedelta(days=1)
        valeur = next((q for e, j, a, q in photo if a == cible and j == jour), None)
        if valeur is not None:
            photo.append((emplacement, jour, cible, max(_ZERO, valeur - 3)))
        photo.append(("B01PRODUCTION", ouvres[-1] - timedelta(days=1), cible, Decimal(9999)))

    return releve, photo


def build_dataset_hambach(
    dim_article: Sequence[Ligne],
    *,
    seed: int,
    fin: date,
    maintenant: datetime,
) -> dict[str, list[Ligne]]:
    """Tables de démonstration du module, à partir du référentiel article du jeu.

    :param dim_article: lignes de ``dim_article`` (ordre de ``lakebase_schema``).
    """
    # Colonnes lues : item_id (0), item_name (1), categorie (3), programme (6),
    # std_cost_price (9), std_unit (10).
    articles = {
        ligne[0]: Article(
            item_name=ligne[1], categorie=ligne[3], programme=ligne[6],
            unite=ligne[10], cout_standard=ligne[9],
        )
        for ligne in dim_article
    }
    suivis = sorted(item_id for item_id in articles if item_id.startswith("CMP-"))
    suivis += sorted(item_id for item_id in articles if "-STA-" in item_id)[:30]
    releve, photo = generer_sources(suivis, seed=seed, fin=fin)
    return rapprocher(
        releve=releve, photo=photo, articles=articles,
        aujourdhui=fin, maintenant=maintenant,
    )
