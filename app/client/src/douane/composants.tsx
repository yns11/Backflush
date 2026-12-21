/**
 * Briques d'interface du module douane : champs de saisie, zone de dépôt,
 * messages. Aucune ne connaît le transport ni l'API.
 */

import {
  useEffect,
  useId,
  useRef,
  useState,
  type DragEvent,
  type ReactNode,
} from 'react'

import { ErreurApi } from '@/api/client'

import { lireNombre } from './format'

// -- Champs -------------------------------------------------------------------
export function Champ({
  libelle,
  aide,
  children,
  large = false,
}: {
  libelle: string
  aide?: ReactNode
  children: ReactNode
  large?: boolean
}) {
  return (
    <label className={`d-champ${large ? ' d-champ--large' : ''}`}>
      <span className="etiquette">{libelle}</span>
      {children}
      {aide && <span className="d-champ__aide">{aide}</span>}
    </label>
  )
}

export function Texte({
  valeur,
  onChangement,
  invalide = false,
  ...reste
}: {
  valeur: string
  onChangement: (valeur: string) => void
  invalide?: boolean
  placeholder?: string
  'aria-label'?: string
  className?: string
  maxLength?: number
}) {
  return (
    <input
      type="text"
      {...reste}
      className={`champ ${reste.className ?? ''}`}
      value={valeur}
      aria-invalid={invalide || undefined}
      onChange={(evenement) => onChangement(evenement.target.value)}
    />
  )
}

export function Bloc({
  valeur,
  onChangement,
  lignes = 4,
  ...reste
}: {
  valeur: string
  onChangement: (valeur: string) => void
  lignes?: number
  placeholder?: string
  'aria-label'?: string
}) {
  return (
    <textarea
      {...reste}
      className="champ d-bloc"
      rows={lignes}
      value={valeur}
      onChange={(evenement) => onChangement(evenement.target.value)}
    />
  )
}

/**
 * Saisie d'un nombre, virgule ou point acceptés.
 *
 * Le champ garde ce que l'utilisateur tape — « 46, » en cours de frappe n'est
 * pas encore un nombre, et le réécrire sous ses doigts rendrait la saisie
 * impossible. La valeur n'est transmise que lorsqu'elle est lisible ; le
 * texte se réaligne sur la valeur à la sortie du champ.
 */
export function Nombre({
  valeur,
  onChangement,
  invalide = false,
  suffixe,
  ...reste
}: {
  valeur: number
  onChangement: (valeur: number) => void
  invalide?: boolean
  suffixe?: string
  'aria-label'?: string
}) {
  const ecrire = (n: number) => (Number.isFinite(n) ? String(n).replace('.', ',') : '')
  const [texte, setTexte] = useState(() => ecrire(valeur))
  const enSaisie = useRef(false)

  // La valeur peut changer hors du champ (proposition rétablie, ligne
  // supprimée au-dessus) : le texte suit, sauf pendant la frappe.
  useEffect(() => {
    if (!enSaisie.current) setTexte(ecrire(valeur))
  }, [valeur])

  const illisible = texte.trim() !== '' && lireNombre(texte) === null

  return (
    <span className="d-nombre">
      <input
        type="text"
        inputMode="decimal"
        {...reste}
        className="champ d-nombre__saisie"
        value={texte}
        aria-invalid={invalide || illisible || undefined}
        onFocus={() => {
          enSaisie.current = true
        }}
        onChange={(evenement) => {
          setTexte(evenement.target.value)
          const lu = lireNombre(evenement.target.value)
          if (lu !== null) onChangement(lu)
          else if (evenement.target.value.trim() === '') onChangement(0)
        }}
        onBlur={() => {
          enSaisie.current = false
          setTexte(ecrire(valeur))
        }}
      />
      {suffixe && <span className="d-nombre__suffixe">{suffixe}</span>}
    </span>
  )
}

export function Case({
  coche,
  onChangement,
  children,
  desactive = false,
}: {
  coche: boolean
  onChangement: (coche: boolean) => void
  children: ReactNode
  desactive?: boolean
}) {
  return (
    <label className="d-case">
      <input
        type="checkbox"
        checked={coche}
        disabled={desactive}
        onChange={(evenement) => onChangement(evenement.target.checked)}
      />
      <span>{children}</span>
    </label>
  )
}

// -- Dépôt de fichiers ----------------------------------------------------------
export function ZoneDepot({
  titre,
  consigne,
  multiple = false,
  desactive = false,
  onFichiers,
}: {
  titre: string
  consigne: string
  multiple?: boolean
  desactive?: boolean
  onFichiers: (fichiers: File[]) => void
}) {
  const [survol, setSurvol] = useState(false)
  const saisie = useRef<HTMLInputElement>(null)
  const identifiant = useId()

  const surDepot = (evenement: DragEvent) => {
    evenement.preventDefault()
    setSurvol(false)
    if (!desactive) onFichiers(Array.from(evenement.dataTransfer.files))
  }

  return (
    <div
      className={`d-depot${survol ? ' d-depot--survol' : ''}${desactive ? ' d-depot--desactive' : ''}`}
      onDragOver={(evenement) => {
        evenement.preventDefault()
        if (!desactive) setSurvol(true)
      }}
      onDragLeave={() => setSurvol(false)}
      onDrop={surDepot}
    >
      <IconeDepot />
      <div>
        <div className="d-depot__titre">{titre}</div>
        <div className="attenue">{consigne}</div>
      </div>
      <label htmlFor={identifiant} className={`bouton${desactive ? ' d-inerte' : ''}`}>
        Parcourir…
      </label>
      {/* Champ réel, masqué visuellement mais atteignable au clavier par son libellé. */}
      <input
        ref={saisie}
        id={identifiant}
        type="file"
        accept="application/pdf,.pdf"
        multiple={multiple}
        disabled={desactive}
        className="invisible"
        onChange={(evenement) => {
          onFichiers(Array.from(evenement.target.files ?? []))
          // Sans cette remise à zéro, redéposer le même fichier ne déclenche rien.
          evenement.target.value = ''
        }}
      />
    </div>
  )
}

// -- Messages -----------------------------------------------------------------
/** Message d'erreur avec, le cas échéant, la cause et le remède transmis par le serveur. */
export function Erreur({ erreur, children }: { erreur: unknown; children?: ReactNode }) {
  const message =
    erreur instanceof ErreurApi ? erreur.message : "Une erreur inattendue s'est produite."
  const detail = erreur instanceof ErreurApi ? erreur.detail : undefined
  return (
    <div className="d-alerte d-alerte--anomalie" role="alert">
      <div className="d-alerte__titre">{message}</div>
      {detail && <div className="d-alerte__detail">{detail}</div>}
      {children}
    </div>
  )
}

export function Note({
  ton = 'information',
  titre,
  children,
}: {
  ton?: 'information' | 'avertissement' | 'anomalie' | 'succes'
  titre?: string
  children?: ReactNode
}) {
  return (
    <div className={`d-alerte d-alerte--${ton}`}>
      {titre && <div className="d-alerte__titre">{titre}</div>}
      {children && <div className="d-alerte__detail">{children}</div>}
    </div>
  )
}

export function Sablier({ libelle }: { libelle: string }) {
  return (
    <span className="d-sablier" role="status">
      <span className="d-sablier__roue" aria-hidden="true" />
      {libelle}
    </span>
  )
}

// -- Pictogrammes ---------------------------------------------------------------
const TRAIT = {
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.6,
  strokeLinecap: 'round',
  strokeLinejoin: 'round',
} as const

function IconeDepot() {
  return (
    <svg width="30" height="30" viewBox="0 0 24 24" {...TRAIT} aria-hidden="true" className="d-depot__icone">
      <path d="M12 15V4M8 8l4-4 4 4" />
      <path d="M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
    </svg>
  )
}

export function IconePdf() {
  return (
    <svg width="18" height="18" viewBox="0 0 24 24" {...TRAIT} aria-hidden="true">
      <path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" />
      <path d="M14 3v5h5M9 13h6M9 17h4" />
    </svg>
  )
}

export function IconeCourriel() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" {...TRAIT} aria-hidden="true">
      <rect x="3" y="5" width="18" height="14" rx="2" />
      <path d="M3 7l9 6 9-6" />
    </svg>
  )
}

export function IconeTelecharger() {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" {...TRAIT} aria-hidden="true">
      <path d="M12 4v11M8 11l4 4 4-4M5 20h14" />
    </svg>
  )
}

export function IconeCorbeille() {
  return (
    <svg width="14" height="14" viewBox="0 0 24 24" {...TRAIT} aria-hidden="true">
      <path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3" />
    </svg>
  )
}
