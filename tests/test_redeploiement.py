"""Redéploiement sans copie locale : depuis un dossier Git du workspace.

Deux pièces sont testées ici.

``scripts/redeployer.py`` enchaîne tirage, validation et déploiement. On lui
substitue un faux terminal : ce qui compte est l'ordre des commandes et, surtout,
ce qu'il refuse de lancer — un déploiement avec des variables Lakebase vides
réussit, et c'est le job de la nuit qui échoue.

``app/construire_interface.mjs`` fait compiler l'interface par Databricks Apps.
Sa règle tient en une ligne — ne jamais laisser servir une interface qui ne
correspond pas aux sources déployées — et se vérifie avec un faux ``npm``.

Ce que ces tests ne prouvent pas : le comportement de la plateforme elle-même
(exécution de ``npm run build`` au déploiement, accès au registre npm, terminal
web). Rien de cela n'est joignable depuis une suite de tests.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE / ".claude" / "skills" / "databricks-livraison"))

from verifier_bundle import verifier  # noqa: E402 — le chemin doit précéder l'import


def _charger_script():
    specification = importlib.util.spec_from_file_location(
        "redeployer", RACINE / "scripts" / "redeployer.py"
    )
    module = importlib.util.module_from_spec(specification)
    sys.modules["redeployer"] = module  # avant l'exécution : @dataclass en a besoin
    specification.loader.exec_module(module)
    return module


redeployer = _charger_script()
Resultat = redeployer.Resultat
Echec = redeployer.Echec


class FauxTerminal:
    """Enregistre les commandes et répond selon leur préfixe."""

    def __init__(self, *reponses: tuple[list[str], object]) -> None:
        self.appels: list[list[str]] = []
        self._reponses = list(reponses)

    def __call__(self, commande, capturer):
        self.appels.append(list(commande))
        for prefixe, reponse in self._reponses:
            if list(commande[: len(prefixe)]) == prefixe:
                return reponse(commande) if callable(reponse) else reponse
        return Resultat(0)

    def lancees(self, *prefixe: str) -> list[list[str]]:
        return [appel for appel in self.appels if appel[: len(prefixe)] == list(prefixe)]


def _validation(**valeurs: str) -> Resultat:
    """Sortie de ``bundle validate -o json`` : une valeur vide y est absente."""
    variables = {
        nom: ({"value": valeur} if valeur else {"default": ""})
        for nom, valeur in valeurs.items()
    }
    return Resultat(0, json.dumps({"variables": variables}))


COMPLETES = dict.fromkeys(redeployer.VARIABLES_REQUISES, "renseignée")


# ---------------------------------------------------------------------------
# Tirage
# ---------------------------------------------------------------------------
class TestTirage:
    DOSSIER = Path("/Workspace/Users/quelquun@exemple.fr/Backflush")

    def test_tire_la_branche_courante_du_dossier(self) -> None:
        tetes = iter(["aaaaaaa1111", "bbbbbbb2222"])
        terminal = FauxTerminal(
            (["databricks", "repos", "get"], lambda _: Resultat(0, json.dumps(
                {"id": 42, "branch": "principale", "head_commit_id": next(tetes)}))),
        )

        compte_rendu = redeployer.tirer(self.DOSSIER, terminal)

        assert terminal.lancees("databricks", "repos", "update") == [
            ["databricks", "repos", "update", "42", "--branch", "principale"]
        ]
        assert "aaaaaaa → bbbbbbb" in compte_rendu

    def test_signale_un_dossier_deja_a_jour(self) -> None:
        terminal = FauxTerminal(
            (["databricks", "repos", "get"], Resultat(0, json.dumps(
                {"id": 42, "branch": "principale", "head_commit_id": "aaaaaaa1111"}))),
        )
        assert "déjà à jour" in redeployer.tirer(self.DOSSIER, terminal)

    def test_essaie_le_chemin_sans_le_prefixe_workspace(self) -> None:
        def repondre(commande):
            if commande[3].startswith("/Workspace"):
                return Resultat(1, erreur="RESOURCE_DOES_NOT_EXIST")
            return Resultat(0, json.dumps({"id": 7, "branch": "b", "head_commit_id": "c" * 40}))

        terminal = FauxTerminal((["databricks", "repos", "get"], repondre))
        redeployer.tirer(self.DOSSIER, terminal)

        assert terminal.appels[1][3] == "/Users/quelquun@exemple.fr/Backflush"
        assert terminal.lancees("databricks", "repos", "update")

    def test_un_tirage_refuse_arrete_tout(self) -> None:
        terminal = FauxTerminal(
            (["databricks", "repos", "get"], Resultat(0, json.dumps({"id": 1, "branch": "b"}))),
            (["databricks", "repos", "update"], Resultat(1, erreur="conflit sur app/main.py")),
        )
        with pytest.raises(Echec, match=r"conflit sur app/main\.py"):
            redeployer.tirer(self.DOSSIER, terminal)

    def test_dossier_inconnu_renvoie_vers_le_tirage_manuel(self, tmp_path: Path) -> None:
        terminal = FauxTerminal((["databricks", "repos", "get"], Resultat(1)))
        with pytest.raises(Echec, match="--sans-pull"):
            redeployer.tirer(tmp_path, terminal)

    def test_dossier_avec_git_en_ligne_de_commande(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """L'API des dossiers Git ne connaît pas ces dossiers ; git, si."""
        (tmp_path / ".git").mkdir()
        monkeypatch.setattr(redeployer.shutil, "which", lambda _: "/usr/bin/git")
        terminal = FauxTerminal(
            (["databricks", "repos", "get"], Resultat(1)),
            (["git"], Resultat(0, "Updating a..b\nFast-forward\n")),
        )

        assert redeployer.tirer(tmp_path, terminal) == "Fast-forward"
        assert terminal.lancees("git") == [["git", "-C", str(tmp_path), "pull", "--ff-only"]]


# ---------------------------------------------------------------------------
# Variables
# ---------------------------------------------------------------------------
class TestVariables:
    def test_une_affectation_par_argument(self) -> None:
        assert redeployer.lire_paires(["a=1", "b=projects/x/branches/y"]) == {
            "a": "1", "b": "projects/x/branches/y",
        }

    def test_plusieurs_affectations_separees_par_des_virgules(self) -> None:
        """Même découpage que la CLI, sinon « a » recevrait « 1,b=2 »."""
        assert redeployer.lire_paires(["a=1,b=2"]) == {"a": "1", "b": "2"}

    def test_une_valeur_peut_contenir_un_signe_egal_ou_une_virgule(self) -> None:
        assert redeployer.lire_paires(["filtre=a=b"]) == {"filtre": "a=b"}
        assert redeployer.lire_paires(["liste=1,5"]) == {"liste": "1,5"}

    @pytest.mark.parametrize("argument", ["sans_valeur", "=orpheline"])
    def test_une_affectation_mal_formee_est_refusee(self, argument: str) -> None:
        with pytest.raises(Echec, match="nom=valeur"):
            redeployer.lire_paires([argument])

    def test_l_enregistrement_fusionne_sans_rien_perdre(self, tmp_path: Path) -> None:
        redeployer.enregistrer_variables(tmp_path, "dev", {"a": "1", "b": "2"})
        fichier = redeployer.enregistrer_variables(tmp_path, "dev", {"b": "3", "c": "4"})

        assert fichier == tmp_path / ".databricks" / "bundle" / "dev" / "variable-overrides.json"
        assert json.loads(fichier.read_text(encoding="utf-8")) == {"a": "1", "b": "3", "c": "4"}

    def test_chaque_cible_a_son_fichier(self, tmp_path: Path) -> None:
        redeployer.enregistrer_variables(tmp_path, "dev", {"a": "1"})
        redeployer.enregistrer_variables(tmp_path, "prod", {"a": "2"})
        assert json.loads(redeployer.fichier_variables(tmp_path, "dev").read_text()) == {"a": "1"}

    def test_un_fichier_corrompu_est_signale_pas_ecrase(self, tmp_path: Path) -> None:
        fichier = redeployer.fichier_variables(tmp_path, "dev")
        fichier.parent.mkdir(parents=True)
        fichier.write_text("{ pas du json", encoding="utf-8")

        with pytest.raises(Echec, match="JSON valide"):
            redeployer.enregistrer_variables(tmp_path, "dev", {"a": "1"})
        assert fichier.read_text(encoding="utf-8") == "{ pas du json"

    def test_les_variables_vides_sont_reperees(self) -> None:
        valeurs = {**COMPLETES, "lakebase_host": "", "lakebase_branch": ""}
        terminal = FauxTerminal((["databricks", "bundle", "validate"], _validation(**valeurs)))

        assert redeployer.variables_manquantes("dev", terminal) == ["lakebase_host", "lakebase_branch"]
        assert terminal.appels == [["databricks", "bundle", "validate", "-t", "dev", "-o", "json"]]

    def test_un_bundle_invalide_montre_le_message_de_la_cli(self) -> None:
        terminal = FauxTerminal(
            (["databricks", "bundle", "validate"], Resultat(1, erreur="Error: variable zz is not defined")),
        )
        with pytest.raises(Echec, match="variable zz is not defined"):
            redeployer.variables_manquantes("dev", terminal)


# ---------------------------------------------------------------------------
# Enchaînement
# ---------------------------------------------------------------------------
class TestEnchainement:
    @staticmethod
    def _lancer(tmp_path: Path, arguments: list[str], terminal: FauxTerminal) -> list[list[str]]:
        relances: list[list[str]] = []
        redeployer.principal(
            arguments, racine=tmp_path, executer=terminal, relancer=lambda a: relances.append(list(a)),
        )
        return relances

    def test_apres_le_tirage_le_script_se_relance(self, tmp_path: Path) -> None:
        """Le tirage a pu modifier le script : la suite appartient à sa nouvelle version."""
        terminal = FauxTerminal(
            (["databricks", "repos", "get"], Resultat(0, json.dumps({"id": 1, "branch": "b"}))),
        )
        relances = self._lancer(tmp_path, ["--pipeline"], terminal)

        assert relances == [["--pipeline", "--sans-pull"]]
        assert not terminal.lancees("databricks", "bundle")

    def test_deroulement_nominal(self, tmp_path: Path) -> None:
        terminal = FauxTerminal((["databricks", "bundle", "validate"], _validation(**COMPLETES)))
        self._lancer(tmp_path, ["--sans-pull"], terminal)

        assert terminal.appels == [
            ["databricks", "bundle", "validate", "-t", "dev", "-o", "json"],
            ["databricks", "bundle", "deploy", "-t", "dev"],
            ["databricks", "bundle", "run", "backflush_analytics", "-t", "dev"],
        ]

    def test_le_pipeline_ne_part_que_sur_demande(self, tmp_path: Path) -> None:
        terminal = FauxTerminal((["databricks", "bundle", "validate"], _validation(**COMPLETES)))
        self._lancer(tmp_path, ["--sans-pull", "--pipeline", "--cible", "prod"], terminal)

        assert terminal.appels[-1] == ["databricks", "bundle", "run", "backflush_pipeline", "-t", "prod"]
        assert all("prod" in appel for appel in terminal.appels)

    def test_rien_n_est_deploye_avec_des_variables_vides(self, tmp_path: Path) -> None:
        terminal = FauxTerminal(
            (["databricks", "bundle", "validate"], _validation(**{**COMPLETES, "lakebase_host": ""})),
        )
        with pytest.raises(Echec, match='--var="lakebase_host=') as echec:
            self._lancer(tmp_path, ["--sans-pull"], terminal)

        assert "lakebase_endpoint" not in str(echec.value)
        assert not terminal.lancees("databricks", "bundle", "deploy")
        assert not terminal.lancees("databricks", "bundle", "run")

    def test_les_variables_sont_enregistrees_avant_la_validation(self, tmp_path: Path) -> None:
        vues: list[dict] = []

        def valider(_):
            vues.append(json.loads(redeployer.fichier_variables(tmp_path, "dev").read_text()))
            return _validation(**COMPLETES)

        terminal = FauxTerminal((["databricks", "bundle", "validate"], valider))
        self._lancer(tmp_path, ["--sans-pull", "--var=lakebase_host=ep-test", "--var", "a=1,b=2"], terminal)

        assert vues == [{"lakebase_host": "ep-test", "a": "1", "b": "2"}]

    def test_un_deploiement_en_echec_ne_redemarre_pas_l_application(self, tmp_path: Path) -> None:
        terminal = FauxTerminal(
            (["databricks", "bundle", "validate"], _validation(**COMPLETES)),
            (["databricks", "bundle", "deploy"], Resultat(1)),
        )
        with pytest.raises(Echec, match="bundle deploy"):
            self._lancer(tmp_path, ["--sans-pull"], terminal)
        assert not terminal.lancees("databricks", "bundle", "run")

    def test_sans_cli_le_message_dit_ou_lancer_le_script(self) -> None:
        with pytest.raises(Echec, match="terminal web"):
            redeployer.executer_reel(["commande-qui-n-existe-pas-xyz"], True)


# ---------------------------------------------------------------------------
# Le script et le bundle disent la même chose
# ---------------------------------------------------------------------------
class TestAccordAvecLeBundle:
    BUNDLE = yaml.safe_load((RACINE / "databricks.yml").read_text(encoding="utf-8"))

    # Vides par défaut, mais dont l'absence ne casse rien : la première est fixée
    # par cible, la seconde ne fait que priver des alertes par e-mail.
    FACULTATIVES = frozenset({"app_service_principal", "notification_email"})

    def test_les_variables_requises_existent_et_sont_vides_par_defaut(self) -> None:
        for nom in redeployer.VARIABLES_REQUISES:
            assert self.BUNDLE["variables"][nom]["default"] == "", nom

    def test_toute_variable_vide_par_defaut_est_classee(self) -> None:
        """Une nouvelle variable sans défaut doit être déclarée requise ou facultative."""
        vides = {nom for nom, v in self.BUNDLE["variables"].items() if v.get("default") == ""}
        assert vides == set(redeployer.VARIABLES_REQUISES) | self.FACULTATIVES

    def test_les_cles_de_ressource_existent(self) -> None:
        ressources: dict[str, set[str]] = {"apps": set(), "jobs": set()}
        for fichier in (RACINE / "resources").glob("*.yml"):
            contenu = yaml.safe_load(fichier.read_text(encoding="utf-8")).get("resources") or {}
            for genre in ressources:
                ressources[genre] |= set(contenu.get(genre) or {})

        assert redeployer.APPLICATION in ressources["apps"]
        assert redeployer.PIPELINE in ressources["jobs"]

    def test_dev_copie_les_fichiers_meme_depuis_le_workspace(self) -> None:
        """Sans cela, la CLI y passe en « in-place » : le job lirait le dossier Git."""
        assert self.BUNDLE["targets"]["dev"]["workspace"]["sync_mode"] == "overwrite"

    def test_le_fichier_de_variables_ne_peut_pas_etre_versionne(self) -> None:
        ignore = (RACINE / ".gitignore").read_text(encoding="utf-8").splitlines()
        assert ".databricks/" in ignore


# ---------------------------------------------------------------------------
# Compilation de l'interface par la plateforme
# ---------------------------------------------------------------------------
class TestContratAvecDatabricksApps:
    APP = RACINE / "app"

    def test_la_plateforme_lance_le_script_de_compilation(self) -> None:
        paquet = json.loads((self.APP / "package.json").read_text(encoding="utf-8"))
        assert paquet["scripts"]["build"] == "node construire_interface.mjs"
        assert (self.APP / "construire_interface.mjs").is_file()

    def test_le_paquet_racine_n_a_aucune_dependance(self) -> None:
        """« npm install » à la racine ne doit rien avoir à télécharger."""
        paquet = json.loads((self.APP / "package.json").read_text(encoding="utf-8"))
        assert not paquet.get("dependencies") and not paquet.get("devDependencies")

    def test_chaque_compilation_inscrit_son_empreinte(self) -> None:
        paquet = json.loads((self.APP / "client" / "package.json").read_text(encoding="utf-8"))
        assert paquet["scripts"]["build"].endswith("&& node inscrire_empreinte.mjs")

    def test_le_verrou_des_dependances_est_fourni(self) -> None:
        assert (self.APP / "client" / "package-lock.json").is_file()

    def test_la_commande_python_reste_definie(self) -> None:
        """Sans `command`, un package.json fait démarrer « npm run start »."""
        manifeste = yaml.safe_load((self.APP / "app.yaml").read_text(encoding="utf-8"))
        assert manifeste["command"][0] == "uvicorn"


class TestVerificateur:
    """Les deux pièges ajoutés au vérificateur, sur des dépôts miniatures."""

    @staticmethod
    def _depot(tmp_path: Path, *, commande: bool, paquet: dict | None) -> Path:
        (tmp_path / "resources").mkdir()
        (tmp_path / "app" / "dist").mkdir(parents=True)
        (tmp_path / "app" / "main.py").write_text("app = None\n", encoding="utf-8")
        (tmp_path / ".gitignore").write_text("app/dist/\n", encoding="utf-8")
        (tmp_path / "databricks.yml").write_text(
            "bundle: {name: essai}\nsync: {include: ['app/dist/**']}\n", encoding="utf-8")
        (tmp_path / "resources" / "app.yml").write_text(
            "resources: {apps: {essai: {name: essai, source_code_path: ../app}}}\n", encoding="utf-8")
        (tmp_path / "app" / "app.yaml").write_text(
            "command: [uvicorn, 'main:app']\n" if commande else "env: []\n", encoding="utf-8")
        if paquet is not None:
            (tmp_path / "app" / "package.json").write_text(json.dumps(paquet), encoding="utf-8")
        return tmp_path

    def test_package_json_sans_commande_est_bloquant(self, tmp_path: Path) -> None:
        depot = self._depot(tmp_path, commande=False, paquet={"scripts": {}})
        assert any(a.bloquant and "npm run start" in a.quoi for a in verifier(depot))

    def test_script_de_compilation_introuvable_est_bloquant(self, tmp_path: Path) -> None:
        depot = self._depot(tmp_path, commande=True, paquet={"scripts": {"build": "node absent.mjs"}})
        assert any(a.bloquant and "absent.mjs" in a.quoi for a in verifier(depot))

    def test_artefact_sans_compilation_cote_plateforme_est_signale(self, tmp_path: Path) -> None:
        depot = self._depot(tmp_path, commande=True, paquet=None)
        signalements = [a for a in verifier(depot) if "dossier Git" in a.symptome]
        assert signalements and not signalements[0].bloquant

    def test_application_qui_compile_elle_meme_n_est_pas_signalee(self, tmp_path: Path) -> None:
        depot = self._depot(tmp_path, commande=True, paquet={"scripts": {"build": "node faire.mjs"}})
        (depot / "app" / "faire.mjs").write_text("", encoding="utf-8")
        assert verifier(depot) == []


# ---------------------------------------------------------------------------
# construire_interface.mjs, avec un faux npm
# ---------------------------------------------------------------------------
NODE = shutil.which("node")
besoin_de_node = pytest.mark.skipif(
    NODE is None or os.name == "nt", reason="Node.js absent, ou faux npm en shell indisponible"
)

FAUX_NPM = """#!/usr/bin/env bash
# Faux npm : note ses appels, et « compile » selon $COMPILATION.
echo "$*" >> "$JOURNAL_NPM"
case "$1" in
  ci|install) exit "${CODE_INSTALLATION:-0}" ;;
  run)
    case "${COMPILATION:-ok}" in
      echec) exit 1 ;;
      sans_index) node inscrire_empreinte.mjs >/dev/null ;;
      sans_empreinte) mkdir -p ../server/static && echo neuf > ../server/static/index.html ;;
      ok) mkdir -p ../server/static && echo neuf > ../server/static/index.html \\
          && node inscrire_empreinte.mjs >/dev/null ;;
    esac ;;
esac
"""


@besoin_de_node
class TestCompilationAuDeploiement:
    @pytest.fixture
    def app(self, tmp_path: Path) -> Path:
        """Copie minimale de app/ : les deux scripts réels, des sources factices."""
        app = tmp_path / "app"
        (app / "client" / "src").mkdir(parents=True)
        shutil.copy(RACINE / "app" / "construire_interface.mjs", app)
        for script in ("empreinte.mjs", "inscrire_empreinte.mjs"):
            shutil.copy(RACINE / "app" / "client" / script, app / "client")
        (app / "client" / "package.json").write_text("{}", encoding="utf-8")
        (app / "client" / "package-lock.json").write_text("{}", encoding="utf-8")
        (app / "client" / "src" / "main.tsx").write_text("export const version = 1\n", encoding="utf-8")

        npm = tmp_path / "bin" / "npm"
        npm.parent.mkdir()
        npm.write_text(FAUX_NPM, encoding="utf-8")
        npm.chmod(npm.stat().st_mode | stat.S_IEXEC)
        return app

    @staticmethod
    def _node(app: Path, *arguments: str, dossier: str = ".", **environnement: str):
        return subprocess.run(
            [NODE, *arguments], cwd=app / dossier, capture_output=True, text=True, check=False,
            env={
                **os.environ,
                "PATH": f"{app.parent / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "JOURNAL_NPM": str(app.parent / "npm.log"),
                **environnement,
            },
        )

    def _construire(self, app: Path, **environnement: str):
        return self._node(app, "construire_interface.mjs", **environnement)

    @staticmethod
    def _appels_npm(app: Path) -> list[str]:
        journal = app.parent / "npm.log"
        return journal.read_text(encoding="utf-8").splitlines() if journal.is_file() else []

    @staticmethod
    def _interface(app: Path) -> Path:
        return app / "server" / "static" / "index.html"

    def test_sans_interface_la_plateforme_compile(self, app: Path) -> None:
        resultat = self._construire(app)

        assert resultat.returncode == 0, resultat.stderr
        assert self._appels_npm(app) == ["ci --include=dev --no-fund --no-audit", "run build"]
        assert self._interface(app).read_text() == "neuf\n"

    def test_interface_a_jour_rien_n_est_lance(self, app: Path) -> None:
        """Le déploiement depuis un poste ne doit dépendre ni du registre npm ni du temps."""
        self._construire(app)
        (app.parent / "npm.log").unlink()

        resultat = self._construire(app)

        assert resultat.returncode == 0
        assert "rien à faire" in resultat.stdout
        assert self._appels_npm(app) == []

    def test_interface_d_une_autre_version_est_recompilee(self, app: Path) -> None:
        self._construire(app)
        self._interface(app).write_text("ancien\n", encoding="utf-8")
        (app / "client" / "src" / "main.tsx").write_text("export const version = 2\n", encoding="utf-8")
        (app.parent / "npm.log").unlink()

        resultat = self._construire(app)

        assert resultat.returncode == 0, resultat.stderr
        assert "autres sources" in resultat.stdout
        assert self._interface(app).read_text() == "neuf\n"

    @pytest.mark.parametrize(
        ("environnement", "raison"),
        [
            ({"CODE_INSTALLATION": "1"}, "installation des dépendances"),
            ({"COMPILATION": "echec"}, "la compilation a échoué"),
            ({"COMPILATION": "sans_index"}, "index.html est absent"),
            ({"COMPILATION": "sans_empreinte"}, "empreinte inscrite"),
        ],
    )
    def test_un_echec_ne_laisse_aucune_interface_perimee(
        self, app: Path, environnement: dict[str, str], raison: str
    ) -> None:
        """Mieux vaut un déploiement en échec qu'une interface de la version précédente."""
        self._construire(app)
        (app / "client" / "src" / "main.tsx").write_text("export const version = 2\n", encoding="utf-8")

        resultat = self._construire(app, **environnement)

        assert resultat.returncode == 1
        assert raison in resultat.stderr
        assert not (app / "server" / "static").exists()

    def test_sans_verrou_on_retombe_sur_npm_install(self, app: Path) -> None:
        (app / "client" / "package-lock.json").unlink()
        self._construire(app)
        assert self._appels_npm(app)[0].startswith("install --include=dev")

    # --- l'empreinte elle-même ------------------------------------------------
    def _empreinte(self, app: Path) -> str:
        resultat = self._node(
            app, "--input-type=module", "-e",
            "import { empreinteSources } from './empreinte.mjs'; console.log(empreinteSources())",
            dossier="client",
        )
        assert resultat.returncode == 0, resultat.stderr
        return resultat.stdout.strip()

    def test_l_empreinte_est_stable(self, app: Path) -> None:
        assert self._empreinte(app) == self._empreinte(app)
        assert len(self._empreinte(app)) == 64

    def test_l_empreinte_suit_le_contenu_et_le_nom_des_sources(self, app: Path) -> None:
        source = app / "client" / "src" / "main.tsx"
        depart = self._empreinte(app)

        source.write_text("export const version = 2\n", encoding="utf-8")
        modifiee = self._empreinte(app)
        source.rename(source.with_name("index.tsx"))
        renommee = self._empreinte(app)

        assert len({depart, modifiee, renommee}) == 3

    def test_l_empreinte_ignore_ce_qui_n_est_jamais_televerse(self, app: Path) -> None:
        """Sinon elle différerait entre le poste et le conteneur, à chaque déploiement."""
        depart = self._empreinte(app)
        client = app / "client"
        (client / "node_modules" / "paquet").mkdir(parents=True)
        (client / "node_modules" / "paquet" / "index.js").write_text("x", encoding="utf-8")
        (client / "src" / ".DS_Store").write_text("x", encoding="utf-8")
        (client / "src" / "tsconfig.tsbuildinfo").write_text("x", encoding="utf-8")

        assert self._empreinte(app) == depart


# ---------------------------------------------------------------------------
# Le script réel, de bout en bout, face à une fausse CLI
# ---------------------------------------------------------------------------
FAUSSE_CLI = '''#!{python}
"""Fausse CLI Databricks : note ses appels et répond le strict nécessaire."""
import json, os, pathlib, sys

arguments = sys.argv[1:]
with open(os.environ["JOURNAL_CLI"], "a", encoding="utf-8") as journal:
    journal.write(" ".join(arguments) + "\\n")

if arguments[:2] == ["repos", "get"]:
    print(json.dumps({{"id": 99, "branch": "principale", "head_commit_id": "abcdef0123"}}))
elif arguments[:2] == ["bundle", "validate"]:
    # Comme la vraie CLI : les variables viennent du fichier du dossier courant.
    fichier = pathlib.Path(".databricks/bundle/dev/variable-overrides.json")
    lues = json.loads(fichier.read_text(encoding="utf-8")) if fichier.is_file() else {{}}
    print(json.dumps({{"variables": {{nom: {{"value": valeur}} for nom, valeur in lues.items()}}}}))
'''


@pytest.mark.skipif(os.name == "nt", reason="fausse CLI lancée par son shebang")
class TestDeBoutEnBout:
    @pytest.fixture
    def dossier(self, tmp_path: Path) -> Path:
        """Un « dossier Git » réduit au script, et une fausse CLI dans le PATH."""
        (tmp_path / "depot" / "scripts").mkdir(parents=True)
        shutil.copy(RACINE / "scripts" / "redeployer.py", tmp_path / "depot" / "scripts")
        cli = tmp_path / "bin" / "databricks"
        cli.parent.mkdir()
        cli.write_text(FAUSSE_CLI.format(python=sys.executable), encoding="utf-8")
        cli.chmod(cli.stat().st_mode | stat.S_IEXEC)
        return tmp_path

    @staticmethod
    def _lancer(dossier: Path, *arguments: str):
        resultat = subprocess.run(
            [sys.executable, str(dossier / "depot" / "scripts" / "redeployer.py"), *arguments],
            # Lancé d'ailleurs que de la racine du dossier : le script s'y place seul.
            cwd=dossier, capture_output=True, text=True, check=False,
            env={
                **os.environ,
                "PATH": f"{dossier / 'bin'}{os.pathsep}{os.environ['PATH']}",
                "JOURNAL_CLI": str(dossier / "cli.log"),
            },
        )
        journal = dossier / "cli.log"
        appels = journal.read_text(encoding="utf-8").splitlines() if journal.is_file() else []
        journal.unlink(missing_ok=True)
        return resultat, appels

    def test_premiere_fois_sans_variables_rien_n_est_deploye(self, dossier: Path) -> None:
        resultat, appels = self._lancer(dossier)

        assert resultat.returncode == 1
        assert "lakebase_host" in resultat.stderr and "Traceback" not in resultat.stderr
        assert not [appel for appel in appels if appel.startswith(("bundle deploy", "bundle run"))]

    def test_les_variables_passees_une_fois_servent_ensuite(self, dossier: Path) -> None:
        variables = [f"--var={nom}=valeur" for nom in redeployer.VARIABLES_REQUISES]

        premier, appels_premier = self._lancer(dossier, *variables)
        second, appels_second = self._lancer(dossier, "--pipeline")

        assert premier.returncode == 0, premier.stderr
        racine = str((dossier / "depot").resolve())
        assert appels_premier == [
            f"repos get {racine} -o json",
            "repos update 99 --branch principale",
            f"repos get {racine} -o json",
            "bundle validate -t dev -o json",
            "bundle deploy -t dev",
            "bundle run backflush_analytics -t dev",
        ]
        assert second.returncode == 0, second.stderr
        assert appels_second[-3:] == [
            "bundle deploy -t dev",
            "bundle run backflush_analytics -t dev",
            "bundle run backflush_pipeline -t dev",
        ]
