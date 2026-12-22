"""Lecture des tables du module dans Lakebase.

Toutes les agrégations sont faites ici, en SQL, à partir de la table de faits :
le navigateur ne reçoit jamais l'historique entier. C'est ce qui permet aux
filtres de l'écran (période, catégorie, programme, recherche) de s'appliquer
aussi aux indicateurs et aux courbes, et à l'historique de grossir sans que la
page ralentisse.

Les indicateurs ne portent que sur les articles connus de la base article
(``dans_referentiel``) : c'est le périmètre de la micro-application que ce
module remplace. Les autres ne disparaissent pas pour autant — ils sont listés
par :meth:`DepotStock.qualite`.

Sécurité : toute valeur venant de l'utilisateur est liée par paramètre. Les
seuls fragments interpolés sont des expressions de tri prises dans un
dictionnaire fermé.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import date
from typing import Any

import psycopg
from psycopg.rows import dict_row

from app.server.core.errors import (
    DonneesIndisponiblesError,
    DonneesNonPublieesError,
    RequeteInvalideError,
)
from app.server.core.lakebase import LakebasePool
from app.server.hambach.modele import (
    FiltresStock,
    VueLignes,
    completer_article,
    completer_jour,
    libelles_statut,
    resumer_article,
)

LOGGER = logging.getLogger("backflush.hambach.depot")

#: Tables du module, telles que publiées par le job (``--module hambach``).
#: Recopiées plutôt qu'importées de ``src.jobs.lakebase_schema`` : Databricks
#: Apps ne déploie que le contenu de ``app/``. Un test vérifie la synchronisation.
TABLE_MAGASINS = "dim_magasin_hambach"
TABLE_FAITS = "fact_stock_hambach"
TABLE_JOURS = "dq_stock_hambach_jour"
TABLE_CONTROLES = "dq_controles_hambach"
TABLES_PUBLIEES = (TABLE_MAGASINS, TABLE_FAITS, TABLE_JOURS, TABLE_CONTROLES)

_NON_PUBLIE = (
    "Les données du module MAF / Hambach ne sont pas encore publiées. "
    "Elles le sont par le job quotidien : exécutez-le une fois "
    "(databricks bundle run backflush_pipeline), puis rechargez la page."
)

# --- Tris autorisés -------------------------------------------------------------
# Clé exposée à l'interface → expression SQL. Un tri inconnu est refusé avant
# d'atteindre la base ; rien de ce que saisit l'utilisateur n'est interpolé.
_TAUX_LIGNE = (
    "CASE WHEN f.qte_max > 0 THEN 100.0 * f.qte_commune / f.qte_max ELSE 100.0 END"
)
TRIS_LIGNES: dict[str, str] = {
    "item_id": "f.item_id",
    "item_name": "f.item_name",
    "categorie": "f.categorie",
    "programme": "f.programme",
    "qte_erp": "f.qte_erp",
    "qte_logistique": "f.qte_logistique",
    "ecart": "f.ecart",
    "ecart_abs": "abs(f.ecart)",
    "taux_quantite": _TAUX_LIGNE,
    "statut": "f.statut",
    "jours_en_ecart": "f.jours_en_ecart",
    "ecart_valorise": "abs(f.ecart_valorise)",
}

_TAUX_ARTICLE = (
    "CASE WHEN a.qte_max > 0 THEN 100.0 * a.qte_commune / a.qte_max ELSE 100.0 END"
)
TRIS_ARTICLES: dict[str, str] = {
    "item_id": "a.item_id",
    "item_name": "a.item_name",
    "categorie": "a.categorie",
    "programme": "a.programme",
    "taux_quantite": _TAUX_ARTICLE,
    "taux_jours": "100.0 * a.nb_jours_concordants / a.nb_jours",
    "nb_jours": "a.nb_jours",
    "ecart_abs_cumule": "a.ecart_abs_cumule",
    "ecart": "d.ecart",
    "ecart_abs": "abs(d.ecart)",
    "jours_en_ecart": "d.jours_en_ecart",
    "ecart_valorise": "abs(d.ecart_valorise)",
}

_CONDITION_VUE: dict[str, str] = {
    "ecarts": "f.statut <> 'CONCORDANT'",
    "tous": "TRUE",
    "ECART": "f.statut = 'ECART'",
    "ERP_SEUL": "f.statut = 'ERP_SEUL'",
    "LOGISTIQUE_SEUL": "f.statut = 'LOGISTIQUE_SEUL'",
    "CONCORDANT": "f.statut = 'CONCORDANT'",
}

_COLONNES_LIGNE = f"""
    f.stock_date, f.item_id, f.item_name, f.categorie, f.programme, f.unite,
    f.qte_erp, f.qte_logistique, f.ecart, f.statut, f.statut_veille,
    f.jours_en_ecart, f.cout_standard, f.ecart_valorise,
    f.qte_commune, f.qte_max,
    {_TAUX_LIGNE} AS taux_quantite
"""

_AGREGAT_JOUR = f"""
    SELECT
        f.stock_date,
        count(*)                                                AS nb_articles,
        count(*) FILTER (WHERE f.statut = 'CONCORDANT')         AS nb_concordants,
        count(*) FILTER (WHERE f.statut = 'ECART')              AS nb_ecart_quantite,
        count(*) FILTER (WHERE f.statut = 'ERP_SEUL')           AS nb_erp_seul,
        count(*) FILTER (WHERE f.statut = 'LOGISTIQUE_SEUL')    AS nb_logistique_seul,
        coalesce(sum(f.qte_erp), 0)                             AS qte_erp,
        coalesce(sum(f.qte_logistique), 0)                      AS qte_logistique,
        sum(f.ecart)                                            AS ecart_net,
        sum(abs(f.ecart))                                       AS ecart_abs,
        sum(f.qte_commune)                                      AS qte_commune,
        sum(f.qte_max)                                          AS qte_max,
        coalesce(sum(f.ecart_valorise), 0)                      AS ecart_net_valorise,
        coalesce(sum(abs(f.ecart_valorise)), 0)                 AS ecart_abs_valorise,
        coalesce(sum(f.qte_erp * f.cout_standard), 0)           AS valeur_erp,
        coalesce(sum(f.qte_logistique * f.cout_standard), 0)    AS valeur_logistique,
        count(*) FILTER (
            WHERE f.statut <> 'CONCORDANT' AND f.cout_standard IS NULL
        )                                                       AS nb_ecarts_non_valorises,
        count(*) FILTER (
            WHERE f.statut <> 'CONCORDANT' AND f.jours_en_ecart = 1
        )                                                       AS nb_nouveaux_ecarts,
        count(*) FILTER (
            WHERE f.statut = 'CONCORDANT'
              AND f.statut_veille IS NOT NULL AND f.statut_veille <> 'CONCORDANT'
        )                                                       AS nb_ecarts_resolus,
        -- Absente de la table de couverture (jeu ancien, table non rafraîchie),
        -- la photo est supposée présente : mieux vaut ne rien signaler que
        -- signaler à tort.
        coalesce(bool_and(j.photo_erp), TRUE)                   AS photo_erp
    FROM {TABLE_FAITS} AS f
    LEFT JOIN {TABLE_JOURS} AS j
           ON j.magasin = f.magasin AND j.stock_date = f.stock_date
    WHERE {{predicat}}
    GROUP BY f.stock_date
    ORDER BY f.stock_date
"""


def _echapper_like(terme: str) -> str:
    """Neutralise ``%``, ``_`` et ``\\`` pour qu'ils soient cherchés littéralement."""
    return terme.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def construire_predicat(filtres: FiltresStock) -> tuple[str, dict[str, Any]]:
    """Clause ``WHERE`` (alias ``f``) et ses paramètres liés."""
    conditions = ["f.magasin = %(magasin)s", "f.dans_referentiel"]
    params: dict[str, Any] = {"magasin": filtres.magasin}
    if filtres.date_debut:
        conditions.append("f.stock_date >= %(date_debut)s")
        params["date_debut"] = filtres.date_debut
    if filtres.date_fin:
        conditions.append("f.stock_date <= %(date_fin)s")
        params["date_fin"] = filtres.date_fin
    if filtres.categories:
        conditions.append("f.categorie = ANY(%(categories)s)")
        params["categories"] = filtres.categories
    if filtres.programmes:
        conditions.append("f.programme = ANY(%(programmes)s)")
        params["programmes"] = filtres.programmes
    recherche = (filtres.recherche or "").strip()
    if recherche:
        conditions.append(
            "(f.item_id ILIKE %(recherche)s OR coalesce(f.item_name, '') ILIKE %(recherche)s)"
        )
        params["recherche"] = f"%{_echapper_like(recherche)}%"
    return " AND ".join(conditions), params


def _ordre(tris: dict[str, str], tri: str, sens: str, *, defaut: str, departage: str) -> str:
    """Clause ``ORDER BY`` validée, suivie d'un départage qui rend l'ordre stable.

    Sans départage, deux lignes de même valeur peuvent changer de page entre
    deux appels : la pagination montrerait une ligne deux fois et en perdrait
    une autre.
    """
    cle = tri or defaut
    if cle not in tris:
        raise RequeteInvalideError(
            f"Tri inconnu : « {cle} ». Colonnes triables : {', '.join(sorted(tris))}."
        )
    direction = "ASC" if sens == "asc" else "DESC"
    return f"{tris[cle]} {direction} NULLS LAST, {departage}"


_DEPARTAGE_LIGNES = "f.item_id ASC"
# À concordance égale, le plus gros écart cumulé d'abord : c'est l'article sur
# lequel une correction rapporte le plus.
_DEPARTAGE_ARTICLES = "a.ecart_abs_cumule DESC, a.item_id ASC"


class DepotStock:
    """Façade de lecture du module MAF / Hambach."""

    def __init__(self, pool: LakebasePool) -> None:
        self._pool = pool

    # -- Primitives ----------------------------------------------------------
    def _fetch(self, sql: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        try:
            with self._pool.connection() as conn, conn.cursor(row_factory=dict_row) as cur:
                cur.execute(sql, params)
                return cur.fetchall()
        except DonneesIndisponiblesError as exc:
            raise _traduire(exc) from exc

    def _flux(
        self, sql: str, params: dict[str, Any], taille_lot: int = 5_000
    ) -> Iterator[dict[str, Any]]:
        """Curseur serveur : l'export ne charge jamais tout en mémoire."""
        try:
            with (
                self._pool.connection() as conn,
                conn.cursor(name="export_hambach", row_factory=dict_row) as cur,
            ):
                cur.itersize = taille_lot
                cur.execute(sql, params)
                yield from cur
        except DonneesIndisponiblesError as exc:
            raise _traduire(exc) from exc

    # -- Périmètre -----------------------------------------------------------
    def magasins(self) -> list[dict[str, Any]]:
        return self._fetch(
            f"SELECT magasin, magasin_libelle, logisticien, emplacement_erp, date_debut "
            f"FROM {TABLE_MAGASINS} ORDER BY ordre, magasin",
            {},
        )

    def logisticien(self, magasin: str) -> str:
        """Nom affiché de la source du relevé, pour les libellés et les exports."""
        lignes = self._fetch(
            f"SELECT logisticien FROM {TABLE_MAGASINS} WHERE magasin = %(magasin)s",
            {"magasin": magasin},
        )
        return (lignes[0]["logisticien"] if lignes else None) or "Logisticien"

    def perimetre(self) -> dict[str, Any]:
        """Ce que l'écran doit savoir avant toute sélection.

        Magasins et leurs bornes, valeurs de filtre, fraîcheur de l'ingestion et
        nombre de points de vigilance : de quoi construire l'en-tête et la
        barre de filtres en un seul appel.
        """
        bornes = {
            ligne["magasin"]: ligne
            for ligne in self._fetch(
                f"""
                SELECT magasin,
                       min(stock_date)              AS date_min,
                       max(stock_date)              AS date_max,
                       count(DISTINCT stock_date)   AS nb_jours,
                       count(DISTINCT item_id)      AS nb_articles,
                       array_agg(DISTINCT categorie ORDER BY categorie) AS categories,
                       array_agg(DISTINCT programme ORDER BY programme) AS programmes
                FROM {TABLE_FAITS}
                WHERE dans_referentiel
                GROUP BY magasin
                """,
                {},
            )
        }
        magasins = []
        for magasin in self.magasins():
            borne = bornes.get(magasin["magasin"], {})
            magasins.append({
                **magasin,
                "libelles_statut": libelles_statut(magasin["logisticien"] or "Logisticien"),
                "date_min": borne.get("date_min"),
                "date_max": borne.get("date_max"),
                "nb_jours": borne.get("nb_jours", 0),
                "nb_articles": borne.get("nb_articles", 0),
                "categories": borne.get("categories") or [],
                "programmes": borne.get("programmes") or [],
            })

        ingestion = self._fetch(
            "SELECT table_name, ended_at, status FROM meta_ingestion "
            "WHERE table_name = ANY(%(tables)s)",
            {"tables": list(TABLES_PUBLIEES)},
        )
        vigilance = self._fetch(
            f"SELECT count(*) AS nb FROM {TABLE_CONTROLES} "
            f"WHERE en_anomalie AND severite IN ('ERREUR', 'ALERTE')",
            {},
        )
        return {
            "magasins": magasins,
            "derniere_ingestion": max(
                (ligne["ended_at"] for ligne in ingestion if ligne["ended_at"]), default=None
            ),
            "ingestion_en_echec": sorted(
                ligne["table_name"] for ligne in ingestion if ligne["status"] != "SUCCES"
            ),
            "nb_points_vigilance": vigilance[0]["nb"] if vigilance else 0,
        }

    # -- Par jour ------------------------------------------------------------
    def serie_journaliere(self, filtres: FiltresStock) -> list[dict[str, Any]]:
        """Une ligne par jour de stock : volumes, statuts, taux, valorisation."""
        predicat, params = construire_predicat(filtres)
        lignes = self._fetch(_AGREGAT_JOUR.format(predicat=predicat), params)
        return [completer_jour(ligne) for ligne in lignes]

    def lignes_jour(
        self,
        filtres: FiltresStock,
        jour: date,
        *,
        vue: VueLignes = "ecarts",
        tri: str = "",
        sens: str = "desc",
        page: int = 1,
        taille: int = 100,
    ) -> dict[str, Any]:
        """Articles d'un jour, filtrés, triés et paginés côté serveur."""
        predicat, params = construire_predicat(filtres)
        condition = f"{predicat} AND f.stock_date = %(jour)s AND {_CONDITION_VUE[vue]}"
        params = {**params, "jour": jour, "limite": taille, "decalage": (page - 1) * taille}
        ordre = _ordre(
            TRIS_LIGNES, tri, sens, defaut="ecart_abs", departage=_DEPARTAGE_LIGNES
        )

        total = self._fetch(
            f"SELECT count(*) AS nb FROM {TABLE_FAITS} AS f WHERE {condition}", params
        )[0]["nb"]
        lignes = self._fetch(
            f"SELECT {_COLONNES_LIGNE} FROM {TABLE_FAITS} AS f WHERE {condition} "
            f"ORDER BY {ordre} LIMIT %(limite)s OFFSET %(decalage)s",
            params,
        )
        return {"total": total, "page": page, "taille": taille, "lignes": lignes}

    def flux_lignes(
        self,
        filtres: FiltresStock,
        *,
        jour: date | None = None,
        vue: VueLignes = "tous",
        tri: str = "",
        sens: str = "desc",
        limite: int,
    ) -> Iterator[dict[str, Any]]:
        """Lignes jour × article pour l'export ; un seul jour, ou toute la période."""
        predicat, params = construire_predicat(filtres)
        condition = f"{predicat} AND {_CONDITION_VUE[vue]}"
        if jour is not None:
            condition += " AND f.stock_date = %(jour)s"
            params["jour"] = jour
            ordre = _ordre(
                TRIS_LIGNES, tri, sens, defaut="ecart_abs", departage=_DEPARTAGE_LIGNES
            )
        else:
            ordre = "f.stock_date ASC, f.item_id ASC"
        libelles = libelles_statut(self.logisticien(filtres.magasin))
        for ligne in self._flux(
            f"SELECT {_COLONNES_LIGNE} FROM {TABLE_FAITS} AS f WHERE {condition} "
            f"ORDER BY {ordre} LIMIT %(limite)s",
            {**params, "limite": limite},
        ):
            ligne["statut_libelle"] = libelles.get(ligne["statut"], ligne["statut"])
            yield ligne

    # -- Par article ---------------------------------------------------------
    def _requete_articles(self, predicat: str, *, en_ecart: bool) -> str:
        """Synthèse par article, et sa situation au dernier jour de la sélection.

        Le « dernier jour » est celui de la sélection entière, pas celui de
        l'article : un article sorti du magasin il y a un mois n'a pas de
        situation courante, et ses colonnes « dernier jour » restent vides.
        """
        return f"""
            WITH dernier AS (
                SELECT max(f.stock_date) AS jour FROM {TABLE_FAITS} AS f WHERE {predicat}
            ),
            agregat AS (
                SELECT
                    f.item_id,
                    max(f.item_name)   AS item_name,
                    max(f.categorie)   AS categorie,
                    max(f.programme)   AS programme,
                    max(f.unite)       AS unite,
                    count(*)                                        AS nb_jours,
                    count(*) FILTER (WHERE f.statut = 'CONCORDANT') AS nb_jours_concordants,
                    sum(f.qte_commune)                              AS qte_commune,
                    sum(f.qte_max)                                  AS qte_max,
                    sum(abs(f.ecart))                               AS ecart_abs_cumule
                FROM {TABLE_FAITS} AS f
                WHERE {predicat}
                GROUP BY f.item_id
            )
            SELECT
                a.*,
                d.qte_erp, d.qte_logistique, d.ecart, d.statut,
                coalesce(d.jours_en_ecart, 0) AS jours_en_ecart,
                d.ecart_valorise
            FROM agregat AS a
            LEFT JOIN {TABLE_FAITS} AS d
                   ON d.magasin = %(magasin)s
                  AND d.item_id = a.item_id
                  AND d.stock_date = (SELECT jour FROM dernier)
            WHERE {"d.statut IS NOT NULL AND d.statut <> 'CONCORDANT'" if en_ecart else "TRUE"}
        """

    def synthese_articles(
        self,
        filtres: FiltresStock,
        *,
        en_ecart: bool = False,
        tri: str = "",
        sens: str = "asc",
        page: int = 1,
        taille: int = 100,
    ) -> dict[str, Any]:
        """Concordance par article sur la période, la moins bonne d'abord."""
        predicat, params = construire_predicat(filtres)
        requete = self._requete_articles(predicat, en_ecart=en_ecart)
        ordre = _ordre(
            TRIS_ARTICLES, tri, sens, defaut="taux_quantite", departage=_DEPARTAGE_ARTICLES
        )
        total = self._fetch(f"SELECT count(*) AS nb FROM ({requete}) AS t", params)[0]["nb"]
        lignes = self._fetch(
            f"{requete} ORDER BY {ordre} LIMIT %(limite)s OFFSET %(decalage)s",
            {**params, "limite": taille, "decalage": (page - 1) * taille},
        )
        return {
            "total": total, "page": page, "taille": taille,
            "lignes": [completer_article(ligne) for ligne in lignes],
        }

    def flux_articles(
        self, filtres: FiltresStock, *, en_ecart: bool = False,
        tri: str = "", sens: str = "asc", limite: int,
    ) -> Iterator[dict[str, Any]]:
        predicat, params = construire_predicat(filtres)
        ordre = _ordre(
            TRIS_ARTICLES, tri, sens, defaut="taux_quantite", departage=_DEPARTAGE_ARTICLES
        )
        libelles = libelles_statut(self.logisticien(filtres.magasin))
        for ligne in self._flux(
            f"{self._requete_articles(predicat, en_ecart=en_ecart)} "
            f"ORDER BY {ordre} LIMIT %(limite)s",
            {**params, "limite": limite},
        ):
            complete = completer_article(ligne)
            complete["statut_libelle"] = libelles.get(ligne["statut"], "") if ligne["statut"] else ""
            yield complete

    def fiche_article(self, filtres: FiltresStock, item_id: str) -> dict[str, Any] | None:
        """Historique jour par jour d'un article et sa synthèse sur la période."""
        predicat, params = construire_predicat(filtres.sans_criteres_article())
        historique = self._fetch(
            f"SELECT {_COLONNES_LIGNE} FROM {TABLE_FAITS} AS f "
            f"WHERE {predicat} AND f.item_id = %(item_id)s ORDER BY f.stock_date",
            {**params, "item_id": item_id},
        )
        if not historique:
            return None
        dernier = historique[-1]
        return {
            "article": {
                cle: dernier[cle]
                for cle in ("item_id", "item_name", "categorie", "programme", "unite",
                            "cout_standard")
            },
            "resume": resumer_article(historique),
            "historique": historique,
        }

    # -- Qualité des données ---------------------------------------------------
    def qualite(self, magasin: str) -> dict[str, Any]:
        """Contrôles du module, couverture jour par jour, articles hors référentiel."""
        controles = self._fetch(
            f"SELECT controle, severite, domaine, valeur, seuil, en_anomalie, message, loaded_at "
            f"FROM {TABLE_CONTROLES} ORDER BY "
            f"CASE severite WHEN 'ERREUR' THEN 0 WHEN 'ALERTE' THEN 1 ELSE 2 END, controle",
            {},
        )
        jours = self._fetch(
            f"SELECT stock_date, jour_ouvre, releve_logistique, photo_erp, "
            f"nb_articles_logistique, nb_articles_erp, nb_hors_referentiel, "
            f"nb_doublons_erp, nb_doublons_erp_divergents "
            f"FROM {TABLE_JOURS} WHERE magasin = %(magasin)s ORDER BY stock_date",
            {"magasin": magasin},
        )
        hors_referentiel = self._fetch(
            f"""
            WITH suivi AS (
                SELECT item_id,
                       count(*)        AS nb_jours,
                       min(stock_date) AS premier_jour,
                       max(stock_date) AS dernier_jour
                FROM {TABLE_FAITS}
                WHERE magasin = %(magasin)s AND NOT dans_referentiel
                GROUP BY item_id
            )
            SELECT s.item_id, s.nb_jours, s.premier_jour, s.dernier_jour,
                   f.qte_erp, f.qte_logistique, f.statut
            FROM suivi AS s
            JOIN {TABLE_FAITS} AS f
              ON f.magasin = %(magasin)s AND f.item_id = s.item_id
             AND f.stock_date = s.dernier_jour
            ORDER BY s.dernier_jour DESC, s.item_id
            LIMIT 500
            """,
            {"magasin": magasin},
        )
        return {"controles": controles, "jours": jours, "hors_referentiel": hors_referentiel}


def _traduire(exc: DonneesIndisponiblesError) -> DonneesIndisponiblesError:
    """Distingue « table pas encore publiée » d'une vraie panne de base.

    Au premier déploiement du module, ses tables n'existent pas tant que le job
    n'a pas tourné. Répondre « données momentanément indisponibles » inviterait
    à attendre ; le bon message dit quoi faire.
    """
    if isinstance(exc.__cause__, psycopg.errors.UndefinedTable):
        LOGGER.warning("Tables du module MAF / Hambach absentes : job jamais exécuté ?")
        return DonneesNonPublieesError(_NON_PUBLIE)
    return exc
