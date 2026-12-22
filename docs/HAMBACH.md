# Module « MAF / Hambach »

Rapproche chaque jour le stock que l'ERP attribue à un magasin de Hambach du
relevé transmis par son logisticien. Aujourd'hui un seul magasin : le **stock
délesté**, tenu par Eurologistique. Le module est construit pour en accueillir
d'autres — les magasins avancés fournisseurs (MAF) gérés à Hambach — sans
changement de modèle (§ 7).

Il reprend, dans la pile de l'application (FastAPI, React, Lakebase), la
micro-application « stock-comparator » écrite sur Databricks Apps Builder, et
la remplace. Deux différences de fond :

* l'application **n'interroge plus le catalogue Unity Catalog**. Le job existant
  calcule le rapprochement et le publie dans Lakebase, comme pour le backflush ;
* les règles de calcul sont **écrites une fois**, en SQL, et vérifiées par des
  tests — elles n'étaient jusque-là exprimées que dans une requête de l'écran.

## 1. Ce que montre le module

| Onglet | Contenu |
|---|---|
| **Par jour** | Le jour de stock choisi : six indicateurs avec leur variation sur le jour précédent, deux courbes (taux de concordance, stock total des deux sources) cliquables, les articles du jour filtrables par statut, l'historique chiffré |
| **Par article** | Les articles du moins au plus concordant sur la période ; pour l'article choisi, ses indicateurs, sa courbe ERP / logisticien et son historique jour par jour |
| **Qualité des données** | Les contrôles du dernier traitement, le calendrier d'arrivée des deux sources, les articles absents de la base article |

Communs aux deux premiers onglets : la période (1, 3, 6 mois glissants, tout,
ou deux dates), les catégories, les programmes. **Les filtres s'appliquent aux
indicateurs et aux courbes**, pas seulement aux tables. Toute la sélection est
dans l'adresse de la page : un écran se partage en copiant son URL.

Exports : chaque table en Excel ou CSV (la vue, la recherche et le tri à
l'écran sont repris), et un classeur de la période à trois onglets — synthèse
par jour, détail jour × article, concordance par article — plus un onglet
« Contexte » qui rappelle les filtres et la règle de comparaison.

### Ce qui a été ajouté par rapport à la micro-application

| Ajout | Pourquoi |
|---|---|
| Écart **valorisé** au coût standard | Un écart de 1 000 vis et un écart de 10 stators ne se comparent pas en quantité |
| **Ancienneté** d'un écart (« depuis 8 j ») et écarts **nouveaux / résolus** du jour | Distinguer l'écart qui traîne de celui de la veille |
| Période, catégories, programmes | La micro-application chargeait toujours tout l'historique |
| Onglet **Qualité des données** | Un jour sans photo ERP donnait 0 % de concordance sans explication |
| Tri, pagination et exports **côté serveur** | L'historique complet n'est plus envoyé au navigateur |
| État « données pas encore publiées » | Au premier déploiement, l'écran dit de lancer le job au lieu d'afficher une erreur |

## 2. Règles de rapprochement

Reprises **telles quelles** de la micro-application ; elles sont à valider par
le métier, pas déduites ici.

1. **Jour de stock J** : le relevé du logisticien daté de J est comparé à la
   photo de stock ERP datée de **J-1**. Strictement J-1 : un lundi lit la photo
   du dimanche.
2. **Seuls les jours ayant un relevé existent.** Un jour sans relevé n'est pas
   comparé ; il apparaît comme manquant dans l'onglet Qualité.
3. Relevé : **somme** des quantités par jour et article. Photo ERP : limitée à
   l'emplacement du magasin (`B06HAMBACH`), **maximum** par jour et article —
   la photo contient des lignes en double.
4. **Écart = logisticien − ERP.** Un article absent d'un côté y compte pour 0.
5. Statut : `CONCORDANT` (quantités égales), `ECART`, `ERP_SEUL` (absent du
   relevé), `LOGISTIQUE_SEUL` (absent de la photo).
6. **Concordance des articles** = articles concordants / articles.
   **Concordance des quantités** = Σ min(ERP, relevé) / Σ max(ERP, relevé),
   bornée à 0 par article.
7. Seuls les articles présents dans la **base article** entrent dans les
   indicateurs. Les autres sont conservés, marqués, et listés dans l'onglet
   Qualité : ils ne disparaissent plus en silence.

Deux conséquences à connaître :

* si la photo ERP de J-1 manque, **tous** les articles de J sont
  `LOGISTIQUE_SEUL`. Le jour est signalé, retiré des courbes, et ses
  indicateurs affichent « — » ;
* un article que l'ERP porte à **0** et que le relevé ne mentionne pas est
  `ERP_SEUL`, donc en écart, bien que les deux stocks soient nuls. Le contrôle
  `erp_seul_quantite_nulle` en donne le nombre. Les compter comme concordants
  serait un changement de règle : il n'a pas été fait d'office.

## 3. Données

### Sources lues par le job

| Table | Colonnes utilisées | Variable du bundle |
|---|---|---|
| `emotors_data_champions.bronze_erp_ye.stock_hambach` | `date`, `article`, `quantité` | `hambach_catalog`, `hambach_schema` |
| `emotors_data_champions.silver_erp_ye.stock_snapshot` | `snapshot_date`, `item_id`, `stock_physique`, `emplacement` | `silver_catalog`, `silver_schema` |
| `{catalog}.{schema}.dim_article` (modèle gold du backflush) | `item_id`, `item_name`, `categorie`, `programme`, `std_cost_price`, `std_unit` | `catalog`, `schema` |

Ces colonnes sont **les seules connues** : ce sont celles que lisait la
micro-application. Elles sont vérifiées en une fois avant toute exécution ; une
colonne absente fait échouer la tâche avec la liste complète de ce qui manque.

Autres variables : `hambach_emplacement` (défaut `B06HAMBACH`) et
`hambach_date_from` (défaut `2026-09-16`, premier relevé disponible).

### Tables produites

Dans le schéma gold, puis publiées dans Lakebase. Toutes portent « hambach »
dans leur nom : c'est ce qui les sépare de celles du backflush dans le journal
d'ingestion commun (`meta_ingestion`).

| Table | Grain | Rôle |
|---|---|---|
| `dim_magasin_hambach` | magasin | Libellé, logisticien, emplacement ERP comparé |
| `fact_stock_hambach` | jour × magasin × article | Les deux quantités, l'écart, le statut, la valorisation, l'ancienneté de l'écart |
| `dq_stock_hambach_jour` | jour calendaire × magasin | Arrivée de chaque source, doublons, articles hors base article |
| `dq_controles_hambach` | contrôle | Même contrat que `dq_controles` |

Aucune table agrégée : les indicateurs sont calculés par Postgres à la lecture,
ce qui permet de leur appliquer les filtres.

### Contrôles

| Contrôle | Sévérité | Mesure |
|---|---|---|
| `aucun_releve_logistique` | ERREUR | Aucun relevé sur la période : la publication est suspendue |
| `grain_duplique` | ERREUR | Doublons jour / magasin / article dans la table de faits |
| `reconciliation_releve` | ERREUR | Jours où le total du relevé diffère entre la source et la table de faits |
| `releve_logistique_en_retard` | ALERTE | Jours ouvrés écoulés depuis le dernier relevé (seuil 1) |
| `photo_erp_absente` | ALERTE | Jours de stock sans photo ERP de la veille |
| `articles_hors_referentiel` | ALERTE | Articles du dernier jour absents de la base article |
| `doublons_erp_divergents` | ALERTE | Doublons de la photo ERP portant des quantités différentes |
| `ecarts_sans_cout_standard` | ALERTE | Écarts du dernier jour non valorisables |
| `quantites_negatives` | ALERTE | Quantités négatives au dernier jour |
| `releve_sans_article` | ALERTE | Lignes du relevé sans code article |
| `jours_ouvres_sans_releve` | INFO | Jours ouvrés (lundi-vendredi, fériés compris) sans relevé |
| `doublons_erp_identiques` | INFO | Doublons de la photo ERP à l'identique |
| `erp_seul_quantite_nulle` | INFO | Articles `ERP_SEUL` dont le stock ERP est nul |

Seule une sévérité ERREUR fait échouer la tâche. Le seuil du retard (1 jour
ouvré) est une valeur de départ, à ajuster selon le rythme réel des relevés.

## 4. Le job

Le module **ajoute deux tâches au job existant** `backflush_pipeline` ; il n'y
a pas de second job, ni de second horaire.

```
construire_modele_gold ──► publier_lakebase ──► construire_stock_hambach ──► publier_stock_hambach
        (backflush)            (backflush)            (run_if: ALL_DONE)         (ALL_SUCCESS)
```

* `construire_stock_hambach` attend la **fin** des deux tâches du backflush,
  pas leur succès : si le backflush échoue, le rapprochement tourne quand même,
  avec la base article de la veille. Et inversement, un relevé manquant ne
  bloque pas le backflush, publié avant.
* Les deux tâches sont les scripts existants, `build_gold.py` et
  `sync_to_lakebase.py`, lancés avec `--module=hambach`. Sans ce paramètre ils
  se comportent exactement comme avant.

Pour ne relancer que le module (à vérifier sur votre version de la CLI) :

```bash
databricks bundle run backflush_pipeline -t <cible> --profile <PROFIL> \
  --only construire_stock_hambach,publier_stock_hambach
```

### Droits à prévoir

L'identité qui exécute le job doit pouvoir **lire**
`bronze_erp_ye.stock_hambach` et `silver_erp_ye.stock_snapshot`. La
micro-application lisait ces tables avec les droits de l'utilisateur connecté ;
ce n'est plus le cas. Sur la cible `dev` le job s'exécute sous l'identité de
qui déploie ; avec un principal de service, les deux `GRANT SELECT` sont à
poser.

Côté Lakebase, rien à faire : la publication réattribue le `SELECT` à
l'application sur les nouvelles tables, comme pour le backflush.

## 5. Mise en service

```bash
./scripts/deploy.sh dev <PROFIL>           # compile le frontend puis déploie
databricks bundle run backflush_pipeline -t dev --profile <PROFIL>
```

Tant que le job n'a pas tourné, le module affiche « Les données du module ne
sont pas encore publiées » ; le backflush et la douane ne sont pas affectés.

Après la première exécution :

```sql
SELECT controle, severite, valeur, message
FROM emotors_data_champions.backflush.dq_controles_hambach
WHERE en_anomalie
ORDER BY severite;
```

## 6. Code

| Emplacement | Rôle |
|---|---|
| `src/sql/hambach/` | Le modèle : vues source, table de faits, calendrier, contrôles |
| `src/jobs/build_gold.py`, `sync_to_lakebase.py` | Paramètre `--module` ; `MODULES` décrit chaque modèle |
| `src/jobs/lakebase_schema.py` | Schéma Postgres des quatre tables (`TABLES_HAMBACH`) |
| `src/jobs/seed_hambach.py` | Mêmes règles réécrites en Python (référence de test) et jeu de démonstration |
| `app/server/hambach/` | `depot.py` (le seul SQL), `modele.py` (taux, colonnes d'export), `export.py`, `routes.py` |
| `app/client/src/hambach/` | Écrans React ; styles préfixés `h-` |

### Tests

```bash
pytest tests/test_hambach_regles.py     # règles, conventions, job — sans base ni Spark
pytest tests/test_hambach_api.py        # API, sur le Postgres local de démonstration
pip install "pyspark>=3.5,<5" && pytest tests/test_hambach_sql_spark.py
```

Le dernier **exécute le SQL du job** sur un Spark local (Java requis) et
compare son résultat, ligne à ligne, à la réécriture Python — sur un scénario
écrit à la main et sur le jeu de démonstration complet. Il est ignoré si
`pyspark` n'est pas installé. Deux écarts de dialecte y sont compensés, et eux
seuls : l'absence de Delta, et l'apostrophe doublée dans les littéraux, que le
Spark libre lit autrement que Databricks.

Ce que ces tests **ne prouvent pas** : que le SQL s'exécute à l'identique sur
Databricks, ni que les tables source ont bien les colonnes attendues — le
catalogue n'est pas accessible depuis l'environnement de développement. La
première exécution du job tient lieu de vérification.

## 7. Ajouter un magasin (MAF)

1. `src/sql/hambach/01_src_views.sql` — une ligne de plus dans
   `v_src_hambach_magasin` (code, libellé, logisticien, emplacement ERP,
   ordre), et un `UNION ALL` dans `v_src_hambach_stock_logisticien` qui ramène
   le relevé du nouveau logisticien aux quatre colonnes `magasin`,
   `stock_date`, `item_id`, `qte`.
2. Si le relevé vient d'une nouvelle table : la déclarer dans
   `COLONNES_SOURCE_HAMBACH` (`src/jobs/build_gold.py`) pour qu'elle entre dans
   le contrôle préalable.
3. Relancer le job.

Rien d'autre : la table de faits, les contrôles, l'API et les écrans sont
déjà au grain du magasin. Le sélecteur de magasin apparaît de lui-même dans la
barre de filtres dès qu'il y en a deux.

## 8. Points ouverts

* Faut-il compter comme concordant un article à 0 dans l'ERP et absent du
  relevé (§ 2) ?
* Le lundi doit-il lire la photo du vendredi plutôt que celle du dimanche, si
  celle-ci venait à manquer ?
* Les quantités du relevé et le coût standard sont supposés exprimés dans la
  même unité que le stock ERP ; rien dans les sources ne permet de le vérifier.
