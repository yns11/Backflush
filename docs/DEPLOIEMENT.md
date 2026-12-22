# Déploiement

## 0. Prérequis

| Élément | Détail |
|---|---|
| CLI Databricks | ≥ 0.288 — `databricks -v` |
| Node.js | ≥ 20, pour compiler le frontend |
| Projet Lakebase | Une instance avec une branche et un endpoint actifs |
| Unity Catalog | `USE CATALOG`, `USE SCHEMA`, `CREATE TABLE` sur le schéma cible ; `SELECT` sur les tables bronze et silver |
| Tables silver requises | `silver_bom`, `silver_base_article`, `produits_fabriques` (colonnes `ref_parent`, `item_name`, `type`, `ligne_de_prod` — source du **périmètre**) |
| Endpoint de serving | Un modèle de fondation accessible, pour l'assistant IA |

### Contrôle préalable

```bash
python .claude/skills/databricks-livraison/verifier_bundle.py .
```

Lecture seule, moins d'une seconde. Il détecte les défauts qui passent
`bundle validate`, se déploient sans un message, puis se manifestent par un
symptôme désignant la mauvaise cause — c'est ce qui a coûté le plus de temps sur
ce projet. Le même contrôle tourne dans la suite de tests
(`tests/test_bundle_livrable.py`) ; le catalogue complet des pièges est dans
`.claude/skills/databricks-livraison/SKILL.md`.

## 1. Relever les identifiants Lakebase

Toutes ces commandes prennent **un seul argument** : le chemin de ressource du
parent. Un nom court est refusé (`No API found for 'GET /postgres/<nom>/...'`).

```bash
databricks postgres list-projects  --profile <PROFIL>
databricks postgres list-branches  projects/<PROJET> --profile <PROFIL>
databricks postgres list-databases projects/<PROJET>/branches/<BRANCHE> --profile <PROFIL>
databricks postgres list-endpoints projects/<PROJET>/branches/<BRANCHE> --profile <PROFIL>
databricks postgres get-endpoint   projects/<PROJET>/branches/<BRANCHE>/endpoints/<ENDPOINT> \
  --profile <PROFIL> -o json | jq -r '.status.hosts.host'
```

Chaque niveau donne le chemin du suivant : `list-projects` retourne
`projects/backflush`, que l'on passe à `list-branches`, qui retourne
`projects/backflush/branches/production`, et ainsi de suite.

Quatre valeurs à conserver :

| Variable | Forme attendue |
|---|---|
| `lakebase_host` | `ep-….database.<region>.cloud.databricks.com` |
| `lakebase_endpoint` | `projects/<PROJET>/branches/<BRANCHE>/endpoints/<ENDPOINT>` |
| `lakebase_branch` | `projects/<PROJET>/branches/<BRANCHE>` |
| `lakebase_database_path` | `projects/<PROJET>/branches/<BRANCHE>/databases/<BASE>` |

> **Ce sont des chemins de ressource complets, pas des noms courts.** Passer le
> seul nom du projet à la ressource de l'application fait échouer le déploiement
> avec `Database instance <nom> does not exist` — voir §7.
>
> Le nom de la base est souvent **tireté** (`databricks-postgres`) là où le nom
> Postgres est souligné (`databricks_postgres`). `list-databases` donne la forme
> exacte ; ne pas la deviner.

Exemple complet, pour un projet `backflush` sur sa branche `production` :

| Variable | Valeur |
|---|---|
| `lakebase_endpoint` | `projects/backflush/branches/production/endpoints/primary` |
| `lakebase_branch` | `projects/backflush/branches/production` |
| `lakebase_database_path` | `projects/backflush/branches/production/databases/<BASE>` |
| `lakebase_host` | valeur de `status.hosts.host` retournée par `get-endpoint` |

> Si `list-projects` affiche `"enable_pg_native_login": false` — le cas par
> défaut — le projet n'accepte **que** l'authentification OAuth. C'est le mode
> que l'application privilégie ; aucune action n'est requise.

### Hôte direct, jamais l'hôte mutualisé

`get-endpoint` retourne deux hôtes :

```
hosts.host                    ep-….database.<region>.cloud.databricks.com
hosts.read_write_pooled_host  ep-…-pooler.database.<region>.cloud.databricks.com
```

**Renseignez `lakebase_host` avec le premier.** L'hôte « pooler » mutualise les
connexions en mode transaction, ce qui casserait deux mécanismes de cette
application :

* les **curseurs serveur nommés** de l'export Excel (`DECLARE CURSOR`), qui
  vivent à l'échelle de la session et non de la transaction ;
* les réglages de session posés à l'ouverture de chaque connexion
  (`statement_timeout`, `default_transaction_read_only`, `search_path`), qu'un
  pooler en mode transaction ne garantit pas de conserver.

L'application gère déjà son propre pool, dimensionné pour rester bien en deçà du
plafond de connexions de l'endpoint : un second niveau de mutualisation
n'apporterait rien et retirerait ces garanties.

### Dimensionnement de l'endpoint

Vérifiez les bornes d'autoscaling de l'endpoint, distinctes des valeurs par
défaut du projet :

```bash
databricks postgres list-endpoints projects/<PROJET>/branches/<BRANCHE> --profile <PROFIL> \
  -o json | jq '.[].status | {autoscaling_limit_min_cu, autoscaling_limit_max_cu, suspend_timeout_duration}'
```

Le profil de charge de cette application est très creux : une ingestion
quotidienne, puis des requêtes indexées de quelques dizaines de millisecondes.
Un plancher élevé associé à un délai de suspension long maintient l'instance
allumée en permanence, pour un bénéfice nul. Un plancher bas et une suspension
plus courte conviennent mieux ; le réveil consécutif est absorbé par le
pre-ping du pool, au prix de quelques centaines de millisecondes sur la première
requête de la journée. À arbitrer avec l'équipe plateforme selon le coût du CU.

## 2. Compiler le frontend

> Cette étape ne concerne que le déploiement **depuis un poste**. Depuis le
> workspace (§9), personne ne compile à la main : l'application le fait
> elle-même à son déploiement.

```bash
./scripts/build_frontend.sh            # Linux, macOS, Git Bash
```

```powershell
.\scripts\build_frontend.ps1           # Windows PowerShell
```

```bat
scripts\build_frontend.cmd             :: Windows, stratégie d'exécution restrictive
```

### « L'exécution de scripts est désactivée sur ce système »

Message courant sur un poste d'entreprise : la stratégie d'exécution PowerShell
bloque les fichiers `.ps1`. Trois réponses, de la plus légère à la plus sûre.

**1. Les enveloppes `.cmd`** — un fichier `.cmd` n'est pas soumis à la stratégie
et relance le script dans un processus qui la contourne, sans rien modifier
durablement :

```bat
scripts\build_frontend.cmd
scripts\deploy.cmd dev PROD --var="lakebase_host=..." --var="..."
```

**2. Le contournement ponctuel**, à l'invocation :

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\deploy.ps1 dev PROD --var="..."
```

**3. La procédure manuelle**, qui n'exécute aucun script — la seule qui
fonctionne quand la stratégie est imposée par une règle de groupe (`Get-ExecutionPolicy -List`
affiche alors une valeur sur la ligne `MachinePolicy` ou `UserPolicy`) :

```powershell
cd app\client
npm ci
npm run typecheck
npm run build
cd ..\..
databricks bundle deploy -t dev -p PROD --var="..." --var="..."
```

Dans ce dernier cas, veillez vous-même à l'ordre : la compilation **avant** le
déploiement. C'est précisément ce que les scripts garantissent.

Les deux scripts **localisent npm automatiquement**, y compris hors `PATH` — cas
courant d'une installation Node.js sous `C:\Program Files\nodejs`. Si votre
installation est ailleurs, indiquez-la par variable d'environnement plutôt que
de modifier le script (une modification locale serait écrasée à la prochaine
mise à jour, et casserait la compilation pour les autres postes) :

```powershell
$env:NPM = "C:\Program Files\nodejs\npm.cmd"
```

```bash
NPM="/c/Program Files/nodejs/npm" ./scripts/build_frontend.sh
```

Le bundle est écrit dans `app/server/static`, dossier **non versionné** (c'est un
artefact de build) mais **explicitement ré-inclus** dans la synchronisation par
le bloc `sync.include` de `databricks.yml`. Sans cette ré-inclusion, le bundle
Databricks l'écarterait comme tout fichier ignoré par Git, et l'application se
déploierait sans interface — sans qu'aucune commande n'échoue.

### Quand faut-il recompiler ?

| Situation | Recompiler ? |
|---|---|
| Premier déploiement, ou dossier de travail neuf (clone, machine différente) | **Oui** — `app/server/static` n'existe pas encore |
| Un fichier de `app/client/**` a changé | **Oui** |
| Seuls le backend, le SQL, les jobs ou la documentation ont changé | Non — le bundle existant reste valide |
| Redéploiement à l'identique, même poste | Non |

En cas de doute, recompilez : l'opération prend quelques secondes et est
idempotente. Pour vérifier la fraîcheur sans réfléchir :

```bash
# Le bundle est-il postérieur au dernier changement de source frontend ?
find app/client/src app/client/index.html -newer app/server/static/index.html 2>/dev/null | head
# Aucune sortie = bundle à jour. Une ligne ou une erreur = recompiler.
```

## 3. Valider et déployer le bundle

```bash
databricks bundle validate -t dev --profile <PROFIL>

databricks bundle deploy -t dev --profile <PROFIL> \
  --var="lakebase_host=<HOTE>" \
  --var="lakebase_endpoint=projects/<PROJET>/branches/production/endpoints/<EP>" \
  --var="lakebase_branch=projects/<PROJET>/branches/production" \
  --var="lakebase_database_path=projects/<PROJET>/branches/production/databases/<BASE>" \
  --var="notification_email=<equipe@exemple.fr>"
```

En `preprod` et `prod`, fixer ces variables dans la cible correspondante de
`databricks.yml` plutôt que sur la ligne de commande.

### Repli si la clé `postgres` est refusée par le schéma DAB

Le schéma des bundles est parfois en retard sur l'API Lakebase. Si
`bundle validate` rejette la ressource `postgres`, déployer sans elle puis
l'attacher par l'API — c'est la méthode documentée pour toute application :

1. Commenter le bloc `- name: postgres` dans `resources/backflush_app.yml`, puis
   `databricks bundle deploy`.
2. Lire les ressources actuelles de l'application — `create-update` **remplace**
   tout le tableau `resources`, il faut donc y réinjecter le endpoint de serving :

   ```bash
   databricks apps get backflush-analytics-dev --profile <PROFIL> -o json | jq '.resources'
   ```

3. Écrire `update.json` avec l'existant **plus** la ressource Lakebase :

   ```json
   {
     "update_mask": "resources",
     "app": {
       "resources": [
         {
           "name": "postgres",
           "postgres": {
             "branch": "projects/<PROJET>/branches/production",
             "database": "projects/<PROJET>/branches/production/databases/<BASE>",
             "permission": "CAN_CONNECT_AND_CREATE"
           }
         },
         {
           "name": "serving-endpoint",
           "serving_endpoint": { "name": "<ENDPOINT_LLM>", "permission": "CAN_QUERY" }
         }
       ]
     }
   }
   ```

4. `databricks apps create-update backflush-analytics-dev --json @update.json --profile <PROFIL>`

Utiliser `create-update`, et non `apps update` : ce dernier est l'ancienne
commande et ne sait pas modifier les ressources d'une application.

## 4. Première exécution du pipeline

```bash
databricks bundle run backflush_pipeline -t dev --profile <PROFIL>
```

Quatre tâches enchaînées :

1. `construire_modele_gold` — reconstruit `emotors_data_champions.backflush` et
   **échoue si un contrôle qualité de sévérité ERREUR est en anomalie**. C'est
   volontaire : mieux vaut un job rouge qu'un tableau de bord faux.
2. `publier_lakebase` — ne démarre que si la première a réussi.
3. `construire_stock_hambach` — module MAF / Hambach. Démarre quand les deux
   premières sont **terminées**, qu'elles aient réussi ou non : une panne du
   backflush ne prive pas Hambach de son rapprochement du jour.
4. `publier_stock_hambach` — ne démarre que si la troisième a réussi.

L'identité qui exécute le job doit pouvoir lire `bronze_erp_ye.stock_hambach`
et `silver_erp_ye.stock_snapshot` : voir [`HAMBACH.md`](HAMBACH.md) § 4.

Vérification :

```sql
SELECT controle, severite, valeur, message
FROM emotors_data_champions.backflush.dq_controles
WHERE en_anomalie
ORDER BY severite;
```

### Montée de version du modèle : le pipeline est obligatoire

Un `bundle deploy` ne touche ni Unity Catalog ni Lakebase. Lorsque **le modèle
change** — nouvelle colonne, table renommée — l'application déployée interroge
des tables que l'ingestion précédente n'a pas produites, et renvoie des erreurs
SQL sur les seules routes concernées.

À l'introduction de l'axe **périmètre**, le modèle a changé ainsi :

| Changement | Objet |
|---|---|
| Table ajoutée | `fact_ecart_of` — le détail des écarts avec l'axe de l'ordre de fabrication |
| Table renommée | `dim_coef_programme` → `dim_coef_perimetre` (clé `perimetre` + `child_itemid`) |
| Colonnes ajoutées | `dim_article.perimetre`, `dim_article.type_produit`, `fact_ecart_backflush.parent_perimetre`, `fact_production_parent.parent_perimetre`, `agg_*.perimetre` |
| Source ajoutée | `silver_erp_ye.produits_fabriques` |

Séquence à respecter :

```bash
./scripts/build_frontend.sh
databricks bundle deploy       -t <cible> --profile <PROFIL>
databricks bundle run backflush_pipeline -t <cible> --profile <PROFIL>   # ← indispensable
```

L'ancienne table `dim_coef_programme` n'est plus alimentée ; elle subsiste dans
Unity Catalog et dans Lakebase jusqu'à suppression manuelle. La laisser est sans
effet sur l'application — plus rien ne la lit.

## 5. Droits Postgres du principal de service

⚠️ **Étape obligatoire, à faire une seule fois.** Le job réattribue `SELECT` sur
chaque table après la bascule, mais le principal de service a besoin de
`USAGE` sur le schéma, qui n'est pas recréé à chaque exécution.

Relever le `client_id` de l'application :

```bash
databricks apps get backflush-analytics-dev --profile <PROFIL> -o json \
  | jq -r '.service_principal_client_id'
```

Puis, connecté à Lakebase avec un rôle propriétaire :

```sql
GRANT USAGE ON SCHEMA backflush TO "<client_id>";
GRANT SELECT ON ALL TABLES IN SCHEMA backflush TO "<client_id>";
-- Filet de sécurité si une table venait à être créée hors du job.
ALTER DEFAULT PRIVILEGES IN SCHEMA backflush GRANT SELECT ON TABLES TO "<client_id>";
```

Ces trois ordres se complètent et n'ont pas la même portée :

| Ordre | Portée | Rejoué par le job ? |
|---|---|---|
| `GRANT USAGE ON SCHEMA` | Le schéma, qui n'est créé qu'une fois | Non — **irremplaçable, à faire à la main** |
| `GRANT SELECT ON ALL TABLES` | Les tables existant **à cet instant** | Sans objet : la bascule les remplace |
| `ALTER DEFAULT PRIVILEGES` | Les tables **futures**, créées par le rôle qui exécute cet ordre | — |

`ALTER DEFAULT PRIVILEGES` n'est un filet de sécurité que s'il est exécuté par
l'identité sous laquelle **tourne le job** : les privilèges par défaut sont
attachés au rôle créateur, pas au schéma. Exécuté sous votre compte alors que le
job tourne sous un autre, il ne couvrira rien.

Reporter enfin ce `client_id` dans la variable `app_service_principal` de la
**cible** concernée (bloc `targets` de `databricks.yml`), pour que chaque
bascule réattribue le droit. La variable est propre à chaque cible :
l'application se nomme `backflush-analytics-<cible>`, donc dev, preprod et prod
ont trois principaux de service distincts.

> Laisser `app_service_principal` vide ne fait pas échouer le job : celui-ci
> journalise un avertissement et n'émet aucun `GRANT`. Mais les tables publiées
> ne sont alors lisibles que par leur propriétaire — l'application répondra
> `permission denied for table …`. Les `GRANT` ci-dessus restent donc à faire à
> la main tant que la variable n'est pas renseignée, **et à refaire après chaque
> exécution du job**, puisque la bascule recrée les tables.

### Les tables de paramétrage sont les seules ouvertes en écriture

Les écrans « Base article » et « Nomenclature » écrivent dans deux tables que
l'ingestion ne remplace jamais : `param_article_exclu` et `param_nomenclature`.
Le job les crée en `IF NOT EXISTS` et leur accorde `SELECT, INSERT, UPDATE,
DELETE` — c'est le seul endroit où le principal de service peut écrire.

```sql
-- Contrôle : le principal ne doit avoir que SELECT hors des tables param_*.
SELECT table_name, string_agg(privilege_type, ', ' ORDER BY privilege_type) AS droits
FROM information_schema.role_table_grants
WHERE table_schema = 'backflush' AND grantee = '<client_id>'
GROUP BY table_name ORDER BY table_name;
```

Le verrou applicatif (`default_transaction_read_only` sur chaque connexion) et
ce périmètre de `GRANT` se doublent volontairement : le premier protège d'une
régression de code, le second en est indépendant.

> Ces tables **survivent aux exécutions du job** : c'est voulu, elles portent des
> décisions saisies à la main qu'aucune source ne pourrait reconstruire. Elles
> sont aussi les seules à sauvegarder si l'on migre d'instance Lakebase — tout
> le reste se régénère par un `bundle run`.

### Renseigner la variable ne nécessite pas de relancer le pipeline

Le `GRANT SELECT ON ALL TABLES` ci-dessus couvre les tables **déjà publiées** :
l'application est immédiatement fonctionnelle. La variable ne sert qu'aux
bascules suivantes — elle évite d'avoir à refaire le `GRANT` chaque matin. Un
`databricks bundle deploy` suffit donc à l'enregistrer.

## 6. Démarrer, redéployer, vérifier

> Pour redéployer sans copie locale du dépôt — une commande dans le terminal
> web du workspace —, voir le §9.

### `deploy` ne déclenche jamais un job

C'est la distinction qui compte au quotidien :

| Commande | Effet | Réexécute le pipeline ? |
|---|---|---|
| `databricks bundle deploy` | Téléverse les sources et met à jour les **définitions** (job, app, planification) | **Non** |
| `databricks bundle run backflush_pipeline` | Exécute le pipeline immédiatement | Oui — c'est son rôle |
| `databricks bundle run backflush_analytics` | Déploie et (re)démarre l'**application** | Non |
| `databricks apps start backflush-analytics-<cible>` | Démarre l'application déjà déployée | Non |

Un `deploy` peut donc être répété autant de fois que nécessaire — corriger une
variable, recompiler le frontend, ajuster une requête — sans reconstruire le
modèle ni republier Lakebase. Les données de Lakebase ne sont écrites que par la
tâche `publier_lakebase`, elle-même déclenchée uniquement par un `run` explicite
ou par la planification quotidienne.

Seule exception à surveiller : la planification. En cible `dev`,
`schedule_pause_status` vaut `PAUSED`, donc rien ne part tout seul ; en `preprod`
et `prod` elle est `UNPAUSED` et le job démarre à 5 h 00, que vous ayez déployé
ou non.

### Démarrer l'application

```bash
databricks bundle run backflush_analytics -t dev --profile <PROFIL>
```

Le redémarrage relit la configuration et rouvre le pool de connexions. Il
n'altère aucune donnée : l'application est en lecture seule — ses connexions
sont ouvertes en `default_transaction_read_only`. Une coupure pendant le
redémarrage se limite au temps de démarrage du conteneur.

### Vérifier

```bash
databricks apps get   backflush-analytics-dev --profile <PROFIL> -o json | jq '.app_status'
databricks apps logs  backflush-analytics-dev --follow --profile <PROFIL>
```

Puis, sur l'URL de l'application :

| Contrôle | Attendu |
|---|---|
| `/api/health` | `base.statut = "ok"` |
| `/api/meta/fraicheur` | `derniere_ingestion` renseignée, aucune table en échec |
| `/` | Le tableau de bord s'affiche, KPI et graphiques peuplés |
| `/api/docs` | Documentation OpenAPI complète |

## 7. Diagnostic

| Symptôme | Cause la plus fréquente | Correction |
|---|---|---|
| `Database instance <nom> does not exist (404)` au déploiement | Clé de ressource `database` (dépréciée) au lieu de `postgres`, ou nom court au lieu d'un chemin de ressource | Utiliser `postgres` avec `branch` et `database` en chemins complets (§1) |
| `503` sur toutes les routes de données, journal « Lakebase non configurée » | Trois causes possibles — `/api/health` liste les variables manquantes et tranche | Voir le tableau ci-dessous |

| Variables présentes dans `/api/health` | Cause | Correction |
|---|---|---|
| `PGHOST`, `PGPORT`, `PGDATABASE`, `PGUSER` — mais **ni** `LAKEBASE_ENDPOINT` **ni** `PGPASSWORD` | `LAKEBASE_ENDPOINT` n'est **jamais** injecté automatiquement : il doit être réclamé par un `valueFrom` | Vérifier dans `app.yaml` : `- name: LAKEBASE_ENDPOINT` / `valueFrom: postgres` (verrouillé par `tests/test_demarrage_app.py`) |
| Aucune | La ressource `postgres` n'est pas attachée | `databricks apps get <app> -o json` → tableau `resources` ; l'attacher, puis redéployer |
| Aucune, alors que `resources` contient bien `postgres` | Le déploiement en cours est antérieur à l'attachement | Recréer un déploiement (`bundle run backflush_analytics`) : les variables sont injectées à sa création, pas au redémarrage |
| `permission denied for schema backflush (42501)` | Le schéma appartient au job (exécuté sous votre identité), pas au principal de service, qui n'a que `CAN_CONNECT_AND_CREATE` | Faire le `GRANT` de l'étape 5 — obligatoire, la ressource seule ne suffit pas |
| Journal « Connexion par mot de passe injecté » | `LAKEBASE_ENDPOINT` absent : la ressource n'a fourni qu'un `PGPASSWORD` | Fonctionnel, mais la rotation dépend de la plateforme. Définir `LAKEBASE_ENDPOINT` pour que l'application gère son propre jeton |
| `permission denied for table …` | Le `GRANT` de l'étape 5 n'a pas été fait, ou `app_service_principal` est vide dans le bundle | Refaire l'étape 5, redéployer, relancer le job |
| `zero-length delimited identifier` sur `GRANT … TO ""` | Version antérieure du job : `app_service_principal` vide était transmis tel quel comme nom de rôle | Corrigé — les rôles vides sont écartés. Mettre le bundle à jour et relancer |
| « App Not Available » et `ModuleNotFoundError: No module named 'app'` en boucle dans les journaux | Databricks Apps déploie le **contenu** de `app/` à la racine : le paquet `app` n'existe pas dans le conteneur | La commande d'`app.yaml` doit être `main:app` (et non `app.server.main:app`) ; `app/main.py` rétablit le paquet avant l'import |
| Interface absente, API fonctionnelle | `scripts/build_frontend.sh` non exécuté avant le déploiement, ou bloc `sync.include` retiré de `databricks.yml` | Compiler, vérifier que `sync.include` couvre `app/server/static/**`, redéployer |
| L'application plante au démarrage | `psycopg` absent des dépendances | Vérifier `app/requirements.txt` |
| Première requête lente après une période creuse | Instance Lakebase mise à l'échelle zéro | Attendu ; le pre-ping du pool absorbe le réveil |
| Assistant en `503`, ou bulle « le endpoint … n'a pas répondu » | Quatre causes possibles, qui ne se corrigent pas au même endroit | **`GET /api/assistant/diagnostic`** (ou le bouton « Diagnostiquer la connexion » sous la bulle d'erreur) : il teste le client, l'existence du endpoint et un appel réel, et nomme celle des quatre qui bloque — voir le tableau ci-dessous |
| Job en échec sur `article_hors_referentiel` | Des composants mouvementés manquent dans `silver_base_article` | Corriger la source ; en dernier recours, `--no-fail-on-dq-error` pour débloquer, en sachant que les chiffres sont incomplets |
| `relation "dim_coef_perimetre" does not exist`, ou colonne `parent_perimetre` inconnue | Le bundle a été déployé sans relancer le pipeline après la montée de version du modèle | `databricks bundle run backflush_pipeline` (§4) |
| `relation "param_article_exclu" does not exist` sur les écrans de paramétrage | Le pipeline n'a pas été relancé depuis l'ajout de ces écrans : c'est lui qui crée les tables | `databricks bundle run backflush_pipeline` (§4) |
| `permission denied for table param_nomenclature` à l'enregistrement d'une correction | Les tables de paramétrage existent mais le `GRANT` d'écriture n'a pas été rejoué (`app_service_principal` vide au moment de l'exécution) | Renseigner la variable, redéployer, relancer le job — ou accorder `INSERT, UPDATE, DELETE` à la main (§5) |
| `reconciliation_of_detail` en anomalie | Les règles d'agrégation de `21_fact_consommation_composant.sql` et celles, dupliquées, de `31_fact_ecart_of.sql` ont divergé | Comparer les deux fichiers : catégories de référence, exclusion des mouvements supprimés, signe et retours doivent être identiques |
| L'écran « Détail par OF » affiche plus de non-consommation ET plus de surconsommation que la vue par parent | Comportement attendu, pas une anomalie : le décalage des OF à cheval sur deux semaines cesse de se compenser | Vérifier que le total (`écart net`) est bien identique entre les deux mailles — c'est la seule égalité qui doive tenir |
| Les chiffres ne correspondent plus à ceux de Power BI | Un paramétrage est en vigueur : des références sont exclues ou des coefficients corrigés | `GET /api/parametrage/resume` en donne le décompte ; le détail est dans les écrans « Base article » et « Nomenclature » |
| Tous les périmètres valent `NON RENSEIGNE` | `produits_fabriques.ligne_de_prod` vide, ou `ref_parent` ne correspond pas aux `item_id` des parents | Vérifier la source ; le contrôle `parent_sans_perimetre` de `dq_controles` le quantifie |
| Le job gold échoue sur une colonne absente de `produits_fabriques` | Le contrat de colonnes attendu (`src/jobs/build_gold.py`, `COLONNES_SOURCE`) n'est pas satisfait | Aligner la source ou le contrat — l'échec au démarrage est délibéré, il vaut mieux qu'un modèle silencieusement faux |

### Assistant : lire le diagnostic

`GET /api/assistant/diagnostic` répond **toujours en 200**, y compris quand tout
échoue : un diagnostic qui remonte lui-même une erreur n'aurait rien
diagnostiqué. Il enchaîne trois étapes dans l'ordre où elles s'excluent, et
s'arrête à la première qui bloque.

| Étape en échec | Ce que cela veut dire | Correction |
|---|---|---|
| `client` | Le SDK n'arrive pas à construire un client de serving : ressource absente, ou identité de l'application non résolue | Attacher la ressource `serving-endpoint` (`resources/backflush_app.yml`), puis **recréer un déploiement** — les variables sont injectées à sa création |
| `catalogue` — « le endpoint … n'existe pas » | Le nom configuré ne correspond à aucun endpoint de CET espace de travail. La réponse liste les endpoints visibles | Reprendre un nom de la liste dans la variable `llm_endpoint` du bundle, redéployer |
| `appel` — `HTTP 403` / `401` | Le endpoint existe mais le principal de service ne peut pas l'interroger | Serving → le endpoint → Permissions → `Can Query` pour le principal de service de l'application |
| `appel` — `HTTP 400` | Le fournisseur refuse un paramètre de la requête ; son message le nomme | **Aucune action requise dans le cas courant** : l'application retire le paramètre et rejoue l'appel, une fois par redémarrage de worker (voir ci-dessous). N'intervenir que si le message nomme un paramètre hors de `temperature` / `top_p` / `max_tokens` |
| `appel` — `HTTP 429` | Quota atteint sur un endpoint à la demande | Réessayer, ou basculer sur un endpoint provisionné |

L'étape `catalogue` peut signaler « catalogue non consultable » sans être en
échec : lister les endpoints et en interroger un sont deux droits distincts, et
seul le second est nécessaire. Si l'étape `appel` aboutit, c'est sans
conséquence.

**Paramètres refusés par un endpoint.** Tous les modèles de fondation
n'acceptent pas les mêmes réglages. `eu.anthropic.claude-opus-4-8`, par exemple,
répond `400 — Model … does not support the temperature parameter` alors que le
paramètre est parfaitement légitime ailleurs. Plutôt qu'une liste par modèle,
fausse à la première montée de version, l'application **apprend du refus** :
elle retire le paramètre nommé, rejoue l'appel, et le retient. Le journal en
garde la trace ::

    WARNING Le endpoint « … » refuse le paramètre « temperature » :
            il est retiré des appels suivants.

Le service étant un singleton applicatif, le coût est d'un aller-retour par
redémarrage de worker — pas par question posée. Pour l'économiser, laisser
`LLM_TEMPERATURE` vide dans `app.yaml` : le paramètre n'est alors jamais
transmis. Seuls `temperature`, `top_p` et `max_tokens` sont retirables ; un
refus portant sur autre chose remonte comme une erreur, ce qui est le
comportement voulu — retirer un réglage sur un `400` quelconque dégraderait
silencieusement tous les appels suivants.

## 8. Passage en production

```bash
./scripts/build_frontend.sh
databricks bundle validate -t prod --profile <PROFIL>
databricks bundle deploy   -t prod --profile <PROFIL>
databricks bundle run backflush_pipeline -t prod --profile <PROFIL>
```

Points de contrôle avant ouverture aux utilisateurs :

- [ ] `schedule_pause_status = UNPAUSED` sur la cible (défaut en `prod`)
- [ ] `notification_email` renseigné — un job qui échoue en silence est un job
      dont personne ne sait qu'il a échoué
- [ ] `GRANT` du principal de service effectué (étape 5)
- [ ] `dq_controles` sans anomalie de sévérité `ERREUR`
- [ ] Comparaison d'un total avec la source ERP sur une semaine témoin
- [ ] Permissions de l'application accordées au groupe d'utilisateurs cible
- [ ] `GET /api/parametrage/resume` renvoie trois zéros — aucun arbitrage hérité
      d'une mise au point ne doit partir en production à l'insu de tous
- [ ] Écriture vérifiée : exclure puis réintégrer une référence de test depuis
      l'écran « Base article ». Un `permission denied` ici signale un `GRANT`
      incomplet sur les tables `param_*` (§5)

## 9. Redéployer depuis GitHub, sans copie locale

Le dépôt est cloné une fois comme **dossier Git** du workspace. Chaque
redéploiement se fait ensuite dans le navigateur, par une commande :

```bash
python3 scripts/redeployer.py
```

Plus de `git pull` sur un poste, plus de Node.js, plus de profil de CLI.

### Ce que fait la commande

| Étape | Commande lancée | Effet |
|---|---|---|
| 1 | `databricks repos update` | Aligne le dossier Git sur la tête de sa branche GitHub |
| 2 | `databricks bundle validate` | Vérifie le bundle et les variables indispensables |
| 3 | `databricks bundle deploy` | Copie les fichiers, met à jour jobs, planification et application |
| 4 | `databricks bundle run backflush_analytics` | Déploie et redémarre l'application |
| 5 | `databricks bundle run backflush_pipeline` | Seulement avec `--pipeline` |

Une étape en échec arrête tout : rien n'est lancé après elle.

L'étape 4 est celle où l'interface est compilée. L'interface n'est pas dans
Git ; c'est Databricks Apps qui la construit, parce que `app/package.json`
existe : la plateforme exécute alors `npm run build` avant de démarrer le
serveur, et ce script (`app/construire_interface.mjs`) compile `app/client`.
Le premier déploiement fait par cette voie est donc plus long que d'habitude.

### Mise en place, une seule fois

1. **Créer le dossier Git.** Dans *Workspace*, ouvrir son dossier personnel,
   puis *Create › Git folder*. URL du dépôt GitHub, fournisseur *GitHub*. Un
   dépôt public se clone sans identifiant ; un dépôt privé demande d'abord de
   lier son compte GitHub (*Settings › Linked accounts*).

2. **Ouvrir un terminal web.** Ouvrir ou créer un notebook, le connecter à un
   calcul (serverless convient), puis cliquer sur l'icône de terminal en bas de
   la barre latérale droite.

3. **Lancer la commande avec les variables**, les mêmes que celles passées
   jusqu'ici à `scripts/deploy` :

   ```bash
   cd /Workspace/Users/<vous>/<dossier Git>
   python3 scripts/redeployer.py \
     --var="lakebase_host=<HOTE>" \
     --var="lakebase_endpoint=projects/<PROJET>/branches/production/endpoints/<EP>" \
     --var="lakebase_branch=projects/<PROJET>/branches/production" \
     --var="lakebase_database_path=projects/<PROJET>/branches/production/databases/<BASE>" \
     --var="notification_email=<equipe@exemple.fr>"
   ```

Les variables sont enregistrées dans
`.databricks/bundle/dev/variable-overrides.json`, à l'intérieur du dossier Git.
La CLI relit ce fichier à chaque commande, Git l'ignore, un tirage ne le touche
pas. Elles ne sont donc **jamais** à repasser, et jamais versionnées.

Tant qu'une des quatre variables Lakebase est vide, le script refuse de
déployer et dit laquelle. Sans ce garde-fou, le déploiement réussirait — et
c'est le job de la nuit qui échouerait, faute d'hôte.

### Ensuite, à chaque livraison

```bash
cd /Workspace/Users/<vous>/<dossier Git>
python3 scripts/redeployer.py              # application et définitions
python3 scripts/redeployer.py --pipeline   # + réexécution du pipeline
```

`--pipeline` s'impose quand la livraison modifie le modèle ou les jobs (nouvelle
table, nouvelle tâche) : sans lui, l'application redémarre sur les données de
la dernière exécution.

| Option | Usage |
|---|---|
| `--pipeline` | Relance aussi le job d'alimentation |
| `--sans-pull` | Déploie le dossier tel qu'il est, sans tirer GitHub |
| `--cible <cible>` | Autre cible que `dev` ; chaque cible a son fichier de variables |
| `--var="nom=valeur"` | Ajoute ou corrige une variable enregistrée |

### Le même déploiement qu'avant, lancé d'ailleurs

Le bundle porte la même identité, que le déploiement parte d'un poste ou du
workspace : même dossier `.bundle/backflush_analytics/dev`, mêmes jobs, même
application. Les deux voies peuvent alterner sans rien dupliquer, et
`scripts/deploy` reste utilisable tel quel depuis un poste.

Deux réglages rendent cela vrai :

- **`sync_mode: overwrite`** sur la cible `dev` (`databricks.yml`). Depuis le
  workspace, un bundle en mode `development` passerait sinon en « in-place » :
  aucun fichier copié, les jobs lisant directement le dossier Git. Un simple
  « Pull » changerait alors le code du job planifié, sans déploiement.

- **L'empreinte des sources de l'interface** (`app/client/empreinte.mjs`). Après
  un déploiement depuis un poste, l'interface compilée reste dans le dossier du
  bundle ; un déploiement depuis le workspace remplace les sources autour d'elle
  sans la toucher. Chaque compilation inscrit donc l'empreinte de ses sources,
  et l'application la compare à son déploiement : identique, rien à faire ;
  différente, elle recompile ; compilation impossible, le déploiement échoue.
  Une interface périmée n'est jamais servie.

### Si le terminal web n'est pas disponible

Le terminal web est désactivé par défaut et s'active par un administrateur du
workspace ; la CLI n'y fonctionne pas si le workspace est en Private Link. À
défaut, le même déploiement se fait à la souris :

1. fenêtre Git du dossier, bouton **Pull** ;
2. ouvrir `databricks.yml`, icône des déploiements, cible `dev`, **Deploy** ;
3. dans *Bundle resources*, bouton d'exécution de `backflush_analytics`.

Les variables doivent exister auparavant. Sans terminal, créer le fichier
depuis une cellule de notebook Python :

```python
import json, pathlib
fichier = pathlib.Path("/Workspace/Users/<vous>/<dossier Git>/.databricks/bundle/dev/variable-overrides.json")
fichier.parent.mkdir(parents=True, exist_ok=True)
fichier.write_text(json.dumps({
    "lakebase_host": "<HOTE>",
    "lakebase_endpoint": "projects/<PROJET>/branches/production/endpoints/<EP>",
    "lakebase_branch": "projects/<PROJET>/branches/production",
    "lakebase_database_path": "projects/<PROJET>/branches/production/databases/<BASE>",
    "notification_email": "<equipe@exemple.fr>",
}, indent=2))
```

### Diagnostic

| Symptôme | Cause | Remède |
|---|---|---|
| `Variables indispensables non renseignées` | Premier lancement, ou autre cible | Repasser les `--var` une fois |
| `Impossible de tirer la branche` | Fichier modifié à la main dans le dossier Git | Annuler la modification dans la fenêtre Git, relancer |
| `n'est pas reconnu comme un dossier Git` | Script lancé hors du dossier Git | `cd` dans le dossier ; ou **Pull** à la main puis `--sans-pull` |
| Déploiement de l'application en échec, `Interface non compilée` dans ses journaux | Le conteneur n'a pas pu installer les dépendances npm ou compiler | Lire l'erreur npm au-dessus ; en dernier recours, déployer depuis un poste (§2 et §3) |
| `unknown field: sync_mode` sur un poste | CLI locale antérieure à la 1.23 | Sans effet : le réglage ne sert que dans le workspace |

### Ce qui n'a pas pu être vérifié avant livraison

Cette voie a été mise au point sans accès au workspace. Ont été vérifiés : le
script face à une fausse CLI, la compilation par `npm run build` sur une copie
du dépôt sans interface ni dépendances, le démarrage de l'application depuis
cette copie, et les fichiers du bundle contre le schéma de la CLI. Restent à
constater au premier usage :

- que le terminal web est activé et que la CLI y est authentifiée ;
- que le conteneur de l'application joint le registre npm (il joint déjà PyPI
  pour `requirements.txt`) ;
- la durée réelle de la compilation au déploiement.
