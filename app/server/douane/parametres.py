"""Paramètres statiques des documents douaniers.

Tout ce qui figure sur un document sans venir du transport lui-même : l'en-tête
de l'émetteur, les adresses du client, l'incoterm, les codes douaniers, la
désignation et le poids de chaque article, le gabarit du courriel.

Ces valeurs étaient des cellules d'un classeur Excel, recopiées d'un transport
au suivant. Elles changent rarement, mais elles changent — un capital social,
un étage, un code douanier — et personne ne pense à corriger un modèle. Elles
vivent donc ici, en un seul document validé, modifiable depuis l'application.

Les valeurs par défaut reprennent **telles quelles** celles du classeur
d'origine, coquilles comprises : c'est au key-user de les corriger, pas au code
de décider à sa place ce qu'un document douanier doit porter.
"""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

#: Texte court sur une ligne : référence, code, libellé.
Ligne = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
#: Texte libre sur plusieurs lignes : adresse, corps de message.
Bloc = Annotated[str, StringConstraints(max_length=4_000)]

#: Une adresse de messagerie plausible. Volontairement permissif sur la forme —
#: la RFC l'est aussi — mais intraitable sur un point : ni espace ni saut de
#: ligne. Une adresse est écrite dans un en-tête de message, et un saut de ligne
#: y ouvrirait un en-tête de plus.
_ADRESSE = re.compile(r"^[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;]+$")


class _Modele(BaseModel):
    """Base commune : champs inconnus ignorés, pour qu'un document enregistré par
    une version plus récente de l'application reste lisible par une plus ancienne."""

    model_config = ConfigDict(extra="ignore")


class Emetteur(_Modele):
    """L'expéditeur, tel qu'il apparaît en tête et en pied de chaque page."""

    raison_sociale: Ligne = "NIDEC PSA EMOTORS"
    coordonnees: Bloc = (
        "Centre technique de Carrières-sous-Poissy\n"
        "Building 8 / 2sd Floor – Courrier CI47\n"
        "212, Bd Pelletier - 78 955 CARRIERES-SOUS-POISSY\n"
        "Code APE : 2711Z\n"
        "N° de TVA : FR69840539357"
    )
    contact_libelle: Ligne = "Contact details (Nidec Psa emotors)"
    contact_courriel: Ligne = "accounting@emotors.com"
    #: Texte du cachet, dans le cadre de visa de droite.
    cachet: Bloc = (
        "Nidec PSA emotors SAS\n"
        "Siège Social - Bât. 8 / CI 47\n"
        "212, Boulevard Pelletier\n"
        "78955 Carrières-sous-Poissy - FRANCE\n"
        "Tél. : +33 (0)1 30 06 06 10\n"
        "SIREN : 840 539 357"
    )
    pied_de_page: Bloc = (
        "NIDEC PSA EMOTORS - Siège social : 212 Boulevard Pelletier 78955 Carrières-Sous-Poissy\n"
        "SAS au capital de 75 000 000 € - RCS Versailles 840 539 357"
    )


class Client(_Modele):
    """Le destinataire. Trois adresses, parce que le modèle en porte trois."""

    code_client: Ligne = ""
    numero_tva: Ligne = ""
    adresse_postale: Bloc = "FCA SRBIJA D.D.O. KRAGUJEVAC\nKOSOVSKA 4\nKRAGUJEVAC, 34000\nSERBIA"
    adresse_livraison: Bloc = "FCA SRBIJA D.D.O. KRAGUJEVAC\nKOSOVSKA 4\nKRAGUJEVAC, 34000\nSERBIA"
    adresse_facturation: Bloc = "FCA SRBIJA D.D.O. KRAGUJEVAC\nKOSOVSKA 4\nKRAGUJEVAC, 34000\nSERBIA"


class Expedition(_Modele):
    """Conditions communes à tous les transports."""

    incoterm: Ligne = "FCA TREMERY/FRANCE"
    dimension_palette: Ligne = "1910x1150mm"
    hs_code_marchandise: Ligne = "85015350"
    hs_code_emballage: Ligne = "73269040"
    unite_poids: Ligne = "KGS"
    devise: Ligne = "€"


class ArticleDouane(_Modele):
    """Ce qu'il faut savoir d'un article pour le porter sur la Packing List.

    La clé est la **référence du client** — le « Part Number » du document —
    et non le numéro d'article de l'ERP : c'est elle que le destinataire et la
    douane reconnaissent, et elle figure sur le bordereau comme sur la facture.
    """

    reference_client: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    designation: Ligne
    poids_brut_unitaire_kg: float = Field(gt=0, le=100_000)


class Emballage(_Modele):
    """Un type d'unité de conditionnement consignée (palette, bac, conteneur)."""

    type_uc: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
    designation_packing: Ligne
    designation_proforma: Ligne
    poids_unitaire_kg: float = Field(ge=0, le=100_000)
    #: Valeur déclarée en douane pour une unité — l'emballage n'est pas vendu.
    prix_unitaire: float = Field(ge=0, le=10_000_000)


class Mentions(_Modele):
    """Mentions fixes portées sur les pages d'emballage."""

    commande_emballage: Ligne = "RETURNABLE PACKAGING"
    exportation_temporaire: Ligne = "TEMPORARY EXPORTATION"
    sans_valeur_commerciale: Ligne = "PACKAGING WITHOUT COMMERCIAL VALUE (RETURNABLE)"
    valeur_douane: Ligne = "VALUE FOR CUSTOMS ONLY ="
    #: Remplir la colonne « Number of item » (1, 2, 3…). Le classeur d'origine
    #: la laissait vide : c'est donc le défaut.
    numeroter_lignes: bool = False


class PiecesJointes(_Modele):
    """Documents joints au courriel. Tous par défaut : c'est le dossier complet."""

    bordereau: bool = True
    factures: bool = True
    packing_list: bool = True
    proforma: bool = True


class Courriel(_Modele):
    """Gabarit du message préparé à la fin d'un transport.

    L'objet et le corps acceptent des variables entre accolades, remplacées au
    moment de la préparation — voir :data:`VARIABLES_COURRIEL`.
    """

    destinataires: list[Ligne] = Field(default_factory=list, max_length=50)
    copie: list[Ligne] = Field(default_factory=list, max_length=50)
    objet: Ligne = "Transport {numero_bl} – Packing List & Proforma Invoice"
    corps: Bloc = (
        "Bonjour,\n"
        "\n"
        "Veuillez trouver ci-joint les documents du transport {numero_bl} "
        "({nombre_palettes} palettes) :\n"
        "{pieces_jointes}\n"
        "\n"
        "Factures : {factures}\n"
        "Commandes : {commandes}\n"
        "\n"
        "Cordialement,"
    )
    pieces_jointes: PiecesJointes = Field(default_factory=PiecesJointes)

    @field_validator("destinataires", "copie")
    @classmethod
    def _adresses_valides(cls, adresses: list[str]) -> list[str]:
        propres = [adresse for adresse in adresses if adresse]
        for adresse in propres:
            if not _ADRESSE.match(adresse):
                raise ValueError(f"« {adresse} » n'est pas une adresse de messagerie valide.")
        # L'ordre saisi est conservé ; seuls les doublons sautent.
        return list(dict.fromkeys(propres))

    @field_validator("objet")
    @classmethod
    def _objet_sur_une_ligne(cls, objet: str) -> str:
        if "\n" in objet or "\r" in objet:
            raise ValueError("L'objet du message tient sur une seule ligne.")
        return objet


class Controles(_Modele):
    """Seuils des contrôles de cohérence."""

    #: Écart toléré entre le poids calculé (quantité × poids unitaire) et celui
    #: que porte le bordereau. Les poids unitaires sont des moyennes arrondies :
    #: une égalité stricte signalerait chaque transport.
    tolerance_poids_pct: float = Field(default=1.0, ge=0, le=100)


class ParametresDouane(_Modele):
    """Le document de paramétrage complet, tel qu'il est stocké et échangé."""

    emetteur: Emetteur = Field(default_factory=Emetteur)
    client: Client = Field(default_factory=Client)
    expedition: Expedition = Field(default_factory=Expedition)
    articles: list[ArticleDouane] = Field(default_factory=list, max_length=2_000)
    emballages: list[Emballage] = Field(default_factory=list, max_length=200)
    mentions: Mentions = Field(default_factory=Mentions)
    courriel: Courriel = Field(default_factory=Courriel)
    controles: Controles = Field(default_factory=Controles)

    @model_validator(mode="after")
    def _cles_uniques(self) -> ParametresDouane:
        """Deux lignes pour une même clé rendraient le rapprochement arbitraire."""
        for libelle, cles in (
            ("référence client", [article.reference_client for article in self.articles]),
            ("type d'emballage", [emballage.type_uc for emballage in self.emballages]),
        ):
            vues: set[str] = set()
            for cle in cles:
                normalisee = cle.casefold()
                if normalisee in vues:
                    raise ValueError(f"La {libelle} « {cle} » figure deux fois.")
                vues.add(normalisee)
        return self

    def article(self, reference_client: str | None) -> ArticleDouane | None:
        """Article paramétré pour cette référence, sans égard à la casse."""
        if not reference_client:
            return None
        cible = reference_client.strip().casefold()
        return next((a for a in self.articles if a.reference_client.casefold() == cible), None)

    def emballage(self, type_uc: str | None) -> Emballage | None:
        if not type_uc:
            return None
        cible = type_uc.strip().casefold()
        return next((e for e in self.emballages if e.type_uc.casefold() == cible), None)


#: Variables utilisables dans l'objet et le corps du courriel, avec leur sens.
#: La liste est exposée à l'interface : elle documente le gabarit là où on
#: l'édite, et un seul endroit la définit.
VARIABLES_COURRIEL: dict[str, str] = {
    "numero_bl": "numéro du bordereau de livraison",
    "factures": "numéros de facture, séparés par des virgules",
    "commandes": "numéros de commande client, séparés par des virgules",
    "date": "date des documents (jj/mm/aaaa)",
    "nombre_palettes": "nombre total d'emballages",
    "pieces_jointes": "liste des fichiers joints, un par ligne",
}


def parametres_par_defaut() -> ParametresDouane:
    """Paramétrage d'origine : les valeurs du classeur « FCA SERBIE »."""
    return ParametresDouane(
        articles=[
            ArticleDouane(
                reference_client="9880636980",
                designation="SMART CAR 70 kw GUIDE ELECTR",
                poids_brut_unitaire_kg=46.6,
            ),
            ArticleDouane(
                reference_client="9880637080",
                designation="SMART CAR 70 kw GUIDE ELECTR",
                poids_brut_unitaire_kg=46.6,
            ),
        ],
        emballages=[
            Emballage(
                type_uc="X6115",
                designation_packing="PALLET RETURNABLE METAL PACKAGING X6115",
                designation_proforma="1 PALLET RETURNABLE METAL PACKAGING X6115",
                poids_unitaire_kg=132,
                prix_unitaire=660,
            ),
        ],
    )
