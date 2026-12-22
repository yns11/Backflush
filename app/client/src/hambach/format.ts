/**
 * Mise en forme propre au module : quantités de stock, écarts signés, deltas.
 *
 * Les quantités ne sont pas toutes entières (kilogrammes, litres) : on montre
 * jusqu'à trois décimales, sans zéros de remplissage — « 1 250 » pour des
 * pièces, « 12,5 » pour des kilos.
 */

const QUANTITE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 3 })
const POINTS = new Intl.NumberFormat('fr-FR', {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
})

const absent = (valeur: number | null | undefined): valeur is null | undefined =>
  valeur === null || valeur === undefined || !Number.isFinite(valeur)

/** Quantité de stock ; « — » pour un côté absent du rapprochement. */
export function quantite(valeur: number | null | undefined): string {
  return absent(valeur) ? '—' : QUANTITE.format(valeur)
}

/**
 * Écart signé : le signe « + » est toujours écrit, pour lever toute ambiguïté.
 * Le « moins » est celui que produit `Intl` pour les montants, afin qu'une
 * quantité et sa valorisation, côte à côte, portent le même signe.
 */
export function ecartSigne(valeur: number | null | undefined): string {
  if (absent(valeur)) return '—'
  if (valeur === 0) return '0'
  return `${valeur > 0 ? '+' : '-'}${QUANTITE.format(Math.abs(valeur))}`
}

/** Variation d'un taux, en points : « +1,2 pt ». */
export function deltaPoints(valeur: number | null | undefined): string {
  if (absent(valeur)) return '—'
  // Arrondi d'abord : un écart de 0,02 point s'afficherait « -0,0 pt ».
  const arrondi = Math.round(valeur * 10) / 10
  if (arrondi === 0) return '='
  return `${arrondi > 0 ? '+' : '-'}${POINTS.format(Math.abs(arrondi))} pt`
}

/** Variation d'un compte ou d'une quantité : « +12 », « −3 », « = ». */
export function deltaNombre(valeur: number | null | undefined): string {
  if (absent(valeur)) return '—'
  if (valeur === 0) return '='
  return `${valeur > 0 ? '+' : '-'}${QUANTITE.format(Math.abs(valeur))}`
}

/** « 22/12 » — pour les axes et les cellules de calendrier. */
export function jourCourt(iso: string): string {
  const [, mois, jour] = iso.slice(0, 10).split('-')
  return `${jour}/${mois}`
}

const JOURS = ['dim.', 'lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.']

/** « mar. 22/12/2026 » — le jour de la semaine aide à repérer un lundi. */
export function jourLong(iso: string): string {
  const [annee, mois, jour] = iso.slice(0, 10).split('-').map(Number)
  if (!annee || !mois || !jour) return iso
  const date = new Date(Date.UTC(annee, mois - 1, jour))
  const numero = String(jour).padStart(2, '0')
  const numeroMois = String(mois).padStart(2, '0')
  return `${JOURS[date.getUTCDay()]} ${numero}/${numeroMois}/${annee}`
}

/** Décale une date ISO de `mois` mois (négatif pour reculer), sans fuseau. */
export function decalerMois(iso: string, mois: number): string {
  const [annee, moisCourant, jour] = iso.slice(0, 10).split('-').map(Number)
  const date = new Date(Date.UTC(annee ?? 1970, (moisCourant ?? 1) - 1 + mois, jour ?? 1))
  return date.toISOString().slice(0, 10)
}
