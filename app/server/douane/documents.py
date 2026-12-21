"""Mise en page de la Packing List et de la Proforma Invoice.

Les deux documents reprennent la présentation du classeur qu'ils remplacent :
même en-tête, mêmes cadres d'adresses, même tableau, mêmes cadres de visa. La
mise en page est écrite une fois (:class:`_Feuille`) ; chaque document n'en
fournit que le contenu (:class:`_Section`).

Fonctions pures : un transport validé, le paramétrage et une date en entrée, les
octets d'un PDF en sortie. La date est un argument, jamais ``date.today()`` :
c'est l'appelant qui sait dans quel fuseau « aujourd'hui » se décide, et un
test qui fixe la date obtient toujours le même document.

Police : Helvetica, intégrée à tout lecteur PDF. Elle ne connaît que le jeu
de caractères d'Europe de l'Ouest ; une lettre qu'elle n'a pas (« č », « ć »)
est écrite sans son signe plutôt que remplacée par un carré noir.
"""

from __future__ import annotations

import io
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from reportlab.lib.colors import Color, HexColor, black
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from app.server.douane.modeles import Transport
from app.server.douane.parametres import ParametresDouane

_LOGO = Path(__file__).parent / "ressources" / "logo.png"

# --- Géométrie (points ; l'origine des « hauts » est le bord supérieur) -------
_LARGEUR, _HAUTEUR = A4
_GAUCHE, _DROITE = 28.0, _LARGEUR - 28.0
_HAUT_PAGINATION = 58.0
_HAUT_EN_TETE = 80.0
#: Tout ce qui suit le tableau est ancré au bas de la page.
_HAUT_CONTACT = 652.0
_HAUT_VISAS = 668.0
_HAUT_FILET = 748.0
_BAS_TABLEAU = _HAUT_CONTACT - 16.0
_HAUTEUR_ENTETE_TABLEAU = 22.0
_HAUTEUR_RANGEE = 14.0

_NORMAL, _GRAS = "Helvetica", "Helvetica-Bold"
_GRIS_ENTETE = HexColor("#D9D9D9")
_GRIS_TEXTE = HexColor("#404040")
_BLEU_LIEN = HexColor("#0563C1")


# ---------------------------------------------------------------------------
# Formats
# ---------------------------------------------------------------------------
def _decimal(valeur: float, decimales: int) -> Decimal:
    """Arrondi commercial : 0,5 monte toujours, contrairement à ``round``."""
    return Decimal(str(valeur)).quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)


def format_nombre(valeur: float, decimales: int = 3) -> str:
    """Notation anglaise, zéros inutiles en moins : ``15,657.6``, ``224``."""
    texte = f"{_decimal(valeur, decimales):,f}"
    return texte.rstrip("0").rstrip(".") if "." in texte else texte


def format_entier(valeur: float) -> str:
    """Arrondi à l'unité, milliers séparés : ``15,658``."""
    return f"{_decimal(valeur, 0):,f}"


def format_date(jour: date) -> str:
    return jour.strftime("%d/%m/%Y")


#: Lettres que la décomposition Unicode ne sait pas ramener à leur base : ce
#: sont des lettres à part entière, pas une lettre et un signe. Le « đ » serbe
#: en fait partie — et le premier client du module est à Kragujevac.
_SANS_DECOMPOSITION = str.maketrans({"Đ": "D", "đ": "d", "Ł": "L", "ł": "l", "ı": "i", "İ": "I"})


def _latin(texte: str) -> str:
    """Ramène un texte au jeu de caractères de la police.

    Un caractère hors jeu est décomposé et privé de ses signes diacritiques
    (« č » → « c ») ; s'il reste intraduisible, il devient « ? ».
    """
    texte = texte.translate(_SANS_DECOMPOSITION)
    try:
        texte.encode("cp1252")
        return texte
    except UnicodeEncodeError:
        pass
    sortie = []
    for caractere in texte:
        try:
            caractere.encode("cp1252")
            sortie.append(caractere)
        except UnicodeEncodeError:
            base = "".join(
                c for c in unicodedata.normalize("NFKD", caractere) if not unicodedata.combining(c)
            )
            try:
                base.encode("cp1252")
                sortie.append(base or "?")
            except UnicodeEncodeError:
                sortie.append("?")
    return "".join(sortie)


def _lignes(bloc: str) -> list[str]:
    """Lignes d'un texte libre, espaces de fin et lignes vides finales en moins."""
    lignes = [ligne.rstrip() for ligne in bloc.replace("\r\n", "\n").split("\n")]
    while lignes and not lignes[-1]:
        lignes.pop()
    return lignes


# ---------------------------------------------------------------------------
# Contenu d'un document
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class _Rangee:
    """Une rangée du tableau : cinq cellules, ou une mention centrée."""

    cellules: tuple[str, str, str, str, str] = ("", "", "", "", "")
    mention: str | None = None
    gras: bool = False


@dataclass(frozen=True, slots=True)
class _Section:
    """Ce qui distingue une feuille d'une autre ; le reste vient du paramétrage."""

    titre: str
    libelle_numero: str
    numeros: tuple[str, ...]
    poids_total: str
    commande: str
    nombre_emballages: str
    hs_code: str
    derniere_colonne: tuple[str, str]
    colonnes: tuple[float, float, float, float, float, float]
    rangees: tuple[_Rangee, ...]


_COLONNES_PACKING = (_GAUCHE, 68.0, 118.0, 490.0, 523.0, _DROITE)
_COLONNES_PROFORMA = (_GAUCHE, 72.0, 126.0, 474.0, 513.0, _DROITE)


def _rangees_emballages(
    transport: Transport, parametres: ParametresDouane, *, proforma: bool
) -> list[_Rangee]:
    unite = parametres.expedition.unite_poids
    devise = parametres.expedition.devise
    rangees = []
    for indice, emballage in enumerate(transport.emballages, start=1):
        rangees.append(
            _Rangee(
                (
                    str(indice) if parametres.mentions.numeroter_lignes else "",
                    emballage.type_uc,
                    emballage.designation_proforma if proforma else emballage.designation_packing,
                    format_nombre(emballage.quantite),
                    f"{format_nombre(emballage.prix_unitaire, 2)} {devise}"
                    if proforma
                    else f"{format_nombre(emballage.poids_unitaire_kg)} {unite}",
                )
            )
        )
    return rangees


def _section_marchandise(transport: Transport, parametres: ParametresDouane) -> _Section:
    unite = parametres.expedition.unite_poids
    rangees = [_Rangee()]
    for indice, ligne in enumerate(transport.lignes, start=1):
        rangees.append(
            _Rangee(
                (
                    str(indice) if parametres.mentions.numeroter_lignes else "",
                    ligne.reference_client,
                    ligne.designation,
                    format_nombre(ligne.quantite),
                    f"{format_nombre(ligne.poids_brut_unitaire_kg)} {unite}",
                )
            )
        )
    return _Section(
        titre="PACKING LIST",
        libelle_numero="Invoice Number(s)",
        numeros=tuple(transport.factures),
        poids_total=f"{format_entier(transport.poids_brut_marchandise_kg)} {unite}",
        commande="/ ".join(transport.commandes),
        nombre_emballages=format_nombre(transport.nombre_emballages),
        hs_code=parametres.expedition.hs_code_marchandise,
        derniere_colonne=("Unit Gross", "Weight"),
        colonnes=_COLONNES_PACKING,
        rangees=tuple(rangees),
    )


def _section_emballages(transport: Transport, parametres: ParametresDouane) -> _Section:
    mentions = parametres.mentions
    return _Section(
        titre="PACKING LIST",
        libelle_numero="Proforma invoice Number",
        numeros=(transport.numero_bl,),
        poids_total=(
            f"{format_entier(transport.poids_emballages_kg)} {parametres.expedition.unite_poids}"
        ),
        commande=mentions.commande_emballage,
        nombre_emballages=format_nombre(transport.nombre_emballages),
        hs_code=parametres.expedition.hs_code_emballage,
        derniere_colonne=("Unit Gross", "Weight"),
        colonnes=_COLONNES_PACKING,
        rangees=(
            _Rangee(mention=mentions.exportation_temporaire),
            *_rangees_emballages(transport, parametres, proforma=False),
        ),
    )


def _section_proforma(transport: Transport, parametres: ParametresDouane) -> _Section:
    mentions = parametres.mentions
    devise = parametres.expedition.devise
    return _Section(
        titre="PROFORMA INVOICE",
        libelle_numero="Proforma invoice Number",
        numeros=(transport.numero_bl,),
        poids_total=(
            f"{format_entier(transport.poids_emballages_kg)} {parametres.expedition.unite_poids}"
        ),
        commande=mentions.commande_emballage,
        nombre_emballages=format_nombre(transport.nombre_emballages),
        hs_code=parametres.expedition.hs_code_emballage,
        derniere_colonne=("Unit price for", "customs only"),
        colonnes=_COLONNES_PROFORMA,
        rangees=(
            _Rangee(mention=mentions.sans_valeur_commerciale),
            _Rangee(mention=mentions.valeur_douane),
            _Rangee(
                mention=f"{format_nombre(transport.valeur_douane_emballages, 2)} {devise}",
                gras=True,
            ),
            *_rangees_emballages(transport, parametres, proforma=True),
            _Rangee(),
            _Rangee(mention=mentions.exportation_temporaire),
        ),
    )


# ---------------------------------------------------------------------------
# API du module
# ---------------------------------------------------------------------------
def generer_packing_list(transport: Transport, parametres: ParametresDouane, jour: date) -> bytes:
    """Packing List : la marchandise, puis les emballages s'il y en a."""
    sections = [_section_marchandise(transport, parametres)]
    if transport.emballages:
        sections.append(_section_emballages(transport, parametres))
    return _composer(sections, parametres, jour, f"Packing List {transport.numero_bl}")


def generer_proforma(transport: Transport, parametres: ParametresDouane, jour: date) -> bytes:
    """Proforma Invoice : valeur en douane des emballages consignés."""
    return _composer(
        [_section_proforma(transport, parametres)],
        parametres,
        jour,
        f"Proforma Invoice {transport.numero_bl}",
    )


def _composer(
    sections: Sequence[_Section], parametres: ParametresDouane, jour: date, titre: str
) -> bytes:
    tampon = io.BytesIO()
    canevas = Canvas(tampon, pagesize=A4, pageCompression=1)
    canevas.setTitle(_latin(titre))
    canevas.setAuthor(_latin(parametres.emetteur.raison_sociale))
    canevas.setSubject(_latin(titre))
    canevas.setCreator("Backflush Analytics — Gestion Douane")

    # La pagination se décide avant de dessiner : « PAGE 1/3 » suppose de
    # connaître le total, et la capacité d'une page dépend de son en-tête.
    feuilles: list[tuple[_Section, tuple[_Rangee, ...]]] = []
    for section in sections:
        capacite = _Feuille.capacite(section, parametres)
        rangees = section.rangees
        while True:
            feuilles.append((section, rangees[:capacite]))
            rangees = rangees[capacite:]
            if not rangees:
                break

    for numero, (section, rangees) in enumerate(feuilles, start=1):
        _Feuille(canevas, parametres, jour).dessiner(section, rangees, numero, len(feuilles))
        canevas.showPage()
    canevas.save()
    return tampon.getvalue()


# ---------------------------------------------------------------------------
# Mise en page
# ---------------------------------------------------------------------------
class _Feuille:
    """Dessine une page. Toutes les ordonnées sont comptées depuis le haut."""

    def __init__(self, canevas: Canvas, parametres: ParametresDouane, jour: date) -> None:
        self._c = canevas
        self._p = parametres
        self._jour = jour

    # -- Primitives ----------------------------------------------------------
    def _ecrire(
        self,
        x: float,
        haut: float,
        texte: str,
        *,
        taille: float = 6.5,
        gras: bool = False,
        alignement: str = "gauche",
        largeur: float | None = None,
        couleur: Color = black,
    ) -> float:
        """Écrit une ligne ; la rétrécit, puis la tronque, si elle dépasse ``largeur``.

        Rend la largeur réellement occupée.
        """
        police = _GRAS if gras else _NORMAL
        texte = _latin(texte)
        if largeur is not None:
            while taille > 4.6 and stringWidth(texte, police, taille) > largeur:
                taille -= 0.2
            if stringWidth(texte, police, taille) > largeur:
                while texte and stringWidth(texte + "…", police, taille) > largeur:
                    texte = texte[:-1]
                texte += "…"
        self._c.setFont(police, taille)
        self._c.setFillColor(couleur)
        y = _HAUTEUR - haut
        if alignement == "centre":
            self._c.drawCentredString(x, y, texte)
        elif alignement == "droite":
            self._c.drawRightString(x, y, texte)
        else:
            self._c.drawString(x, y, texte)
        return stringWidth(texte, police, taille)

    def _cadre(self, x1: float, haut: float, x2: float, bas: float, *, fond: Color | None = None):
        self._c.setLineWidth(0.6)
        self._c.setStrokeColor(black)
        if fond is not None:
            self._c.setFillColor(fond)
        self._c.rect(x1, _HAUTEUR - bas, x2 - x1, bas - haut, stroke=1, fill=int(fond is not None))

    def _trait(self, x1: float, haut1: float, x2: float, haut2: float) -> None:
        self._c.setLineWidth(0.6)
        self._c.setStrokeColor(black)
        self._c.line(x1, _HAUTEUR - haut1, x2, _HAUTEUR - haut2)

    def _bloc(self, x: float, haut: float, lignes: Sequence[str], largeur: float, **style) -> None:
        pas = style.pop("pas", 7.4)
        for indice, ligne in enumerate(lignes):
            self._ecrire(x, haut + indice * pas, ligne, largeur=largeur, **style)

    # -- Hauteurs, partagées entre le dessin et le calcul de capacité ----------
    @staticmethod
    def _haut_cadres(section: _Section, parametres: ParametresDouane) -> float:
        """Ordonnée où commencent les cadres d'adresses, sous l'en-tête."""
        gauche = _HAUT_EN_TETE + 11 + 8.2 * len(_lignes(parametres.emetteur.coordonnees))
        droite = _HAUT_EN_TETE + 9 * max(len(section.numeros), 1) + 12 + 14 + 9
        return max(gauche, droite) + 8

    @staticmethod
    def _hauteur_adresse(*blocs: str) -> float:
        return 13 + 7.4 * max((len(_lignes(bloc)) for bloc in blocs), default=0) + 5

    @classmethod
    def _haut_tableau(cls, section: _Section, parametres: ParametresDouane) -> float:
        client = parametres.client
        haut = cls._haut_cadres(section, parametres)
        haut += cls._hauteur_adresse(client.adresse_postale) + 6
        haut += cls._hauteur_adresse(client.adresse_livraison, client.adresse_facturation) + 6
        return haut + 28 + 8

    @classmethod
    def capacite(cls, section: _Section, parametres: ParametresDouane) -> int:
        """Nombre de rangées que le tableau peut porter sur une page."""
        libre = _BAS_TABLEAU - cls._haut_tableau(section, parametres) - _HAUTEUR_ENTETE_TABLEAU
        return max(int(libre // _HAUTEUR_RANGEE), 1)

    # -- Page ----------------------------------------------------------------
    def dessiner(
        self, section: _Section, rangees: Sequence[_Rangee], numero: int, total: int
    ) -> None:
        self._ecrire(
            _DROITE, _HAUT_PAGINATION, f"PAGE {numero}/{total}", gras=True, alignement="droite"
        )
        self._en_tete(section)
        haut = self._adresses(section)
        haut = self._synthese(section, haut)
        self._tableau(section, rangees, haut)
        self._pied()

    def _en_tete(self, section: _Section) -> None:
        emetteur = self._p.emetteur
        self._ecrire(_GAUCHE, _HAUT_EN_TETE, emetteur.raison_sociale, taille=7, largeur=185)
        self._bloc(
            _GAUCHE, _HAUT_EN_TETE + 11, _lignes(emetteur.coordonnees), 185, pas=8.2, taille=6.5
        )
        self._ecrire(300, _HAUT_EN_TETE + 20, section.titre, taille=14, gras=True, alignement="centre")

        x_libelle, x_valeur = 415.0, 502.0
        haut = _HAUT_EN_TETE
        self._ecrire(x_libelle, haut, section.libelle_numero, gras=True, largeur=84)
        for numero_document in section.numeros or ("",):
            self._ecrire(x_valeur, haut, numero_document, gras=True, largeur=_DROITE - x_valeur)
            haut += 9
        haut += 3
        self._ecrire(x_libelle, haut, "Date", gras=True)
        self._ecrire(x_valeur, haut, format_date(self._jour), gras=True)
        haut += 14
        self._ecrire(x_libelle, haut, "Customer Code", gras=True)
        self._ecrire(x_valeur, haut, self._p.client.code_client, largeur=_DROITE - x_valeur)
        haut += 9
        self._ecrire(x_libelle, haut, "Customer's VAT Number", gras=True)
        self._ecrire(x_valeur, haut, self._p.client.numero_tva, largeur=_DROITE - x_valeur)

    def _adresses(self, section: _Section) -> float:
        """Les trois cadres d'adresses ; rend l'ordonnée du bas."""
        client = self._p.client
        haut = self._haut_cadres(section, self._p)

        x_postale = 290.0
        bas = haut + self._hauteur_adresse(client.adresse_postale)
        self._cadre(x_postale, haut, _DROITE, bas)
        self._ecrire(x_postale + 3, haut + 8, "Postal address", gras=True)
        self._bloc(
            x_postale + 3, haut + 18, _lignes(client.adresse_postale),
            _DROITE - x_postale - 6, taille=6,
        )

        haut = bas + 6
        bas = haut + self._hauteur_adresse(client.adresse_livraison, client.adresse_facturation)
        x_facturation = 230.0
        self._cadre(_GAUCHE, haut, _DROITE, bas)
        self._ecrire(_GAUCHE + 3, haut + 8, "Shipping Address", gras=True)
        self._bloc(
            _GAUCHE + 3, haut + 18, _lignes(client.adresse_livraison),
            x_facturation - _GAUCHE - 8, taille=6,
        )
        self._ecrire(x_facturation + 3, haut + 8, "Invoicing Address", gras=True)
        self._bloc(
            x_facturation + 3, haut + 18, _lignes(client.adresse_facturation),
            _DROITE - x_facturation - 6, taille=6,
        )
        return bas + 6

    def _synthese(self, section: _Section, haut: float) -> float:
        """Le cadre poids / incoterm / commande / emballages / code douanier."""
        expedition = self._p.expedition
        bas = haut + 28
        x_milieu = 230.0
        self._cadre(_GAUCHE, haut, _DROITE, bas)
        self._trait(x_milieu, haut, x_milieu, bas)
        ligne1, ligne2 = haut + 10, haut + 23

        self._ecrire(x_milieu + 3, ligne1, "Total gross weight :", gras=True)
        self._ecrire(362, ligne1, section.poids_total, gras=True, alignement="centre", largeur=120)
        self._ecrire(
            _DROITE - 5, ligne1, f"Incoterm : {expedition.incoterm}", gras=True,
            alignement="droite", largeur=140,
        )

        self._ecrire(_GAUCHE + 3, ligne2, "Customer Order Number", gras=True)
        self._ecrire(_GAUCHE + 88, ligne2, section.commande, gras=True, largeur=x_milieu - _GAUCHE - 92)
        self._ecrire(x_milieu + 62, ligne2, section.nombre_emballages, gras=True, alignement="droite")
        self._ecrire(
            x_milieu + 70, ligne2,
            f"pallets  - Dimension (1 pallet) : {expedition.dimension_palette}",
            gras=True, largeur=165,
        )
        self._ecrire(
            _DROITE - 5, ligne2, f"HS code: {section.hs_code}", gras=True,
            alignement="droite", largeur=92,
        )
        return bas + 8

    def _tableau(self, section: _Section, rangees: Sequence[_Rangee], haut: float) -> None:
        colonnes = section.colonnes
        bas_entete = haut + _HAUTEUR_ENTETE_TABLEAU
        self._cadre(colonnes[0], haut, colonnes[-1], bas_entete, fond=_GRIS_ENTETE)
        titres = (
            ("Number", "of item"),
            ("Part Number",),
            ("Part designation",),
            ("Quantity",),
            section.derniere_colonne,
        )
        for indice, lignes in enumerate(titres):
            centre = (colonnes[indice] + colonnes[indice + 1]) / 2
            depart = haut + (13.5 if len(lignes) == 1 else 9.5)
            for rang, ligne in enumerate(lignes):
                self._ecrire(
                    centre, depart + rang * 8, ligne, taille=7.5, gras=True, alignement="centre",
                    largeur=colonnes[indice + 1] - colonnes[indice] - 3,
                )

        # La grille descend jusqu'au bas de la zone, rangées vides comprises :
        # c'est l'aspect du modèle, et un tableau plein ne se complète pas à la main.
        nombre = max(int((_BAS_TABLEAU - bas_entete) // _HAUTEUR_RANGEE), len(rangees))
        bas = bas_entete + nombre * _HAUTEUR_RANGEE
        self._cadre(colonnes[0], bas_entete, colonnes[-1], bas)
        for x in colonnes[1:-1]:
            self._trait(x, haut, x, bas)
        for rang in range(1, nombre):
            y = bas_entete + rang * _HAUTEUR_RANGEE
            self._trait(colonnes[0], y, colonnes[-1], y)

        for rang, rangee in enumerate(rangees):
            ligne_de_base = bas_entete + rang * _HAUTEUR_RANGEE + 9.6
            centre_designation = (colonnes[2] + colonnes[3]) / 2
            if rangee.mention is not None:
                self._ecrire(
                    centre_designation, ligne_de_base, rangee.mention, taille=7,
                    gras=rangee.gras, alignement="centre", largeur=colonnes[3] - colonnes[2] - 8,
                    couleur=black if rangee.gras else _GRIS_TEXTE,
                )
                continue
            for indice, texte in enumerate(rangee.cellules):
                if not texte:
                    continue
                gauche, droite = colonnes[indice], colonnes[indice + 1]
                if indice == 2:
                    self._ecrire(gauche + 4, ligne_de_base, texte, taille=7, largeur=droite - gauche - 8)
                else:
                    self._ecrire(
                        (gauche + droite) / 2, ligne_de_base, texte, taille=7,
                        alignement="centre", largeur=droite - gauche - 4,
                    )

    def _pied(self) -> None:
        emetteur = self._p.emetteur
        self._ecrire(_GAUCHE + 3, _HAUT_CONTACT, emetteur.contact_libelle, gras=True)
        if emetteur.contact_courriel:
            x_lien = 180.0
            largeur = self._ecrire(
                x_lien, _HAUT_CONTACT, emetteur.contact_courriel, taille=7, couleur=_BLEU_LIEN
            )
            self._c.setStrokeColor(_BLEU_LIEN)
            self._c.setLineWidth(0.4)
            self._c.line(x_lien, _HAUTEUR - _HAUT_CONTACT - 1.2, x_lien + largeur, _HAUTEUR - _HAUT_CONTACT - 1.2)
            self._c.linkURL(
                f"mailto:{emetteur.contact_courriel}",
                (x_lien, _HAUTEUR - _HAUT_CONTACT - 2, x_lien + largeur, _HAUTEUR - _HAUT_CONTACT + 7),
                relative=0,
            )

        # Deux cadres de visa : celui de gauche reste vide, pour le visa du
        # destinataire ou du transporteur ; celui de droite porte le cachet.
        bas = _HAUT_VISAS + 62
        self._cadre(70, _HAUT_VISAS, 185, bas)
        x1, x2 = 290.0, 520.0
        self._cadre(x1, _HAUT_VISAS, x2, bas)
        centre = (x1 + x2) / 2
        haut = _HAUT_VISAS + 5
        if _LOGO.exists():
            largeur_logo, hauteur_logo = 21.9, 14.0
            self._c.drawImage(
                ImageReader(str(_LOGO)), centre - largeur_logo / 2,
                _HAUTEUR - haut - hauteur_logo, width=largeur_logo, height=hauteur_logo,
                preserveAspectRatio=True, mask="auto",
            )
            haut += hauteur_logo + 2
        for indice, ligne in enumerate(_lignes(emetteur.cachet)[:7]):
            self._ecrire(
                centre, haut + 5 + indice * 5.7, ligne, taille=4.8, gras=indice == 0,
                alignement="centre", largeur=x2 - x1 - 10,
            )

        self._trait(70, _HAUT_FILET, 520, _HAUT_FILET)
        for indice, ligne in enumerate(_lignes(emetteur.pied_de_page)[:4]):
            self._ecrire(
                (70 + 520) / 2, _HAUT_FILET + 10 + indice * 8.5, ligne, taille=7,
                alignement="centre", largeur=480,
            )
