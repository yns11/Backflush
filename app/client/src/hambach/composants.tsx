/**
 * Petits composants partagés par les onglets du module.
 */

import { useEffect, useState, type ReactNode } from 'react'

import { ErreurApi } from '@/api/client'

import type { FormatExport } from './api'
import type { Sens, Severite, Statut } from './types'

/* -------------------------------------------------------------------------
   Statut de rapprochement
   ------------------------------------------------------------------------- */

/**
 * Pictogramme et couleur de chaque statut.
 *
 * La forme porte l'information autant que la couleur : un écran en niveaux de
 * gris, ou un lecteur daltonien, distingue encore les quatre cas. « ERP seul »
 * et « logisticien seul » reprennent la couleur de leur série dans les
 * graphiques — c'est la même entité, elle garde la même teinte partout.
 */
const APPARENCE: Record<Statut, { couleur: string; forme: ReactNode }> = {
  CONCORDANT: {
    couleur: 'var(--statut-bon)',
    forme: <path d="M2.5 6.2l2.4 2.4 4.6-5" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />,
  },
  ECART: {
    couleur: 'var(--statut-serieux)',
    forme: <path d="M6 1.5l5 9H1z" fill="currentColor" />,
  },
  ERP_SEUL: {
    couleur: 'var(--serie-1)',
    forme: (
      <>
        <circle cx="6" cy="6" r="4.2" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <path d="M6 1.8a4.2 4.2 0 0 0 0 8.4z" fill="currentColor" />
      </>
    ),
  },
  LOGISTIQUE_SEUL: {
    couleur: 'var(--serie-2)',
    forme: (
      <>
        <circle cx="6" cy="6" r="4.2" fill="none" stroke="currentColor" strokeWidth="1.6" />
        <path d="M6 1.8a4.2 4.2 0 0 1 0 8.4z" fill="currentColor" />
      </>
    ),
  },
}

export function IconeStatut({ statut }: { statut: Statut }) {
  const { couleur, forme } = APPARENCE[statut]
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" style={{ color: couleur, flex: 'none' }} aria-hidden="true">
      {forme}
    </svg>
  )
}

export function PastilleStatut({
  statut,
  libelles,
}: {
  statut: Statut | null
  libelles: Record<Statut, string>
}) {
  if (!statut) return <span className="attenue">—</span>
  return (
    <span className="h-statut">
      <IconeStatut statut={statut} />
      {libelles[statut]}
    </span>
  )
}

const SEVERITES: Record<Severite, { libelle: string; classe: string }> = {
  ERREUR: { libelle: 'Bloquant', classe: 'h-severite--erreur' },
  ALERTE: { libelle: 'À surveiller', classe: 'h-severite--alerte' },
  INFO: { libelle: 'Pour information', classe: 'h-severite--info' },
}

export function PastilleSeverite({ severite, active }: { severite: Severite; active: boolean }) {
  const { libelle, classe } = SEVERITES[severite]
  return (
    <span className={`h-severite ${active ? classe : 'h-severite--ok'}`}>
      {active ? libelle : 'Conforme'}
    </span>
  )
}

/* -------------------------------------------------------------------------
   Indicateur
   ------------------------------------------------------------------------- */

export type Tendance = 'favorable' | 'defavorable' | 'neutre'

/**
 * Tuile d'indicateur. Reprend le gabarit `.kpi` du backflush, sans le clic :
 * ici la tuile informe, elle n'ouvre rien.
 */
export function Tuile({
  libelle,
  valeur,
  unite,
  aide,
  delta,
  tendance = 'neutre',
  pied,
}: {
  libelle: string
  valeur: string
  unite?: string
  /** Définition de l'indicateur, au survol. */
  aide: string
  /** Variation par rapport au jour de stock précédent, déjà mise en forme. */
  delta?: string | null
  tendance?: Tendance
  pied?: ReactNode
}) {
  return (
    <div className="kpi h-tuile" title={aide}>
      <span className="kpi__libelle">
        {libelle}
        <span className="attenue" aria-hidden="true">
          ⓘ
        </span>
      </span>
      <div className="kpi__valeur">
        {valeur}
        {unite && <span className="kpi__unite">{unite}</span>}
      </div>
      <div className="kpi__pied">
        {delta && <span className={`kpi__delta--${tendance}`}>{delta}</span>}
        {pied}
      </div>
    </div>
  )
}

/* -------------------------------------------------------------------------
   Tables : tri, pagination, recherche, export
   ------------------------------------------------------------------------- */

export interface Tri {
  cle: string
  sens: Sens
}

/**
 * En-tête de colonne triable. Un premier clic trie dans le sens le plus utile
 * pour la colonne (`sensInitial`), un second l'inverse.
 */
export function EnteteTri({
  cle,
  libelle,
  tri,
  onTri,
  droite = false,
  sensInitial = 'desc',
  aide,
}: {
  cle: string
  libelle: string
  tri: Tri
  onTri: (tri: Tri) => void
  droite?: boolean
  sensInitial?: Sens
  aide?: string
}) {
  const actif = tri.cle === cle
  const suivant: Sens = actif ? (tri.sens === 'asc' ? 'desc' : 'asc') : sensInitial
  return (
    <th
      className={droite ? 'droite' : undefined}
      aria-sort={actif ? (tri.sens === 'asc' ? 'ascending' : 'descending') : 'none'}
      title={aide}
    >
      <button type="button" className="h-entete-tri" onClick={() => onTri({ cle, sens: suivant })}>
        {libelle}
        {actif && (
          <span className="tableau__tri" aria-hidden="true">
            {tri.sens === 'asc' ? '▲' : '▼'}
          </span>
        )}
      </button>
    </th>
  )
}

export function Pagination({
  page,
  taille,
  total,
  onPage,
  nom,
}: {
  page: number
  taille: number
  total: number
  onPage: (page: number) => void
  /** Ce que comptent les lignes : « article », « jour ». */
  nom: string
}) {
  const pages = Math.max(1, Math.ceil(total / taille))
  const premier = total === 0 ? 0 : (page - 1) * taille + 1
  const dernier = Math.min(total, page * taille)
  return (
    <div className="grille__pied">
      <span className="attenue">
        {total === 0
          ? `Aucun ${nom}`
          : `${premier}–${dernier} sur ${total} ${nom}${total > 1 ? 's' : ''}`}
      </span>
      {pages > 1 && (
        <div className="rang" style={{ marginLeft: 'auto' }}>
          <button type="button" className="bouton" disabled={page <= 1} onClick={() => onPage(page - 1)}>
            Précédent
          </button>
          <span className="attenue">
            Page {page} / {pages}
          </span>
          <button type="button" className="bouton" disabled={page >= pages} onClick={() => onPage(page + 1)}>
            Suivant
          </button>
        </div>
      )}
    </div>
  )
}

/**
 * Champ de recherche temporisé : la requête part 300 ms après la dernière
 * frappe, pas à chaque lettre.
 */
export function ChampRecherche({
  valeur,
  onChangement,
  libelle,
}: {
  valeur: string
  onChangement: (valeur: string) => void
  libelle: string
}) {
  const [saisie, setSaisie] = useState(valeur)

  useEffect(() => setSaisie(valeur), [valeur])
  useEffect(() => {
    if (saisie === valeur) return undefined
    const minuterie = window.setTimeout(() => onChangement(saisie), 300)
    return () => window.clearTimeout(minuterie)
  }, [saisie, valeur, onChangement])

  return (
    <input
      type="search"
      className="champ h-recherche"
      placeholder={libelle}
      aria-label={libelle}
      value={saisie}
      onChange={(evenement) => setSaisie(evenement.target.value)}
    />
  )
}

/**
 * Boutons d'export d'une table. Le fichier reprend exactement la sélection à
 * l'écran — vue, recherche et tri compris — sans la pagination.
 */
export function BoutonsExport({
  onExport,
  desactive = false,
}: {
  onExport: (format: FormatExport) => Promise<unknown>
  desactive?: boolean
}) {
  const [enCours, setEnCours] = useState<FormatExport | null>(null)
  const [erreur, setErreur] = useState<string | null>(null)

  const lancer = async (format: FormatExport) => {
    setEnCours(format)
    setErreur(null)
    try {
      await onExport(format)
    } catch (cause) {
      setErreur(cause instanceof ErreurApi ? cause.message : "L'export a échoué.")
    } finally {
      setEnCours(null)
    }
  }

  return (
    <>
      {erreur && (
        <span className="h-erreur-export" role="alert">
          {erreur}
        </span>
      )}
      <button type="button" className="bouton" disabled={desactive || enCours !== null} onClick={() => lancer('xlsx')}>
        {enCours === 'xlsx' ? 'Export…' : 'Excel'}
      </button>
      <button type="button" className="bouton" disabled={desactive || enCours !== null} onClick={() => lancer('csv')}>
        {enCours === 'csv' ? 'Export…' : 'CSV'}
      </button>
    </>
  )
}
