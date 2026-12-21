/** Formats d'affichage du module douane. */

const NOMBRE = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 3 })
const ENTIER = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 0 })
const MONTANT = new Intl.NumberFormat('fr-FR', { maximumFractionDigits: 2 })

export const nombre = (valeur: number): string => NOMBRE.format(valeur)
export const entier = (valeur: number): string => ENTIER.format(valeur)
export const montant = (valeur: number): string => MONTANT.format(valeur)

/** « 2026-12-21 » → « 21/12/2026 », sans passer par un objet Date et ses fuseaux. */
export function dateFr(iso: string | null | undefined): string {
  const [annee, mois, jour] = (iso ?? '').slice(0, 10).split('-')
  return annee && mois && jour ? `${jour}/${mois}/${annee}` : '—'
}

export function horodatage(iso: string | null): string {
  if (!iso) return ''
  const date = new Date(iso)
  return Number.isNaN(date.getTime())
    ? ''
    : date.toLocaleString('fr-FR', { dateStyle: 'short', timeStyle: 'short' })
}

export function taille(octets: number): string {
  if (octets < 1024) return `${octets} o`
  if (octets < 1024 * 1024) return `${Math.round(octets / 1024)} Ko`
  return `${(octets / (1024 * 1024)).toFixed(1).replace('.', ',')} Mo`
}

/**
 * Lit un nombre saisi à la française ou à l'anglaise : « 46,6 », « 46.6 »,
 * « 1 050,89 ». Rend `null` si la saisie n'est pas un nombre.
 */
export function lireNombre(saisie: string): number | null {
  const texte = saisie.replace(/[\s\u00a0\u202f]/g, '').replace(',', '.')
  if (texte === '' || !/^-?\d*\.?\d*$/.test(texte) || texte === '-' || texte === '.') return null
  const valeur = Number(texte)
  return Number.isFinite(valeur) ? valeur : null
}

/** Découpe une saisie libre en liste : virgule, point-virgule, barre oblique ou retour à la ligne. */
export function lireListe(saisie: string): string[] {
  return saisie
    .split(/[,;/\n]/)
    .map((element) => element.trim())
    .filter(Boolean)
}
