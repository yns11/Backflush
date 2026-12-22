#!/usr/bin/env python3
"""Redéploie depuis GitHub, sans copie locale — à lancer DANS le workspace.

Le dépôt est cloné une fois comme « dossier Git » du workspace Databricks. Ce
script, lancé depuis le terminal web, fait alors tout le reste :

    cd /Workspace/Users/<vous>/Backflush
    python3 scripts/redeployer.py

  1. tire la dernière version de la branche depuis GitHub ;
  2. valide puis déploie le bundle (définitions des jobs et de l'application) ;
  3. déploie et redémarre l'application, qui compile elle-même son interface
     (voir app/construire_interface.mjs) ;
  4. avec ``--pipeline``, relance le job d'alimentation.

Aucun poste, aucun Node.js, aucun profil : dans le terminal web, la CLI
Databricks est déjà installée et authentifiée au nom de l'utilisateur.

Variables du bundle
-------------------
Les identifiants Lakebase et l'adresse de notification ne sont pas dans le
dépôt. La première fois, passez-les comme à ``scripts/deploy.sh`` :

    python3 scripts/redeployer.py --var="lakebase_host=..." --var="..."

Elles sont alors enregistrées dans le dossier Git, dans
``.databricks/bundle/<cible>/variable-overrides.json`` — un fichier que Git
ignore, que la CLI relit à chaque commande, et qu'un « pull » ne touche pas.
Les fois suivantes, la commande s'écrit sans argument.

Le script refuse de déployer tant qu'une variable indispensable est vide : un
déploiement réussirait, puis le job de la nuit échouerait faute d'hôte Lakebase.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]

# Clés de ressource du bundle (resources/*.yml), pas les noms affichés.
APPLICATION = "backflush_analytics"
PIPELINE = "backflush_pipeline"

# Variables sans valeur par défaut utilisable : vides, elles donnent un bundle
# valide et une chaîne qui ne fonctionne pas.
VARIABLES_REQUISES = (
    "lakebase_host",
    "lakebase_endpoint",
    "lakebase_branch",
    "lakebase_database_path",
)

PREFIXE_WORKSPACE = "/Workspace"


class Echec(Exception):
    """Arrêt attendu : le message suffit, aucune trace d'appel n'aiderait."""


@dataclass(frozen=True)
class Resultat:
    code: int
    sortie: str = ""
    erreur: str = ""


# (commande, capturer) -> Resultat. Sans capture, la commande écrit directement
# dans le terminal : un déploiement dure plusieurs minutes, on veut le voir avancer.
Executer = Callable[[Sequence[str], bool], Resultat]


def executer_reel(commande: Sequence[str], capturer: bool) -> Resultat:
    try:
        if capturer:
            fini = subprocess.run(commande, capture_output=True, text=True, check=False)
            return Resultat(fini.returncode, fini.stdout, fini.stderr)
        return Resultat(subprocess.run(commande, check=False).returncode)
    except FileNotFoundError:
        raise Echec(
            f"« {commande[0]} » est introuvable.\n"
            "Ce script se lance dans le terminal web du workspace Databricks, où la "
            "CLI est fournie. Depuis un poste, utilisez scripts/deploy.sh ou "
            "scripts\\deploy.cmd."
        ) from None


# ---------------------------------------------------------------------------
# 1. Tirer la dernière version depuis GitHub
# ---------------------------------------------------------------------------
def _dossier_git(racine: Path, executer: Executer) -> dict | None:
    """Description du dossier Git du workspace, ou ``None`` si l'API ne le connaît pas."""
    chemin = str(racine)
    # L'API accepte le chemin avec ou sans le préfixe « /Workspace » selon les
    # versions : on essaie les deux plutôt que de parier.
    candidats = [chemin]
    if chemin.startswith(PREFIXE_WORKSPACE + "/"):
        candidats.append(chemin[len(PREFIXE_WORKSPACE):])
    for candidat in candidats:
        reponse = executer(["databricks", "repos", "get", candidat, "-o", "json"], True)
        if reponse.code != 0:
            continue
        try:
            return json.loads(reponse.sortie)
        except json.JSONDecodeError:
            continue
    return None


def tirer(racine: Path, executer: Executer) -> str:
    """Aligne le dossier sur la tête de sa branche distante. Renvoie un compte rendu."""
    dossier = _dossier_git(racine, executer)
    if dossier and dossier.get("id") and dossier.get("branch"):
        avant = (dossier.get("head_commit_id") or "")[:7]
        mise_a_jour = executer(
            ["databricks", "repos", "update", str(dossier["id"]), "--branch", dossier["branch"]],
            True,
        )
        if mise_a_jour.code != 0:
            raise Echec(
                f"Impossible de tirer la branche « {dossier['branch']} » :\n"
                f"{(mise_a_jour.erreur or mise_a_jour.sortie).strip()}\n"
                "Si des fichiers ont été modifiés à la main dans le dossier Git, "
                "annulez ces modifications depuis la fenêtre Git du workspace, puis relancez."
            )
        apres = ((_dossier_git(racine, executer) or {}).get("head_commit_id") or "")[:7]
        if avant and apres and avant != apres:
            return f"branche {dossier['branch']} : {avant} → {apres}"
        return f"branche {dossier['branch']} : déjà à jour ({apres or avant or 'commit inconnu'})"

    # Dossier Git « avec accès Git en ligne de commande » : l'API des dossiers
    # Git ne le connaît pas, mais git fonctionne directement dedans.
    if (racine / ".git").exists() and shutil.which("git"):
        tirage = executer(["git", "-C", str(racine), "pull", "--ff-only"], True)
        if tirage.code == 0:
            lignes = tirage.sortie.strip().splitlines()
            return lignes[-1] if lignes else "git pull effectué"
        raise Echec(f"« git pull » a échoué :\n{(tirage.erreur or tirage.sortie).strip()}")

    raise Echec(
        f"{racine} n'est pas reconnu comme un dossier Git du workspace.\n"
        "Tirez la dernière version à la main (fenêtre Git du dossier, bouton « Pull »), "
        "puis relancez avec --sans-pull."
    )


# ---------------------------------------------------------------------------
# 2. Variables du bundle
# ---------------------------------------------------------------------------
def fichier_variables(racine: Path, cible: str) -> Path:
    """Fichier que la CLI relit d'elle-même à chaque commande ``bundle``."""
    return racine / ".databricks" / "bundle" / cible / "variable-overrides.json"


def lire_paires(arguments: Sequence[str]) -> dict[str, str]:
    """``["a=1", "b=2,c=3"]`` → ``{"a": "1", "b": "2", "c": "3"}``.

    La CLI accepte plusieurs affectations séparées par des virgules dans un même
    ``--var`` ; on reproduit ce découpage, sinon « b » recevrait « 2,c=3 ».
    """
    paires: dict[str, str] = {}
    for argument in arguments:
        morceaux = argument.split(",")
        if not all("=" in morceau for morceau in morceaux):
            morceaux = [argument]
        for morceau in morceaux:
            nom, separateur, valeur = morceau.partition("=")
            nom = nom.strip()
            if not separateur or not nom:
                raise Echec(f"--var attend « nom=valeur », reçu : « {argument} ».")
            paires[nom] = valeur
    return paires


def enregistrer_variables(racine: Path, cible: str, paires: dict[str, str]) -> Path:
    """Fusionne ``paires`` dans le fichier de variables de la cible."""
    fichier = fichier_variables(racine, cible)
    existantes: dict[str, object] = {}
    if fichier.is_file():
        try:
            existantes = json.loads(fichier.read_text(encoding="utf-8"))
        except json.JSONDecodeError as erreur:
            raise Echec(f"{fichier} n'est pas un JSON valide ({erreur}). Corrigez-le ou supprimez-le.") from None
    existantes.update(paires)
    fichier.parent.mkdir(parents=True, exist_ok=True)
    fichier.write_text(json.dumps(existantes, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return fichier


def variables_manquantes(cible: str, executer: Executer) -> list[str]:
    """Valide le bundle et renvoie les variables indispensables restées vides.

    La résolution est demandée à la CLI elle-même : c'est elle qui arbitre entre
    le fichier de variables, l'environnement et ``databricks.yml``.
    """
    validation = executer(["databricks", "bundle", "validate", "-t", cible, "-o", "json"], True)
    if validation.code != 0:
        raise Echec(
            "Le bundle n'est pas valide :\n" + (validation.erreur or validation.sortie).strip()
        )
    try:
        variables = json.loads(validation.sortie).get("variables") or {}
    except json.JSONDecodeError:
        raise Echec("Sortie inattendue de « databricks bundle validate » :\n" + validation.sortie[:2000]) from None
    return [nom for nom in VARIABLES_REQUISES if not (variables.get(nom) or {}).get("value")]


# ---------------------------------------------------------------------------
# 3. Déployer
# ---------------------------------------------------------------------------
def _etape(titre: str, commande: Sequence[str], executer: Executer) -> None:
    print(f"\n→ {titre}", flush=True)
    resultat = executer(commande, False)
    if resultat.code != 0:
        raise Echec(f"« {' '.join(commande)} » a échoué (code {resultat.code}). Rien n'est lancé après cette étape.")


def deployer(cible: str, avec_pipeline: bool, executer: Executer) -> None:
    _etape("Déploiement du bundle", ["databricks", "bundle", "deploy", "-t", cible], executer)
    _etape(
        "Déploiement et redémarrage de l'application (l'interface est compilée à cette étape)",
        ["databricks", "bundle", "run", APPLICATION, "-t", cible],
        executer,
    )
    if avec_pipeline:
        _etape("Exécution du pipeline", ["databricks", "bundle", "run", PIPELINE, "-t", cible], executer)


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------
def analyser(arguments: Sequence[str]) -> argparse.Namespace:
    analyseur = argparse.ArgumentParser(
        description="Redéploie le bundle et l'application depuis le dossier Git du workspace.",
    )
    analyseur.add_argument("--cible", "-t", default="dev", help="Cible du bundle (défaut : dev).")
    analyseur.add_argument(
        "--var", action="append", default=[], metavar="NOM=VALEUR",
        help="Variable du bundle. Enregistrée pour les fois suivantes ; à ne passer qu'une fois.",
    )
    analyseur.add_argument(
        "--pipeline", action="store_true",
        help="Relance aussi le job d'alimentation après le déploiement.",
    )
    analyseur.add_argument(
        "--sans-pull", action="store_true",
        help="Déploie le dossier tel qu'il est, sans tirer GitHub.",
    )
    return analyseur.parse_args(arguments)


def _relancer(arguments: Sequence[str]) -> None:  # pragma: no cover - remplace le processus
    os.execv(sys.executable, [sys.executable, str(Path(__file__).resolve()), *arguments])


def principal(
    arguments: Sequence[str],
    *,
    racine: Path = RACINE,
    executer: Executer = executer_reel,
    relancer: Callable[[Sequence[str]], None] = _relancer,
) -> None:
    options = analyser(arguments)
    os.chdir(racine)

    if not options.sans_pull:
        print("→ Récupération de la dernière version depuis GitHub", flush=True)
        print("  " + tirer(racine, executer), flush=True)
        # Le tirage a pu modifier ce script : la suite s'exécute avec la version
        # qui vient d'arriver, pas avec celle déjà chargée en mémoire.
        relancer([*arguments, "--sans-pull"])
        return

    if options.var:
        fichier = enregistrer_variables(racine, options.cible, lire_paires(options.var))
        print(f"✓ Variables enregistrées dans {fichier.relative_to(racine)}", flush=True)

    print(f"\n→ Validation du bundle (cible : {options.cible})", flush=True)
    manquantes = variables_manquantes(options.cible, executer)
    if manquantes:
        exemple = " ".join(f'--var="{nom}=..."' for nom in manquantes)
        raise Echec(
            "Variables indispensables non renseignées : " + ", ".join(manquantes) + ".\n"
            "Passez-les une fois, elles seront enregistrées pour les déploiements suivants :\n"
            f"  python3 scripts/redeployer.py {exemple}\n"
            "Ce sont les mêmes valeurs que celles passées jusqu'ici à scripts/deploy."
        )

    deployer(options.cible, options.pipeline, executer)

    print("\n✓ Redéployé.", flush=True)
    if not options.pipeline:
        print(
            "  Le pipeline n'a pas été relancé : les données restent celles de la dernière "
            "exécution. Ajoutez --pipeline si la livraison modifie le modèle ou les jobs.",
            flush=True,
        )


def main() -> None:
    try:
        principal(sys.argv[1:])
    except Echec as echec:
        print(f"\n✗ {echec}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
