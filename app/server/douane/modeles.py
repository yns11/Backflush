"""Modèles de données du module douane.

Trois familles, qui correspondent aux trois temps d'un transport :

1. **ce que le modèle a lu** — :class:`ExtractionBL`, :class:`ExtractionFacture`.
   Une transcription, au plus près de ce qui est imprimé, sans calcul ;
2. **ce que le code en a déduit** — :class:`Rapprochement` : une
   :class:`Proposition` de transport et la liste des incohérences relevées ;
3. **ce que l'utilisateur a validé** — :class:`Transport`, seule entrée de la
   mise en page des documents.

Les modèles de lecture sont tolérants (tout champ peut manquer, un nombre peut
arriver écrit « 1 050,89 ») : ils reçoivent la sortie d'un modèle de langage.
Le modèle validé est strict : il part sur un document douanier.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    model_validator,
)

# ---------------------------------------------------------------------------
# Lecture tolérante
# ---------------------------------------------------------------------------
_ESPACES = re.compile(r"[\s\u00a0\u202f]+")


def _nombre(valeur: Any) -> float | None:
    """Convertit ce qu'un document français appelle un nombre.

    « 1 050,89 », « 112,00 », « 21245 kg » et ``8`` doivent tous se lire. La
    virgule est décimale et l'espace sépare les milliers — sauf si la valeur
    porte déjà un point décimal sans virgule, auquel cas elle est prise telle
    quelle. Quand les deux signes sont présents, le dernier est le séparateur
    décimal : « 1.050,89 » comme « 1,050.89 » valent 1050,89.

    Une valeur illisible devient ``None`` plutôt qu'une erreur : un champ
    manquant est signalé par les contrôles, un rejet de toute la lecture ne
    dirait pas lequel.
    """
    if valeur is None or isinstance(valeur, bool):
        return None
    if isinstance(valeur, (int, float)):
        return float(valeur)
    texte = _ESPACES.sub("", str(valeur))
    texte = re.sub(r"[^0-9,.\-]", "", texte)
    if not texte or texte in "-.,":
        return None
    if "," in texte and "." in texte:
        milliers = "." if texte.rfind(",") > texte.rfind(".") else ","
        texte = texte.replace(milliers, "")
    texte = texte.replace(",", ".")
    try:
        return float(texte)
    except ValueError:
        return None


def _entier(valeur: Any) -> int | None:
    nombre = _nombre(valeur)
    return None if nombre is None else round(nombre)


def _texte(valeur: Any) -> str | None:
    """Chaîne nettoyée, ou ``None`` si elle ne porte rien.

    Un numéro lu comme un entier (``98519409``) redevient une chaîne : ce sont
    des identifiants, et « 0000001152 » n'est pas le nombre 1152.
    """
    if valeur is None or isinstance(valeur, bool):
        return None
    if isinstance(valeur, float) and valeur.is_integer():
        valeur = int(valeur)
    texte = _ESPACES.sub(" ", str(valeur)).strip()
    return texte if texte and texte.lower() not in {"null", "none", "n/a"} else None


def _liste_textes(valeur: Any) -> list[str]:
    if valeur is None:
        return []
    if isinstance(valeur, str):
        valeur = re.split(r"[/,;\n]", valeur)
    return [texte for element in valeur if (texte := _texte(element))]


Nombre = Annotated[float | None, BeforeValidator(_nombre)]
Entier = Annotated[int | None, BeforeValidator(_entier)]
Texte = Annotated[str | None, BeforeValidator(_texte)]
Textes = Annotated[list[str], BeforeValidator(_liste_textes)]

TypeDocument = Literal["bordereau_de_livraison", "facture", "autre"]


class _Lecture(BaseModel):
    model_config = ConfigDict(extra="ignore")


class UniteBL(_Lecture):
    """Une ligne de la colonne « N° d'UC » : une unité de conditionnement."""

    numero_uc: Texte = None
    quantite: Nombre = None
    numero_ordre: Texte = None
    #: Unité de manutention. Sur une palette complète elle égale le n° d'UC ;
    #: plusieurs colis sur une même palette la partagent.
    numero_um: Texte = None

    @model_validator(mode="before")
    @classmethod
    def _depuis_tableau(cls, valeur: Any) -> Any:
        """Accepte la forme compacte ``[n° UC, quantité, n° ordre, n° UM]``.

        Un bordereau aligne des dizaines d'unités : les faire écrire en
        tableaux plutôt qu'en objets divise par deux la longueur de la réponse
        du modèle, donc sa durée.
        """
        if isinstance(valeur, (list, tuple)):
            champs = ("numero_uc", "quantite", "numero_ordre", "numero_um")
            return dict(zip(champs, valeur, strict=False))
        return valeur


class BlocBL(_Lecture):
    """Un bloc d'article **tel qu'imprimé sur une page**.

    C'est la maille de lecture, et elle est choisie pour désamorcer un piège du
    bordereau : quand les unités d'un article débordent sur la page suivante,
    l'ERP y réimprime l'en-tête de l'article — désignation, référence, et
    surtout la quantité « Expédié », qui est le total de l'article et non celui
    de la page. Sommer cette colonne compterait l'article deux fois.

    Le modèle transcrit donc chaque bloc comme il le voit, en-tête répété
    compris ; c'est le code qui fusionne les blocs d'un même article et ne
    somme que la colonne « Quantité/UC ». Un bloc sans en-tête (suite de page
    sans rappel de l'article) porte ses champs d'article à ``None`` et se
    rattache au bloc qui le précède.
    """

    page: Entier = None
    designation: Texte = None
    numero_article: Texte = None
    reference_client: Texte = None
    commande: Texte = None
    #: Colonne « Expédié » : total annoncé pour l'article, répété à chaque page.
    expedie: Nombre = None
    unite: Texte = None
    type_uc: Texte = None
    #: Colonne « Nombre » : nombre d'UC annoncé pour l'article.
    nombre_uc: Entier = None
    unites: list[UniteBL] = Field(default_factory=list)


class ExtractionBL(_Lecture):
    """Transcription d'un bordereau de livraison."""

    type_document: TypeDocument = "autre"
    numero_bl: Texte = None
    date_bl: Texte = None
    date_expedition: Texte = None
    client_livre: Texte = None
    destinataire: Texte = None
    incoterm: Texte = None
    poids_brut_total_kg: Nombre = None
    poids_net_total_kg: Nombre = None
    nombre_total_um: Entier = None
    blocs: list[BlocBL] = Field(default_factory=list)
    lecture: InfosLecture | None = None


class LigneFacture(_Lecture):
    """Une ligne de facture, avec les rappels imprimés sous elle."""

    page: Entier = None
    #: ``None`` sur un fragment de ligne commencée à la page précédente : seule
    #: la suite de la liste des numéros d'ordre s'y trouve.
    numero_ligne: Entier = None
    numero_article: Texte = None
    description: Texte = None
    nomenclature_douaniere: Texte = None
    quantite: Nombre = None
    unite: Texte = None
    prix_unitaire: Nombre = None
    montant: Nombre = None
    reference_client: Texte = None
    bon_de_livraison: Texte = None
    numeros_ordre: Textes = Field(default_factory=list)


class ExtractionFacture(_Lecture):
    """Transcription d'une facture."""

    type_document: TypeDocument = "autre"
    numero_facture: Texte = None
    date_facture: Texte = None
    commande_vente: Texte = None
    devise: Texte = None
    total_ht: Nombre = None
    lignes: list[LigneFacture] = Field(default_factory=list)
    lecture: InfosLecture | None = None


class InfosLecture(BaseModel):
    """Comment un document a été lu — pour l'affichage et le diagnostic."""

    nom_fichier: str
    pages: int
    #: Faux pour un PDF image (numérisation, impression aplatie) : le modèle
    #: n'a alors que l'image pour lire les chiffres.
    couche_texte: bool
    appels: int
    duree_s: float
    #: Anomalies de lecture relevées à la fusion des lots (numéros de document
    #: discordants d'une page à l'autre, par exemple).
    alertes: list[str] = Field(default_factory=list)


ExtractionBL.model_rebuild()
ExtractionFacture.model_rebuild()


# ---------------------------------------------------------------------------
# Transport validé
# ---------------------------------------------------------------------------
_Cle = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
_Libelle = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]


class LigneProposee(BaseModel):
    """Une ligne de marchandise, telle que l'analyse la propose.

    Sans contrainte : une proposition peut être incomplète — désignation vide
    pour un article absent du paramétrage, quantité nulle pour une ligne
    illisible. C'est l'utilisateur qui la complète ; la version validée,
    :class:`LigneTransport`, n'accepte plus ces trous.
    """

    reference_client: str = ""
    designation: str = ""
    quantite: float = 0
    poids_brut_unitaire_kg: float = 0
    #: Numéro d'article de l'ERP. Ne figure sur aucun document : il sert à
    #: l'écran, pour reconnaître la ligne en face du bordereau.
    numero_article: str | None = None

    @computed_field  # type: ignore[prop-decorator]
    @property
    def poids_brut_kg(self) -> float:
        return self.quantite * self.poids_brut_unitaire_kg


class EmballagePropose(BaseModel):
    """Un type d'emballage consigné, tel que l'analyse le propose."""

    type_uc: str = ""
    designation_packing: str = ""
    designation_proforma: str = ""
    quantite: int = 0
    poids_unitaire_kg: float = 0
    prix_unitaire: float = 0

    @computed_field  # type: ignore[prop-decorator]
    @property
    def poids_kg(self) -> float:
        return self.quantite * self.poids_unitaire_kg

    @computed_field  # type: ignore[prop-decorator]
    @property
    def valeur(self) -> float:
        return self.quantite * self.prix_unitaire


class Proposition(BaseModel):
    """Les champs dynamiques d'un transport, avant confirmation."""

    numero_bl: str = ""
    factures: list[str] = Field(default_factory=list)
    commandes: list[str] = Field(default_factory=list)
    lignes: Sequence[LigneProposee] = Field(default_factory=list)
    emballages: Sequence[EmballagePropose] = Field(default_factory=list)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def poids_brut_marchandise_kg(self) -> float:
        return sum(ligne.poids_brut_kg for ligne in self.lignes)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def nombre_emballages(self) -> int:
        return sum(emballage.quantite for emballage in self.emballages)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def poids_emballages_kg(self) -> float:
        return sum(emballage.poids_kg for emballage in self.emballages)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def valeur_douane_emballages(self) -> float:
        return sum(emballage.valeur for emballage in self.emballages)


class LigneTransport(LigneProposee):
    """Une ligne de marchandise de la Packing List, validée."""

    reference_client: _Cle
    designation: _Libelle = ""
    quantite: float = Field(gt=0, le=10_000_000)
    poids_brut_unitaire_kg: float = Field(ge=0, le=100_000)
    numero_article: _Libelle | None = None


class EmballageTransport(EmballagePropose):
    """Un type d'emballage consigné du transport, validé."""

    type_uc: _Cle
    designation_packing: _Libelle = ""
    designation_proforma: _Libelle = ""
    quantite: int = Field(gt=0, le=100_000)
    poids_unitaire_kg: float = Field(ge=0, le=100_000)
    prix_unitaire: float = Field(ge=0, le=10_000_000)


class Transport(Proposition):
    """Les champs dynamiques d'un transport, confirmés par l'utilisateur.

    Seule entrée de la mise en page des documents. La date n'en fait pas
    partie : les documents portent la date du jour de leur édition, et le
    serveur est seul à la fixer.
    """

    numero_bl: _Cle
    factures: list[_Cle] = Field(default_factory=list, max_length=50)
    commandes: list[_Cle] = Field(default_factory=list, max_length=50)
    lignes: Sequence[LigneTransport] = Field(min_length=1, max_length=200)
    emballages: Sequence[EmballageTransport] = Field(default_factory=list, max_length=50)


# ---------------------------------------------------------------------------
# Rapprochement
# ---------------------------------------------------------------------------
Niveau = Literal["anomalie", "avertissement", "information"]


class Controle(BaseModel):
    """Une incohérence relevée entre les documents, ou avec le paramétrage.

    * ``anomalie`` — les documents se contredisent sur un point qui fausserait
      la déclaration : à résoudre avant d'éditer ;
    * ``avertissement`` — un écart à regarder, qui peut avoir une explication ;
    * ``information`` — un constat, sans écart avéré.
    """

    niveau: Niveau
    #: Identifiant stable du contrôle, pour les tests et pour l'interface.
    code: str
    titre: str
    detail: str
    #: Fichiers en cause, quand le contrôle en désigne.
    documents: list[str] = Field(default_factory=list)


class ArticleBL(BaseModel):
    """Un article du bordereau, blocs fusionnés et unités dédoublonnées."""

    numero_article: str | None = None
    reference_client: str | None = None
    designation: str | None = None
    commande: str | None = None
    unite: str | None = None
    types_uc: list[str] = Field(default_factory=list)
    #: Somme de la colonne « Quantité/UC » — la seule quantité fiable.
    quantite: float = 0
    #: Nombre d'unités de conditionnement distinctes, par type d'UC.
    uc_par_type: dict[str, int] = Field(default_factory=dict)
    nombre_uc: int = 0
    #: Valeurs distinctes lues dans « Expédié », toutes pages confondues.
    expedie_annonce: list[float] = Field(default_factory=list)
    nombre_uc_annonce: list[int] = Field(default_factory=list)
    numeros_ordre: list[str] = Field(default_factory=list)
    pages: list[int] = Field(default_factory=list)


class ArticleFacture(BaseModel):
    """Un article, toutes factures et toutes lignes confondues."""

    numero_article: str | None = None
    reference_client: str | None = None
    quantite: float = 0
    montant: float = 0
    factures: list[str] = Field(default_factory=list)
    commandes: list[str] = Field(default_factory=list)
    nomenclatures: list[str] = Field(default_factory=list)
    numeros_ordre: list[str] = Field(default_factory=list)


class Rapprochement(BaseModel):
    """Résultat de l'analyse : la proposition, et ce qui la met en doute."""

    proposition: Proposition
    controles: list[Controle]
    articles_bl: list[ArticleBL]
    articles_factures: list[ArticleFacture]
