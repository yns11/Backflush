"""Rapprochement du bordereau et des factures : tout le raisonnement du module.

Fonctions pures — des transcriptions en entrée, une proposition et des
contrôles en sortie, ni base ni réseau. C'est ici, et nulle part ailleurs, que
se décident les quantités portées sur un document douanier ; chaque règle y est
donc écrite, commentée et testée.

Trois étapes :

1. :func:`consolider_bl` — fusionne les blocs d'un même article et ne somme que
   la colonne « Quantité/UC » ;
2. :func:`consolider_factures` — additionne les lignes de facture par article ;
3. :func:`rapprocher` — confronte les deux, propose le transport et dresse la
   liste des incohérences.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from app.server.douane.modeles import (
    ArticleBL,
    ArticleFacture,
    BlocBL,
    Controle,
    EmballagePropose,
    ExtractionBL,
    ExtractionFacture,
    LigneFacture,
    LigneProposee,
    Niveau,
    Proposition,
    Rapprochement,
)
from app.server.douane.parametres import ParametresDouane

#: Écart en deçà duquel deux quantités sont tenues pour égales.
_EPSILON = 1e-6
#: Écart toléré sur un montant : un centime, plus l'arrondi d'affichage.
_TOLERANCE_MONTANT = 0.011
#: Au-delà, une énumération devient illisible dans un message.
_MAX_CITES = 6

_ORDRE_NIVEAUX: dict[Niveau, int] = {"anomalie": 0, "avertissement": 1, "information": 2}


# ---------------------------------------------------------------------------
# Clés de comparaison
# ---------------------------------------------------------------------------
def cle(valeur: str | None) -> str:
    """Forme de comparaison d'un identifiant : lettres et chiffres, en majuscules.

    « mass-00050668 », « MASS 00050668 » et « Mass-00050668 » désignent le même
    article ; un espace ou un tiret lu en trop ne doit pas en faire deux.
    """
    return "".join(caractere for caractere in (valeur or "").upper() if caractere.isalnum())


def cle_document(valeur: str | None) -> str:
    """Comme :func:`cle`, zéros de tête en moins.

    Le bordereau s'appelle « 0000001152 » sur lui-même et parfois « 1152 » sur
    la facture qui le cite : c'est le même document.
    """
    return cle(valeur).lstrip("0")


def _nombre(valeur: float) -> str:
    """Un nombre comme on l'écrit en français : « 112 », « 15 657,6 »."""
    if abs(valeur - round(valeur)) < _EPSILON:
        texte = f"{round(valeur):,}"
    else:
        texte = f"{valeur:,.3f}".rstrip("0").rstrip(".")
    return texte.replace(",", "\u202f").replace(".", ",")


def _citer(valeurs: Iterable[str]) -> str:
    """Énumération bornée : au-delà de six, « … et 12 autres »."""
    liste = list(dict.fromkeys(valeurs))
    if len(liste) <= _MAX_CITES:
        return ", ".join(liste)
    return f"{', '.join(liste[:_MAX_CITES])} … et {len(liste) - _MAX_CITES} autres"


def _nom_article(numero_article: str | None, reference_client: str | None) -> str:
    """Désigne un article dans un message, par ce qu'on en connaît."""
    if reference_client and numero_article:
        return f"{reference_client} ({numero_article})"
    return reference_client or numero_article or "sans référence"


def _distincts(valeurs: Iterable[str | None]) -> list[str]:
    """Valeurs non vides, sans doublon (à la clé près), dans l'ordre de lecture."""
    vues: dict[str, str] = {}
    for valeur in valeurs:
        if valeur and (identifiant := cle(valeur)) and identifiant not in vues:
            vues[identifiant] = valeur
    return list(vues.values())


# ---------------------------------------------------------------------------
# Bordereau
# ---------------------------------------------------------------------------
@dataclass
class _CumulBL:
    """Un article du bordereau en cours de reconstitution."""

    numero_article: str | None = None
    reference_client: str | None = None
    designation: str | None = None
    commande: str | None = None
    unite: str | None = None
    type_courant: str | None = None
    expedie: list[float] = field(default_factory=list)
    nombre_uc_annonce: list[int] = field(default_factory=list)
    pages: list[int] = field(default_factory=list)
    ordres: list[str | None] = field(default_factory=list)
    quantite: float = 0.0
    #: Clé d'UC → type d'UC. Sert au dédoublonnage et au décompte.
    uc: dict[str, str] = field(default_factory=dict)
    #: Unités sans numéro, par type : impossibles à dédoublonner.
    uc_anonymes: dict[str, int] = field(default_factory=dict)
    um: set[str] = field(default_factory=set)
    doublons: list[str] = field(default_factory=list)
    illisibles: list[str] = field(default_factory=list)

    def correspond(self, bloc: BlocBL) -> bool:
        """Vrai si le bloc porte le numéro d'article ou la référence de cet article."""
        return bool(
            (cle(bloc.numero_article) and cle(bloc.numero_article) == cle(self.numero_article))
            or (
                cle(bloc.reference_client)
                and cle(bloc.reference_client) == cle(self.reference_client)
            )
        )

    def absorber(self, bloc: BlocBL) -> None:
        """Ajoute un bloc à l'article : l'en-tête complète, les unités s'additionnent.

        L'en-tête répété d'une page à l'autre n'ajoute **aucune** quantité : la
        colonne « Expédié » est seulement mémorisée, pour être confrontée à la
        somme des unités. C'est tout l'objet du module de ne pas la sommer.
        """
        self.numero_article = self.numero_article or bloc.numero_article
        self.reference_client = self.reference_client or bloc.reference_client
        self.designation = self.designation or bloc.designation
        self.commande = self.commande or bloc.commande
        self.unite = self.unite or bloc.unite
        # Un bloc de suite, sans en-tête, hérite du type d'UC du bloc précédent.
        self.type_courant = bloc.type_uc or self.type_courant
        if bloc.expedie is not None and bloc.expedie not in self.expedie:
            self.expedie.append(bloc.expedie)
        if bloc.nombre_uc is not None and bloc.nombre_uc not in self.nombre_uc_annonce:
            self.nombre_uc_annonce.append(bloc.nombre_uc)
        if bloc.page is not None and bloc.page not in self.pages:
            self.pages.append(bloc.page)

        type_uc = self.type_courant or ""
        for unite in bloc.unites:
            identifiant = cle(unite.numero_uc)
            if identifiant:
                if identifiant in self.uc:
                    # Même UC relue : elle ne compte qu'une fois.
                    self.doublons.append(unite.numero_uc or identifiant)
                    continue
                self.uc[identifiant] = type_uc
            else:
                self.uc_anonymes[type_uc] = self.uc_anonymes.get(type_uc, 0) + 1
            if unite.quantite is None:
                self.illisibles.append(unite.numero_uc or f"page {bloc.page or '?'}")
            else:
                self.quantite += unite.quantite
            self.ordres.append(unite.numero_ordre)
            if manutention := cle(unite.numero_um) or identifiant:
                self.um.add(manutention)

    def uc_par_type(self) -> dict[str, int]:
        decompte: dict[str, int] = {}
        for type_uc in self.uc.values():
            decompte[type_uc] = decompte.get(type_uc, 0) + 1
        for type_uc, nombre in self.uc_anonymes.items():
            decompte[type_uc] = decompte.get(type_uc, 0) + nombre
        return decompte

    def article(self) -> ArticleBL:
        par_type = self.uc_par_type()
        return ArticleBL(
            numero_article=self.numero_article,
            reference_client=self.reference_client,
            designation=self.designation,
            commande=self.commande,
            unite=self.unite,
            types_uc=[type_uc for type_uc in par_type if type_uc],
            quantite=self.quantite,
            uc_par_type=par_type,
            nombre_uc=sum(par_type.values()),
            expedie_annonce=self.expedie,
            nombre_uc_annonce=self.nombre_uc_annonce,
            numeros_ordre=_distincts(self.ordres),
            pages=sorted(self.pages),
        )


def _cumuler_bl(bl: ExtractionBL) -> list[_CumulBL]:
    cumuls: list[_CumulBL] = []
    courant: _CumulBL | None = None
    for bloc in bl.blocs:
        if cle(bloc.numero_article) or cle(bloc.reference_client):
            # En-tête présent : même article qu'un bloc déjà vu, ou nouvel article.
            # La recherche porte sur tous les articles, pas seulement le
            # précédent : rien n'interdit à l'ERP d'y revenir plus loin.
            courant = next((c for c in cumuls if c.correspond(bloc)), None)
            if courant is None:
                courant = _CumulBL()
                cumuls.append(courant)
        elif courant is None:
            # Des unités avant tout en-tête : on les garde, sous un article
            # anonyme, plutôt que de perdre une quantité en silence.
            courant = _CumulBL()
            cumuls.append(courant)
        courant.absorber(bloc)
    return cumuls


def consolider_bl(bl: ExtractionBL) -> tuple[list[ArticleBL], list[Controle]]:
    """Articles du bordereau, et contrôles de sa cohérence interne."""
    cumuls = _cumuler_bl(bl)
    fichier = [bl.lecture.nom_fichier] if bl.lecture else []
    controles: list[Controle] = []

    for cumul in cumuls:
        nom = _nom_article(cumul.numero_article, cumul.reference_client)
        if not cumul.numero_article and not cumul.reference_client:
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="bl_article_sans_reference",
                    titre="Unités sans article sur le bordereau",
                    detail=(
                        f"{sum(cumul.uc_par_type().values())} unité(s) de conditionnement "
                        f"({_nombre(cumul.quantite)} pièces) n'ont pu être rattachées à aucun "
                        "article. Saisissez la référence dans la ligne proposée."
                    ),
                    documents=fichier,
                )
            )
        if cumul.illisibles:
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="bl_quantite_illisible",
                    titre=f"Quantité illisible — article {nom}",
                    detail=(
                        f"La quantité de {len(cumul.illisibles)} unité(s) n'a pas pu être lue "
                        f"({_citer(cumul.illisibles)}) : elle n'est pas comptée dans le total."
                    ),
                    documents=fichier,
                )
            )
        if cumul.doublons:
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="bl_uc_en_double",
                    titre=f"Unités lues deux fois — article {nom}",
                    detail=(
                        f"{len(cumul.doublons)} numéro(s) d'UC apparaissent plusieurs fois "
                        f"({_citer(cumul.doublons)}). Chacun n'a été compté qu'une fois."
                    ),
                    documents=fichier,
                )
            )
        if len(cumul.expedie) > 1:
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="bl_expedie_variable",
                    titre=f"Quantité « Expédié » variable — article {nom}",
                    detail=(
                        "La colonne « Expédié » ne porte pas la même valeur d'une page à "
                        f"l'autre ({', '.join(_nombre(v) for v in cumul.expedie)})."
                    ),
                    documents=fichier,
                )
            )
        if cumul.expedie and all(abs(v - cumul.quantite) > _EPSILON for v in cumul.expedie):
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="bl_somme_expedie",
                    titre=f"Total du bordereau incohérent — article {nom}",
                    detail=(
                        f"La somme de la colonne « Quantité/UC » donne {_nombre(cumul.quantite)}, "
                        f"mais la colonne « Expédié » annonce "
                        f"{' ou '.join(_nombre(v) for v in cumul.expedie)}. La proposition "
                        "retient la somme des unités : vérifiez-la sur le bordereau."
                    ),
                    documents=fichier,
                )
            )
        nombre_uc = sum(cumul.uc_par_type().values())
        annonces = cumul.nombre_uc_annonce
        if annonces and nombre_uc not in annonces and nombre_uc != sum(annonces):
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="bl_nombre_uc",
                    titre=f"Nombre d'UC incohérent — article {nom}",
                    detail=(
                        f"{nombre_uc} unité(s) de conditionnement sont listées, pour "
                        f"{' ou '.join(str(v) for v in annonces)} annoncée(s) dans la colonne "
                        "« Nombre »."
                    ),
                    documents=fichier,
                )
            )

    if bl.nombre_total_um is not None:
        manutentions = set().union(*(cumul.um for cumul in cumuls)) if cumuls else set()
        anonymes = sum(sum(cumul.uc_anonymes.values()) for cumul in cumuls)
        comptees = len(manutentions) + anonymes
        if comptees != bl.nombre_total_um:
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="bl_total_um",
                    titre="Nombre total d'UM incohérent",
                    detail=(
                        f"Le pied du bordereau annonce {bl.nombre_total_um} unité(s) de "
                        f"manutention ; {comptees} sont listées dans le document."
                    ),
                    documents=fichier,
                )
            )

    return [cumul.article() for cumul in cumuls], controles


# ---------------------------------------------------------------------------
# Factures
# ---------------------------------------------------------------------------
def _lignes_completes(facture: ExtractionFacture) -> list[LigneFacture]:
    """Lignes d'une facture, fragments de suite de page rattachés à leur ligne."""
    lignes: list[LigneFacture] = []
    for ligne in facture.lignes:
        fragment = (
            ligne.numero_ligne is None
            and ligne.quantite is None
            and ligne.montant is None
            and not ligne.numero_article
        )
        if fragment:
            if lignes and ligne.numeros_ordre:
                precedente = lignes[-1]
                lignes[-1] = precedente.model_copy(
                    update={"numeros_ordre": [*precedente.numeros_ordre, *ligne.numeros_ordre]}
                )
            continue
        lignes.append(ligne)
    return lignes


def _nom_facture(facture: ExtractionFacture) -> str:
    if facture.numero_facture:
        return facture.numero_facture
    return f"« {facture.lecture.nom_fichier} »" if facture.lecture else "sans numéro"


def _fichier(facture: ExtractionFacture) -> list[str]:
    return [facture.lecture.nom_fichier] if facture.lecture else []


def consolider_factures(
    factures: Sequence[ExtractionFacture],
) -> tuple[list[ArticleFacture], list[Controle]]:
    """Articles facturés, toutes factures confondues, et contrôles propres aux factures."""
    controles: list[Controle] = []
    articles: list[ArticleFacture] = []
    numeros_vus: dict[str, ExtractionFacture] = {}

    for facture in factures:
        nom = _nom_facture(facture)
        if not facture.numero_facture:
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="facture_numero_absent",
                    titre="Numéro de facture introuvable",
                    detail=f"Aucun numéro n'a pu être lu sur la facture {nom}.",
                    documents=_fichier(facture),
                )
            )
        elif (identifiant := cle_document(facture.numero_facture)) in numeros_vus:
            # Une facture chargée deux fois doublerait les quantités facturées :
            # la seconde est écartée du calcul, et l'anomalie le dit.
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="facture_en_double",
                    titre=f"Facture {nom} chargée deux fois",
                    detail=(
                        "Deux fichiers portent le même numéro de facture. Le second est "
                        "ignoré dans les calculs : retirez-le."
                    ),
                    documents=[*_fichier(numeros_vus[identifiant]), *_fichier(facture)],
                )
            )
            continue
        else:
            numeros_vus[identifiant] = facture

        lignes = _lignes_completes(facture)
        if not lignes:
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="facture_sans_ligne",
                    titre=f"Facture {nom} sans ligne",
                    detail="Aucune ligne d'article n'a été lue sur cette facture.",
                    documents=_fichier(facture),
                )
            )

        somme = 0.0
        somme_fiable = True
        for ligne in lignes:
            if ligne.montant is None:
                somme_fiable = False
            else:
                somme += ligne.montant
            if (
                ligne.quantite is not None
                and ligne.prix_unitaire is not None
                and ligne.montant is not None
                and abs(ligne.quantite * ligne.prix_unitaire - ligne.montant) > _TOLERANCE_MONTANT
            ):
                controles.append(
                    Controle(
                        niveau="avertissement",
                        code="facture_calcul_ligne",
                        titre=f"Montant de ligne incohérent — facture {nom}",
                        detail=(
                            f"Ligne {ligne.numero_ligne or '?'} : {_nombre(ligne.quantite)} × "
                            f"{_nombre(ligne.prix_unitaire)} ne donne pas "
                            f"{_nombre(ligne.montant)}. Une valeur a peut-être été mal lue."
                        ),
                        documents=_fichier(facture),
                    )
                )
            _ajouter_ligne(articles, ligne, facture)

        if (
            lignes
            and somme_fiable
            and facture.total_ht is not None
            and abs(somme - facture.total_ht) > _TOLERANCE_MONTANT
        ):
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="facture_calcul_total",
                    titre=f"Total incohérent — facture {nom}",
                    detail=(
                        f"La somme des lignes donne {_nombre(somme)}, le total hors taxes "
                        f"imprimé {_nombre(facture.total_ht)}. Une ligne a peut-être été omise."
                    ),
                    documents=_fichier(facture),
                )
            )

    return articles, controles


def _ajouter_ligne(
    articles: list[ArticleFacture], ligne: LigneFacture, facture: ExtractionFacture
) -> None:
    """Ajoute une ligne de facture à l'article qu'elle concerne, créé au besoin."""
    article = next(
        (
            a
            for a in articles
            if (cle(ligne.numero_article) and cle(ligne.numero_article) == cle(a.numero_article))
            or (
                not cle(ligne.numero_article)
                and cle(ligne.reference_client)
                and cle(ligne.reference_client) == cle(a.reference_client)
            )
        ),
        None,
    )
    if article is None:
        article = ArticleFacture(
            numero_article=ligne.numero_article, reference_client=ligne.reference_client
        )
        articles.append(article)
    article.reference_client = article.reference_client or ligne.reference_client
    article.quantite += ligne.quantite or 0.0
    article.montant += ligne.montant or 0.0
    article.factures = _distincts([*article.factures, facture.numero_facture])
    article.commandes = _distincts([*article.commandes, facture.commande_vente])
    article.nomenclatures = _distincts([*article.nomenclatures, ligne.nomenclature_douaniere])
    article.numeros_ordre = _distincts([*article.numeros_ordre, *ligne.numeros_ordre])


# ---------------------------------------------------------------------------
# Rapprochement
# ---------------------------------------------------------------------------
def rapprocher(
    bl: ExtractionBL,
    factures: Sequence[ExtractionFacture],
    parametres: ParametresDouane,
) -> Rapprochement:
    """Propose le transport et relève tout ce qui le met en doute."""
    articles_bl, controles = consolider_bl(bl)
    articles_factures, controles_factures = consolider_factures(factures)
    controles += controles_factures
    controles += _controles_documents(bl, factures)
    controles += _controles_croises(articles_bl, articles_factures, bool(factures))

    proposition = _proposer(bl, factures, articles_bl, articles_factures, parametres)
    controles += _controles_parametrage(bl, proposition, articles_factures, parametres)

    # Tri stable : la gravité d'abord, l'ordre de détection ensuite.
    controles.sort(key=lambda controle: _ORDRE_NIVEAUX[controle.niveau])
    return Rapprochement(
        proposition=proposition,
        controles=controles,
        articles_bl=articles_bl,
        articles_factures=articles_factures,
    )


def _controles_documents(
    bl: ExtractionBL, factures: Sequence[ExtractionFacture]
) -> list[Controle]:
    """Chaque fichier est-il le document attendu, et parlent-ils du même transport ?"""
    controles: list[Controle] = []
    fichier_bl = [bl.lecture.nom_fichier] if bl.lecture else []

    if bl.type_document != "bordereau_de_livraison":
        nature = "une facture" if bl.type_document == "facture" else "un autre document"
        controles.append(
            Controle(
                niveau="anomalie",
                code="bl_type_document",
                titre="Le fichier chargé comme bordereau n'en est pas un",
                detail=f"Le document a été reconnu comme {nature}. Vérifiez le fichier chargé.",
                documents=fichier_bl,
            )
        )
    if not bl.numero_bl:
        controles.append(
            Controle(
                niveau="anomalie",
                code="bl_numero_absent",
                titre="Numéro de bordereau introuvable",
                detail="Aucun numéro n'a pu être lu sur le bordereau : saisissez-le.",
                documents=fichier_bl,
            )
        )
    if not bl.blocs:
        controles.append(
            Controle(
                niveau="anomalie",
                code="bl_sans_ligne",
                titre="Aucun article lu sur le bordereau",
                detail="Le bordereau ne porte aucune ligne exploitable : saisissez les lignes.",
                documents=fichier_bl,
            )
        )
    if bl.lecture and not bl.lecture.couche_texte:
        controles.append(
            Controle(
                niveau="information",
                code="bl_image",
                titre="Bordereau lu sur image",
                detail=(
                    "Ce PDF ne contient pas de texte, seulement l'image des pages : les "
                    "chiffres ont été déchiffrés. Les sommes recoupées ci-dessous en "
                    "garantissent la cohérence, pas chaque numéro pris isolément."
                ),
                documents=fichier_bl,
            )
        )

    if not factures:
        controles.append(
            Controle(
                niveau="avertissement",
                code="aucune_facture",
                titre="Aucune facture analysée",
                detail="Les quantités du bordereau n'ont pu être recoupées avec aucune facture.",
            )
        )

    reference = cle_document(bl.numero_bl)
    for facture in factures:
        nom = _nom_facture(facture)
        if facture.type_document != "facture":
            nature = (
                "un bordereau de livraison"
                if facture.type_document == "bordereau_de_livraison"
                else "un autre document"
            )
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="facture_type_document",
                    titre="Un fichier chargé comme facture n'en est pas une",
                    detail=f"Le document {nom} a été reconnu comme {nature}.",
                    documents=_fichier(facture),
                )
            )
        cites = _distincts(ligne.bon_de_livraison for ligne in facture.lignes)
        if not cites:
            if facture.lignes:
                controles.append(
                    Controle(
                        niveau="avertissement",
                        code="facture_sans_bl",
                        titre=f"Facture {nom} sans rappel de bordereau",
                        detail=(
                            "Cette facture ne cite aucun numéro de bordereau : son "
                            "appartenance au transport n'a pas pu être vérifiée."
                        ),
                        documents=_fichier(facture),
                    )
                )
            continue
        autres = [cite for cite in cites if cle_document(cite) != reference]
        if reference and autres:
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="facture_autre_bl",
                    titre=f"Facture {nom} : autre bordereau",
                    detail=(
                        f"Cette facture se rapporte au bordereau {_citer(autres)}, alors que "
                        f"le bordereau chargé porte le numéro {bl.numero_bl}."
                    ),
                    documents=[*fichier_bl, *_fichier(facture)],
                )
            )

    for document in (bl, *factures):
        if document.lecture:
            controles.extend(
                Controle(
                    niveau="avertissement",
                    code="lecture_incertaine",
                    titre="Lecture à vérifier",
                    detail=alerte,
                    documents=[document.lecture.nom_fichier],
                )
                for alerte in document.lecture.alertes
            )
    return controles


def _facture_de(article: ArticleBL, factures: Sequence[ArticleFacture]) -> ArticleFacture | None:
    """Article facturé correspondant à un article du bordereau.

    Par numéro d'article d'abord — c'est la clé de l'ERP, la même sur les deux
    documents — et par référence du client à défaut.
    """
    if identifiant := cle(article.numero_article):
        for facture in factures:
            if cle(facture.numero_article) == identifiant:
                return facture
    if reference := cle(article.reference_client):
        for facture in factures:
            if cle(facture.reference_client) == reference:
                return facture
    return None


def _controles_croises(
    articles_bl: Sequence[ArticleBL],
    articles_factures: Sequence[ArticleFacture],
    avec_factures: bool,
) -> list[Controle]:
    """Bordereau et factures disent-ils la même chose, article par article ?"""
    if not avec_factures:
        return []
    controles: list[Controle] = []
    rapproches: set[int] = set()

    for article in articles_bl:
        nom = _nom_article(article.numero_article, article.reference_client)
        facture = _facture_de(article, articles_factures)
        if facture is None:
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="article_non_facture",
                    titre=f"Article livré mais non facturé — {nom}",
                    detail=(
                        f"Le bordereau expédie {_nombre(article.quantite)} pièce(s) de cet "
                        "article, qu'aucune facture chargée ne mentionne. Il manque "
                        "peut-être une facture."
                    ),
                )
            )
            continue
        rapproches.add(id(facture))

        if abs(article.quantite - facture.quantite) > _EPSILON:
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="quantite_differente",
                    titre=f"Quantités différentes — article {nom}",
                    detail=(
                        f"Bordereau : {_nombre(article.quantite)}. Factures "
                        f"({_citer(facture.factures) or 'sans numéro'}) : "
                        f"{_nombre(facture.quantite)}. Écart : "
                        f"{_nombre(article.quantite - facture.quantite)}."
                    ),
                )
            )
        if (
            cle(article.reference_client)
            and cle(facture.reference_client)
            and cle(article.reference_client) != cle(facture.reference_client)
        ):
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="reference_client_differente",
                    titre=f"Référence client différente — article {article.numero_article}",
                    detail=(
                        f"Le bordereau porte la référence {article.reference_client}, la "
                        f"facture {facture.reference_client}."
                    ),
                )
            )
        if (
            cle(article.commande)
            and facture.commandes
            and cle(article.commande) not in {cle(commande) for commande in facture.commandes}
        ):
            controles.append(
                Controle(
                    niveau="avertissement",
                    code="commande_differente",
                    titre=f"Commande différente — article {nom}",
                    detail=(
                        f"Le bordereau rattache cet article à la commande {article.commande}, "
                        f"les factures à {_citer(facture.commandes)}."
                    ),
                )
            )
        if facture.numeros_ordre:
            factures_ordres = {cle(ordre) for ordre in facture.numeros_ordre}
            absents = [o for o in article.numeros_ordre if cle(o) not in factures_ordres]
            if absents:
                controles.append(
                    Controle(
                        niveau="avertissement",
                        code="ordre_absent_facture",
                        titre=f"Numéros d'ordre non facturés — article {nom}",
                        detail=(
                            f"{len(absents)} numéro(s) d'ordre du bordereau ne figurent sur "
                            f"aucune facture : {_citer(absents)}."
                        ),
                    )
                )

    for facture in articles_factures:
        if id(facture) not in rapproches:
            nom = _nom_article(facture.numero_article, facture.reference_client)
            controles.append(
                Controle(
                    niveau="anomalie",
                    code="article_non_livre",
                    titre=f"Article facturé mais absent du bordereau — {nom}",
                    detail=(
                        f"Les factures ({_citer(facture.factures) or 'sans numéro'}) portent "
                        f"{_nombre(facture.quantite)} pièce(s) de cet article, que le "
                        "bordereau ne mentionne pas."
                    ),
                )
            )
    return controles


def _proposer(
    bl: ExtractionBL,
    factures: Sequence[ExtractionFacture],
    articles_bl: Sequence[ArticleBL],
    articles_factures: Sequence[ArticleFacture],
    parametres: ParametresDouane,
) -> Proposition:
    """Les champs dynamiques du transport, tels que les documents les donnent.

    Le bordereau fait foi pour les quantités — c'est lui qui décrit ce qui est
    dans le camion — et les factures ne servent qu'à le recouper.
    """
    lignes: list[LigneProposee] = []
    for article in articles_bl:
        reference = article.reference_client
        if not reference and (facture := _facture_de(article, articles_factures)):
            reference = facture.reference_client
        parametre = parametres.article(reference)
        lignes.append(
            LigneProposee(
                reference_client=reference or "",
                designation=parametre.designation if parametre else (article.designation or ""),
                quantite=article.quantite,
                poids_brut_unitaire_kg=parametre.poids_brut_unitaire_kg if parametre else 0,
                numero_article=article.numero_article,
            )
        )

    # Une UC est un emballage physique : si elle porte deux articles, elle
    # reste une seule palette. Le décompte additionne donc par article, ce qui
    # est exact tant qu'une UC ne mélange pas les articles — et l'écart avec
    # le « nombre total d'UM » du pied de bordereau le signalerait sinon.
    par_type: dict[str, int] = {}
    for article in articles_bl:
        for type_uc, nombre in article.uc_par_type.items():
            par_type[type_uc] = par_type.get(type_uc, 0) + nombre
    emballages: list[EmballagePropose] = []
    for type_uc, nombre in par_type.items():
        parametre_emballage = parametres.emballage(type_uc)
        emballages.append(
            EmballagePropose(
                type_uc=type_uc,
                designation_packing=(
                    parametre_emballage.designation_packing if parametre_emballage else ""
                ),
                designation_proforma=(
                    parametre_emballage.designation_proforma if parametre_emballage else ""
                ),
                quantite=nombre,
                poids_unitaire_kg=parametre_emballage.poids_unitaire_kg if parametre_emballage else 0,
                prix_unitaire=parametre_emballage.prix_unitaire if parametre_emballage else 0,
            )
        )

    return Proposition(
        numero_bl=bl.numero_bl or "",
        factures=_distincts(facture.numero_facture for facture in factures),
        # Les commandes du bordereau d'abord, dans l'ordre des articles ; celles
        # que seules les factures citent ensuite.
        commandes=_distincts(
            [
                *(article.commande for article in articles_bl),
                *(facture.commande_vente for facture in factures),
            ]
        ),
        lignes=lignes,
        emballages=emballages,
    )


def _chiffres(valeur: str | None) -> str:
    return "".join(caractere for caractere in (valeur or "") if caractere.isdigit())


def _controles_parametrage(
    bl: ExtractionBL,
    proposition: Proposition,
    articles_factures: Sequence[ArticleFacture],
    parametres: ParametresDouane,
) -> list[Controle]:
    """La proposition est-elle complète, et cohérente avec les poids du bordereau ?"""
    controles: list[Controle] = []

    lignes_inconnues = [
        ligne for ligne in proposition.lignes if not parametres.article(ligne.reference_client)
    ]
    for ligne in lignes_inconnues:
        if not ligne.reference_client:
            continue  # Déjà signalé : unités ou article sans référence.
        controles.append(
            Controle(
                niveau="anomalie",
                code="article_non_parametre",
                titre=f"Article absent du paramétrage — {ligne.reference_client}",
                detail=(
                    "Ni désignation ni poids unitaire ne sont paramétrés pour cette "
                    "référence. Complétez la ligne, ou ajoutez l'article dans l'onglet "
                    "Paramétrage puis relancez le rapprochement."
                ),
            )
        )
    emballages_inconnus = [
        emballage
        for emballage in proposition.emballages
        if not parametres.emballage(emballage.type_uc)
    ]
    for emballage in emballages_inconnus:
        if emballage.type_uc:
            titre = f"Emballage absent du paramétrage — {emballage.type_uc}"
            detail = (
                "Ni désignation, ni poids, ni valeur en douane ne sont paramétrés pour ce "
                "type d'UC. Complétez la ligne, ou ajoutez-le dans l'onglet Paramétrage."
            )
        else:
            titre = "Type d'emballage illisible"
            detail = (
                f"Le type d'UC de {emballage.quantite} unité(s) de conditionnement n'a pas "
                "pu être lu sur le bordereau : saisissez-le."
            )
        controles.append(
            Controle(niveau="anomalie", code="emballage_non_parametre", titre=titre, detail=detail)
        )

    # Les poids ne se comparent que si le calcul est complet : un article sans
    # poids unitaire fausserait l'écart et masquerait l'anomalie déjà signalée.
    tolerance = parametres.controles.tolerance_poids_pct / 100
    marchandise = proposition.poids_brut_marchandise_kg
    if not lignes_inconnues and proposition.lignes:
        controles += _controle_poids(
            "poids_net",
            "Poids de la marchandise",
            "le poids net",
            marchandise,
            bl.poids_net_total_kg,
            tolerance,
        )
        if not emballages_inconnus:
            controles += _controle_poids(
                "poids_brut",
                "Poids total du chargement",
                "le poids brut",
                marchandise + proposition.poids_emballages_kg,
                bl.poids_brut_total_kg,
                tolerance,
            )

    # Code douanier : la comparaison porte sur les six chiffres du système
    # harmonisé, communs à tous les pays ; au-delà, la nomenclature d'export
    # de l'ERP et le code déclaré à destination n'ont pas à coïncider.
    declare = _chiffres(parametres.expedition.hs_code_marchandise)[:6]
    factures_hs = _distincts(n for article in articles_factures for n in article.nomenclatures)
    differents = [n for n in factures_hs if declare and _chiffres(n)[:6] != declare]
    if differents:
        controles.append(
            Controle(
                niveau="information",
                code="hs_code_different",
                titre="Code douanier différent de celui des factures",
                detail=(
                    f"Les factures portent la nomenclature {_citer(differents)} ; la Packing "
                    f"List déclarera le HS code {parametres.expedition.hs_code_marchandise} "
                    "(onglet Paramétrage)."
                ),
            )
        )

    code_bl = (bl.incoterm or "").split()[:1]
    code_parametre = parametres.expedition.incoterm.split()[:1]
    if code_bl and code_parametre and code_bl[0].upper() != code_parametre[0].upper():
        controles.append(
            Controle(
                niveau="avertissement",
                code="incoterm_different",
                titre="Incoterm différent de celui du bordereau",
                detail=(
                    f"Le bordereau indique « {bl.incoterm} » ; les documents porteront "
                    f"« {parametres.expedition.incoterm} » (onglet Paramétrage)."
                ),
            )
        )
    return controles


def _controle_poids(
    code: str,
    titre: str,
    libelle: str,
    calcule: float,
    annonce: float | None,
    tolerance: float,
) -> list[Controle]:
    if not annonce or annonce <= 0:
        return []
    ecart = abs(calcule - annonce) / annonce
    if ecart <= tolerance:
        return []
    return [
        Controle(
            niveau="avertissement",
            code=code,
            titre=f"{titre} : écart avec le bordereau",
            detail=(
                f"Le calcul donne {_nombre(round(calcule, 1))} kg ; {libelle} du bordereau est "
                f"de {_nombre(annonce)} kg, soit {_nombre(round(ecart * 100, 1))} % d'écart "
                f"(tolérance : {_nombre(round(tolerance * 100, 2))} %). Vérifiez les poids unitaires paramétrés."
            ),
        )
    ]
