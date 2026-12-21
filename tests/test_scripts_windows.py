"""Garde-fou sur les scripts PowerShell livrés avec le dépôt.

Windows PowerShell 5.1 — celui des postes d'entreprise — lit un ``.ps1`` sans
marque d'ordre d'octets (BOM) dans la page de code ANSI du poste, pas en UTF-8.
Le « ✓ » d'un message s'y décode en trois caractères dont un guillemet courbe,
que PowerShell traite comme un guillemet droit : la chaîne se ferme au milieu
et le script entier est refusé à l'analyse, avant d'avoir exécuté une ligne.

Le BOM lève l'ambiguïté pour toutes les versions de PowerShell. Il est
invisible dans un éditeur et se perd facilement : ce test le rend obligatoire.
"""

from __future__ import annotations

from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
_BOM = b"\xef\xbb\xbf"
#: Ce que PowerShell accepte comme délimiteur de chaîne, en plus de " et '.
_GUILLEMETS_COURBES = "\u201c\u201d\u201e\u2018\u2019\u201a\u201b"


def _scripts_powershell() -> list[Path]:
    return sorted(_SCRIPTS.glob("*.ps1"))


def test_des_scripts_powershell_sont_livres() -> None:
    assert _scripts_powershell(), "aucun .ps1 trouvé : le garde-fou ne garderait plus rien"


@pytest.mark.parametrize("script", _scripts_powershell(), ids=lambda chemin: chemin.name)
def test_un_script_powershell_commence_par_un_bom_utf8(script: Path) -> None:
    contenu = script.read_bytes()
    assert contenu.startswith(_BOM), (
        f"{script.name} n'a pas de BOM UTF-8 : Windows PowerShell 5.1 le lirait "
        "en ANSI et refuserait de l'analyser dès qu'il contient un « ✓ » ou un tiret long."
    )
    # Le reste doit être de l'UTF-8 valide, sans second BOM.
    texte = contenu[len(_BOM):].decode("utf-8")
    assert not texte.startswith("\ufeff")


@pytest.mark.parametrize("script", _scripts_powershell(), ids=lambda chemin: chemin.name)
def test_un_script_powershell_n_ecrit_pas_de_guillemet_courbe(script: Path) -> None:
    """Un guillemet courbe ouvre ou ferme une chaîne : jamais voulu dans le code."""
    texte = script.read_bytes().decode("utf-8-sig")
    fautifs = [
        (numero, ligne.strip())
        for numero, ligne in enumerate(texte.splitlines(), start=1)
        if any(caractere in ligne for caractere in _GUILLEMETS_COURBES)
    ]
    assert not fautifs, f"{script.name} : guillemets courbes aux lignes {fautifs}"
