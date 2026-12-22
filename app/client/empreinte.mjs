/**
 * Empreinte des sources de l'interface.
 *
 * L'interface compilée (`app/server/static`) n'est pas versionnée : c'est un
 * artefact de build. Rien ne dit donc, à la lecture d'un dossier déployé, si
 * elle correspond encore aux sources qui l'accompagnent. Or une interface
 * périmée ne provoque aucune erreur : l'application démarre, l'API répond, et
 * les écrans affichés sont ceux de la version précédente.
 *
 * Chaque compilation dépose donc ici une empreinte des sources dont elle est
 * issue (dernière étape du script `build` de `package.json`). Au déploiement,
 * `app/construire_interface.mjs` recalcule l'empreinte des sources reçues et la
 * compare : identique, il n'y a rien à faire ; différente ou absente, il
 * recompile.
 *
 * L'empreinte porte sur les octets tels qu'ils sont déposés, sans normaliser
 * les fins de ligne : le fichier compilé sur un poste et le fichier téléversé
 * sont les mêmes octets, c'est tout ce qui compte.
 *
 * Ce module ne fait rien par lui-même : `inscrire_empreinte.mjs` est le point
 * d'entrée appelé par `npm run build`.
 */
import { createHash } from 'node:crypto'
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const CLIENT = dirname(fileURLToPath(import.meta.url))

/** Dossier où Vite écrit l'interface compilée (voir `vite.config.ts`). */
export const DOSSIER_COMPILE = resolve(CLIENT, '..', 'server', 'static')
export const FICHIER_EMPREINTE = join(DOSSIER_COMPILE, 'empreinte-sources.txt')

/** Tout ce dont dépend le résultat de la compilation, et rien d'autre. */
const FICHIERS = [
  'index.html',
  'package.json',
  'package-lock.json',
  'tsconfig.json',
  'vite.config.ts',
  // Le calcul lui-même : le modifier doit invalider les empreintes déjà inscrites.
  'empreinte.mjs',
]
const DOSSIERS = ['src', 'public']

/**
 * Fichiers que Git ignore et qui ne sont donc jamais téléversés : les compter
 * donnerait une empreinte différente sur le poste et dans le conteneur, et une
 * recompilation inutile à chaque déploiement.
 */
function estIgnore(nom) {
  return nom.startsWith('.') || nom === 'node_modules' || nom.endsWith('.tsbuildinfo') || nom.endsWith('.log')
}

function lister(dossier, relatif) {
  const chemins = []
  for (const entree of readdirSync(join(dossier, relatif), { withFileTypes: true })) {
    if (estIgnore(entree.name)) continue
    // Séparateur « / » sur tous les systèmes : l'empreinte ne doit pas dépendre
    // de la machine qui la calcule.
    const chemin = `${relatif}/${entree.name}`
    if (entree.isDirectory()) chemins.push(...lister(dossier, chemin))
    else if (entree.isFile()) chemins.push(chemin)
  }
  return chemins
}

/** Empreinte SHA-256 des sources de l'interface situées dans `dossier`. */
export function empreinteSources(dossier = CLIENT) {
  const chemins = [
    ...FICHIERS.filter((nom) => existsSync(join(dossier, nom))),
    ...DOSSIERS.filter((nom) => existsSync(join(dossier, nom))).flatMap((nom) => lister(dossier, nom)),
  ].sort()

  const condense = createHash('sha256')
  for (const chemin of chemins) {
    const contenu = readFileSync(join(dossier, chemin))
    // Nom et taille encadrent le contenu : deux fichiers dont on déplacerait la
    // frontière ne peuvent pas donner la même empreinte.
    condense.update(`${chemin}\0${contenu.length}\0`)
    condense.update(contenu)
  }
  return condense.digest('hex')
}

/** Empreinte inscrite par la dernière compilation, ou `null` s'il n'y en a pas. */
export function empreinteCompilee() {
  if (!existsSync(FICHIER_EMPREINTE)) return null
  return readFileSync(FICHIER_EMPREINTE, 'utf8').trim() || null
}

/** Inscrit l'empreinte des sources à côté de l'interface qui vient d'être compilée. */
export function inscrireEmpreinte() {
  const empreinte = empreinteSources()
  mkdirSync(DOSSIER_COMPILE, { recursive: true })
  writeFileSync(FICHIER_EMPREINTE, `${empreinte}\n`)
  return empreinte
}
