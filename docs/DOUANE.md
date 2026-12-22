# Module « Gestion Douane »

Produit la **Packing List** et la **Proforma Invoice** d'un transport à partir
du bordereau de livraison (BL) et des factures édités par l'ERP. Il remplace le
classeur Excel rempli à la main.

L'application s'ouvre sur une page d'accueil qui propose ses modules :
**Backflush**, **Gestion Douane** et **MAF / Hambach**
([`HAMBACH.md`](HAMBACH.md)).

## 1. Parcours utilisateur

Onglet **Nouveau transport**, en trois étapes :

1. **Documents** — dépôt du BL (un seul) et d'une ou plusieurs factures, en PDF.
   Rien n'est analysé tant que l'utilisateur n'a pas cliqué sur « Analyser les
   documents ».
2. **Vérification** — l'application affiche les contrôles de cohérence, ce
   qu'elle a lu article par article, puis le transport proposé. Tout est
   modifiable. Si des anomalies sont relevées, la validation reste verrouillée
   tant que la case « J'ai vérifié les anomalies signalées » n'est pas cochée.
   Si le modèle est indisponible ou si la lecture échoue, « Saisir à la main »
   ouvre la même étape avec un transport vide.
3. **Packing List & Proforma** — les deux PDF sont affichés, consultables et
   téléchargeables. « Préparer l'e-mail Outlook » télécharge un brouillon
   `.eml` contenant les pièces jointes (voir § 7).

Onglet **Paramétrage** : tout ce qui est fixe d'un transport à l'autre mais
peut changer avec le temps (§ 5).

Aucun transport n'est conservé : fermer l'onglet du navigateur ou lancer un
« Nouveau transport » efface le travail en cours (l'application demande
confirmation). Passer d'un onglet du module à l'autre ne perd rien.

## 2. Principe : le modèle transcrit, Python raisonne

Le endpoint de serving (`settings.llm_endpoint`, le même que l'assistant) ne
fait qu'une chose : **recopier** ce qui est imprimé sur les pages dans un JSON
de forme fixe. Il ne somme rien, ne dédoublonne rien, ne compare rien.

Tout le reste — regroupement des articles, sommes, proposition du transport,
contrôles — est du Python déterministe et testé (`rapprochement.py`). Deux
lectures identiques donnent donc toujours la même proposition, et chaque
chiffre affiché peut être expliqué.

### Lecture d'un PDF

| Étape | Module | Détail |
| --- | --- | --- |
| Ouverture | `lecture_pdf.py` | Vérifie la signature `%PDF-`, la taille, le nombre de pages ; refuse un PDF protégé ou endommagé avec un message lisible. |
| Rendu | `lecture_pdf.py` | Chaque page devient une image PNG en niveaux de gris (plus grand côté 1568 px) ; la couche texte est extraite quand elle existe. |
| Appels | `extraction.py` | 4 pages par appel, les lots d'un même document en parallèle. Image **et** texte de chaque page sont envoyés. |
| Reprise | `extraction.py` | Réponse tronquée → le lot est coupé en deux et rejoué. JSON illisible → une relance corrective, puis une erreur explicite. |
| Fusion | `extraction.py` | Les lots sont réunis ; une valeur d'en-tête qui diffère d'une page à l'autre devient une alerte. |

Le BL de l'ERP est un PDF **sans couche texte** (image seule) : ses chiffres
sont déchiffrés sur l'image. C'est signalé à chaque transport (contrôle
« Bordereau lu sur image ») et c'est la raison d'être des sommes recoupées.
Les factures ont une couche texte, jointe à l'image.

### Le piège des lignes répétées du BL

Quand les lots d'un article ne tiennent pas sur une page, l'ERP **réimprime
l'en-tête de l'article** sur la page suivante, avec la même quantité
« Expédié » (le total de l'article). Sommer cette colonne compterait l'article
deux ou trois fois.

La quantité d'un article est donc **la somme de la colonne « Quantité / UC »**
de ses unités de conditionnement, toutes pages confondues :

- les blocs d'un même article (même n° d'article ou même référence client) sont
  fusionnés ; un bloc sans en-tête est rattaché à l'article en cours ;
- une UC lue deux fois (même numéro) n'est comptée qu'une fois ;
- la colonne « Expédié » ne sert que de **recoupement** : si elle diffère de la
  somme, c'est une anomalie (`bl_somme_expedie`).

Sur le transport de référence : 14 UC × 8 = 112 (pages 1 et 2) et
28 UC × 8 = 224 (pages 3 à 5), soit 42 palettes.

## 3. Contrôles de cohérence

Trois niveaux : **anomalie** (à acquitter avant de valider), **avertissement**,
**information**.

| Code | Niveau | Ce qui est vérifié |
| --- | --- | --- |
| `facture_autre_bl` | anomalie | Le n° de BL porté par une facture n'est pas celui du BL chargé (zéros de tête ignorés). |
| `quantite_differente` | anomalie | Pour un article, somme des quantités du BL ≠ somme des quantités facturées. |
| `article_non_facture`, `article_non_livre` | anomalie | Article présent d'un seul côté. |
| `reference_client_differente` | anomalie | Référence client différente entre le BL et la facture pour un même article. |
| `bl_somme_expedie` | anomalie | Somme « Quantité / UC » ≠ colonne « Expédié ». |
| `bl_quantite_illisible`, `bl_article_sans_reference`, `bl_numero_absent`, `bl_sans_ligne` | anomalie | Lecture incomplète du BL. |
| `facture_numero_absent`, `facture_en_double` | anomalie | Facture sans numéro lisible ; même facture chargée deux fois (la seconde est ignorée). |
| `bl_type_document`, `facture_type_document` | anomalie | Le fichier déposé n'est pas du type attendu. |
| `article_non_parametre`, `emballage_non_parametre` | anomalie | Référence ou type d'UC absent du paramétrage : désignation et poids à saisir. |
| `aucune_facture`, `facture_sans_ligne` | avertissement | Pas de facture, ou facture sans ligne lisible. |
| `facture_sans_bl` | avertissement | Facture sans n° de BL lisible. |
| `facture_calcul_ligne`, `facture_calcul_total` | avertissement | Quantité × prix ≠ montant de ligne ; somme des lignes ≠ total HT. |
| `bl_expedie_variable` | avertissement | « Expédié » diffère entre deux en-têtes du même article. |
| `bl_nombre_uc`, `bl_total_um` | avertissement | Nombre d'UC listées ≠ nombre annoncé ; total d'UM du pied de page. |
| `bl_uc_en_double` | avertissement | UC lue deux fois, comptée une seule. |
| `commande_differente`, `ordre_absent_facture` | avertissement | Commande ou numéro d'ordre discordant entre BL et factures. |
| `poids_net`, `poids_brut` | avertissement | Poids calculé (quantité × poids unitaire) éloigné du poids du BL au-delà de la tolérance (1 % par défaut). |
| `incoterm_different` | avertissement | Le code incoterm (3 lettres) du BL diffère du paramétrage. Le lieu n'est pas comparé. |
| `lecture_incertaine` | avertissement | Le modèle a signalé un passage peu lisible. |
| `hs_code_different` | information | La nomenclature des factures diffère du HS code paramétré. |
| `bl_image` | information | BL sans couche texte, lu sur image. |

## 4. Ce que contiennent les deux documents

Reproduction fidèle du modèle Excel (trois feuilles) :

- **Packing List, page 1** — marchandise : une ligne par article du BL
  (référence client, désignation, quantité, poids brut unitaire et total),
  numéros de factures et de commandes, nombre de palettes, incoterm, HS code.
- **Packing List, page 2** — emballages consignés : nombre, poids, dimension.
- **Proforma Invoice** — emballages consignés uniquement, avec leur valeur en
  douane (« VALUE FOR CUSTOMS ONLY »). Son numéro est le numéro du BL.

La **date est toujours celle du jour**, calculée côté serveur dans le fuseau
`Europe/Paris` : elle ne vient ni du poste de l'utilisateur ni des documents.

Les PDF sont générés par `documents.py` (reportlab, police Helvetica). Les
caractères hors Latin-1 sont translittérés (« Đ » → « D »).

## 5. Paramétrage

| Rubrique | Contenu |
| --- | --- |
| Émetteur | Raison sociale, coordonnées, contact, texte du cachet, pied de page. |
| Client | Code client, n° de TVA, adresses postale, de livraison et de facturation. |
| Expédition | Incoterm, dimension d'une palette, HS codes (marchandise, emballages), unité de poids, devise. |
| Articles | Par référence client : désignation et poids brut unitaire. |
| Emballages | Par type d'UC : désignations, poids unitaire, valeur unitaire en douane. |
| Mentions | Textes fixes des pages d'emballages ; numérotation optionnelle des lignes. |
| E-mail | Destinataires, copie, objet, corps, pièces à joindre. |
| Contrôles | Tolérance sur les poids. |

Les valeurs d'origine (`parametres_par_defaut()`) reprennent le modèle Excel
**tel quel**. « Valeurs d'origine » les recharge dans le formulaire.

### Stockage

Une seule ligne JSON dans la table Lakebase `param_douane`
(`cle`, `valeur jsonb`, `modifie_par`, `modifie_le`). Pas d'historique.

La table est déclarée dans `src/jobs/lakebase_schema.py` (`TABLES_PARAM`) : le
job d'ingestion la crée (`CREATE TABLE IF NOT EXISTS`) et accorde les droits au
service principal de l'application.

- Tant que la table n'existe pas, la lecture renvoie les valeurs d'origine et
  le module fonctionne.
- L'enregistrement, lui, échoue avec un message qui nomme le remède :
  **lancer une fois le job d'ingestion**.

## 6. API

Toutes les routes sont sous `/api/douane`. Aucune ne garde d'état entre deux
appels : le navigateur détient le transport en cours.

| Méthode | Route | Rôle |
| --- | --- | --- |
| GET | `/etat` | Disponibilité du modèle, limites, date du jour. |
| GET | `/parametres` | Paramétrage en vigueur et son origine. |
| GET | `/parametres/defauts` | Valeurs d'origine. |
| PUT | `/parametres` | Enregistre le paramétrage. |
| POST | `/extraction/bl` | Lit un BL (multipart, champ `fichier`). |
| POST | `/extraction/facture` | Lit une facture (multipart, champ `fichier`). |
| POST | `/rapprochement` | `{bl, factures}` → proposition + contrôles. |
| POST | `/documents/packing-list.pdf` | Transport validé → PDF. |
| POST | `/documents/proforma.pdf` | Transport validé → PDF. |
| POST | `/courriel` | Transport + fichiers d'origine → brouillon `.eml`. |

Codes d'erreur : 422 document illisible ou saisie refusée, 502 échec du
modèle, 503 modèle ou base indisponible.

## 7. L'e-mail Outlook

Une application web ne peut pas ouvrir Outlook avec des pièces jointes : le
lien `mailto:` n'en transporte pas. Le bouton télécharge donc un fichier
`Transport_<n° BL>.eml` marqué `X-Unsent: 1`.

- **Outlook classique (Windows)** : un double-clic ouvre un nouveau message,
  destinataires, objet, corps et pièces jointes déjà en place. Il reste à
  cliquer sur Envoyer.
- **« Nouvel Outlook » et Outlook sur le web** : le fichier s'ouvre en lecture
  seule. Il faut alors utiliser « Transférer » ou joindre les PDF à la main.

L'objet et le corps acceptent les variables `{numero_bl}`, `{factures}`,
`{commandes}`, `{date}`, `{nombre_palettes}` et `{pieces_jointes}`.

## 8. Organisation du code

```
app/server/douane/
  reglages.py        réglages techniques (variables DOUANE_*)
  parametres.py      paramètres métier et valeurs d'origine
  depot.py           lecture / écriture de param_douane
  modeles.py         types échangés (lecture tolérante, transport strict)
  lecture_pdf.py     PDF → pages (image + texte)
  modele_ia.py       appel du endpoint de serving
  extraction.py      consignes de transcription, lots, reprises, fusion
  rapprochement.py   consolidation, proposition, contrôles (fonctions pures)
  documents.py       Packing List et Proforma Invoice (PDF)
  courriel.py        brouillon .eml
  service.py         façade appelée par les routes
  routes.py          /api/douane

app/client/src/
  Racine.tsx              accueil / Backflush / Douane
  state/module.tsx        module courant, navigation, garde de sortie
  pages/Accueil.tsx       page d'accueil
  douane/                 module douane (étapes, paramétrage, API, styles)
```

Navigation sans routeur : `/` est l'accueil, `/douane` et
`/douane/parametrage` le module douane, toute autre adresse le module
Backflush.

## 9. Déploiement

1. `app/requirements.txt` ajoute `reportlab`, `pypdfium2`, `pillow` et
   `python-multipart` : un `bundle deploy` suivi d'un redémarrage de
   l'application les installe.
2. **Lancer une fois le job d'ingestion** pour créer `param_douane` et ses
   droits. Sans cela, le module fonctionne avec les valeurs d'origine mais le
   paramétrage ne peut pas être enregistré.
3. Le endpoint de serving doit accepter des **images** en entrée (c'est le cas
   des modèles Claude). Aucune nouvelle ressource ni permission n'est requise.

### Réglages techniques

Variables d'environnement facultatives, préfixées `DOUANE_`. Ne les déclarer
dans `app.yaml` que pour s'écarter du défaut.

| Variable | Défaut | Rôle |
| --- | --- | --- |
| `DOUANE_TAILLE_MAX_FICHIER_MO` | 15 | Taille maximale d'un PDF. |
| `DOUANE_FACTURES_MAX` | 20 | Factures par transport. |
| `DOUANE_PAGES_MAX` | 40 | Pages par document. |
| `DOUANE_PAGES_PAR_APPEL` | 4 | Pages envoyées par appel au modèle. |
| `DOUANE_APPELS_PARALLELES` | 4 | Appels simultanés pour un document. |
| `DOUANE_LONG_COTE_PX` | 1568 | Plus grand côté de l'image d'une page. |
| `DOUANE_LLM_MAX_TOKENS` | 8000 | Plafond de la réponse d'un appel. |
| `DOUANE_DELAI_APPEL_S` | 100 | Délai d'un appel. |
| `DOUANE_FUSEAU` | Europe/Paris | Fuseau de la date des documents. |

## 10. Tests

- `tests/test_douane_rapprochement.py` — consolidation du BL (en-têtes
  répétés, blocs sans en-tête, doublons), proposition, chaque contrôle.
- `tests/test_douane_extraction.py` — lots, troncature, JSON invalide, fusion.
- `tests/test_douane_documents.py` — PDF, courriel, paramètres.
- `tests/test_douane_api.py` — routes, avec un modèle factice.

Le jeu de données `tests/douane_jeu.py` est **synthétique** : il reproduit la
structure du BL de référence, mais aucun document client n'est versionné.

## 11. Limites connues

- **Les consignes de transcription n'ont pas encore été exercées contre le
  endpoint réel** : il n'est pas joignable depuis l'environnement de
  développement. Tout le reste a été vérifié avec les trois PDF de référence et
  un modèle factice. Le premier transport réel est donc à relire avec
  attention ; les contrôles de somme sont là pour rattraper une erreur de
  lecture.
- Le BL étant une image, un chiffre isolé peut être mal lu. Les recoupements
  (somme des UC = « Expédié » = quantité facturée) garantissent la cohérence
  d'ensemble, pas chaque numéro de lot.
- Pas d'historique des transports ni du paramétrage.
- Le brouillon `.eml` ne s'ouvre en mode rédaction que dans Outlook classique.
