/**
 * Compile l'interface React au déploiement, si elle ne l'est pas déjà.
 *
 * Qui l'appelle : Databricks Apps. Quand un `package.json` figure à la racine
 * du code d'une application, la plateforme exécute `npm install`, installe les
 * dépendances Python, puis lance `npm run build` avant de démarrer la commande
 * de `app.yaml`. Le `package.json` voisin n'existe que pour cela : son script
 * `build` est ce fichier.
 *
 * Pourquoi : l'interface compilée n'est pas dans Git. Un déploiement fait
 * depuis un poste la compile avant d'envoyer les fichiers ; un déploiement fait
 * depuis un dossier Git du workspace, ou directement depuis GitHub, n'a
 * personne pour le faire. Sans cette étape, l'application démarrerait sans
 * interface.
 *
 * Trois cas, décidés par l'empreinte des sources (voir `client/empreinte.mjs`) :
 *
 *   1. l'interface reçue a été compilée à partir de ces sources exactes
 *      → rien à faire, le déploiement depuis un poste reste aussi rapide ;
 *   2. aucune interface, ou une interface issue d'autres sources
 *      → compilation ici ;
 *   3. la compilation échoue → le déploiement échoue, et l'interface périmée
 *      est supprimée. Une application sans interface se remarque ; une
 *      application qui sert l'interface de la version précédente, non.
 *
 * Le cas « interface issue d'autres sources » n'est pas théorique : après un
 * déploiement depuis un poste, l'interface téléversée reste dans le dossier du
 * bundle. Un déploiement ultérieur depuis le workspace remplace les sources
 * autour d'elle sans la toucher.
 */
import { spawnSync } from 'node:child_process'
import { existsSync, rmSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

import { DOSSIER_COMPILE, empreinteCompilee, empreinteSources } from './client/empreinte.mjs'

const CLIENT = join(dirname(fileURLToPath(import.meta.url)), 'client')
const INDEX = join(DOSSIER_COMPILE, 'index.html')

function npm(...argumentsNpm) {
  console.log(`→ npm ${argumentsNpm.join(' ')}`)
  const resultat = spawnSync('npm', argumentsNpm, {
    cwd: CLIENT,
    stdio: 'inherit',
    // Sous Windows, npm est un script « .cmd » : il lui faut un interpréteur.
    shell: process.platform === 'win32',
  })
  return resultat.status === 0
}

function abandonner(raison) {
  // Ne rien laisser derrière soi qui puisse être servi à la place.
  rmSync(DOSSIER_COMPILE, { recursive: true, force: true })
  console.error(`
✗ Interface non compilée : ${raison}.

  Le déploiement s'arrête ici plutôt que de servir une interface absente ou
  périmée. Si ce conteneur ne peut pas joindre le registre npm, compilez sur un
  poste et déployez depuis ce poste : scripts/deploy.sh, ou scripts\\deploy.cmd
  sous Windows. L'interface compilée voyage alors avec le déploiement, et cette
  étape n'a plus rien à faire.
`)
  process.exit(1)
}

const attendue = empreinteSources()
const livree = empreinteCompilee()

if (livree === attendue && existsSync(INDEX)) {
  console.log(`✓ Interface déjà compilée pour ces sources (${attendue.slice(0, 12)}) : rien à faire.`)
  process.exit(0)
}

console.log(
  livree === null
    ? '→ Aucune interface compilée : compilation.'
    : '→ Interface compilée à partir d\'autres sources : recompilation.',
)

// L'interface périmée disparaît avant la compilation, pas après : la garantie
// « rien d'ancien ne peut être servi » ne doit pas reposer sur le fait que
// l'outil de compilation vide lui-même son dossier de sortie.
rmSync(DOSSIER_COMPILE, { recursive: true, force: true })

// Les outils de compilation (Vite, TypeScript) sont des devDependencies.
// « --include=dev » les impose même si l'environnement fixe NODE_ENV=production,
// auquel cas npm les écarterait et la compilation échouerait sur « vite : not found ».
const installation = existsSync(join(CLIENT, 'package-lock.json'))
  ? ['ci', '--include=dev', '--no-fund', '--no-audit']
  : ['install', '--include=dev', '--no-fund', '--no-audit']

if (!npm(...installation)) abandonner('l\'installation des dépendances a échoué')
if (!npm('run', 'build')) abandonner('la compilation a échoué')
if (!existsSync(INDEX)) abandonner('index.html est absent après la compilation')
if (empreinteCompilee() !== attendue) abandonner('l\'empreinte inscrite ne correspond pas aux sources')

console.log(`✓ Interface compilée (${attendue.slice(0, 12)}).`)
