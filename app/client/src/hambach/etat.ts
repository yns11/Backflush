/**
 * État du module, porté par l'adresse.
 *
 * Même parti pris que le reste de l'application : pas de routeur, l'URL fait
 * foi. Le chemin donne l'onglet, la chaîne de requête donne la sélection —
 * magasin, période, filtres, jour et article consultés. Un écran se partage
 * donc en copiant son adresse, et « Précédent » revient à l'onglet d'avant.
 *
 * Les changements d'onglet empilent une entrée d'historique ; les changements
 * de filtre remplacent l'entrée courante, sinon « Précédent » ferait défiler
 * chaque frappe et chaque jour parcouru.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'

import { decalerMois } from './format'
import type { Magasin, Selection } from './types'

export type Onglet = 'jour' | 'articles' | 'qualite'

/** Période glissante, ancrée sur le dernier jour de stock disponible. */
export type Periode = '1m' | '3m' | '6m' | 'tout' | 'perso'

export const PERIODES: Array<{ cle: Exclude<Periode, 'perso'>; libelle: string; mois: number | null }> = [
  { cle: '1m', libelle: '1 mois', mois: 1 },
  { cle: '3m', libelle: '3 mois', mois: 3 },
  { cle: '6m', libelle: '6 mois', mois: 6 },
  { cle: 'tout', libelle: 'Tout', mois: null },
]

const PERIODE_DEFAUT: Periode = '6m'

export interface EtatModule {
  onglet: Onglet
  magasin: string | null
  periode: Periode
  /** Bornes saisies ; n'ont d'effet que pour la période « perso ». */
  debut: string | null
  fin: string | null
  categories: string[]
  programmes: string[]
  jour: string | null
  article: string | null
}

const CHEMINS: Record<Onglet, string> = {
  jour: '/hambach',
  articles: '/hambach/articles',
  qualite: '/hambach/qualite',
}

const ISO = /^\d{4}-\d{2}-\d{2}$/

function lire(): EtatModule {
  const { pathname, search } = window.location
  const query = new URLSearchParams(search)
  const date = (cle: string) => {
    const valeur = query.get(cle)
    return valeur && ISO.test(valeur) ? valeur : null
  }
  const periode = query.get('periode')
  return {
    onglet: /^\/hambach\/articles\/?$/.test(pathname)
      ? 'articles'
      : /^\/hambach\/qualite\/?$/.test(pathname)
        ? 'qualite'
        : 'jour',
    magasin: query.get('magasin'),
    periode:
      periode === '1m' || periode === '3m' || periode === 'tout' || periode === 'perso'
        ? periode
        : PERIODE_DEFAUT,
    debut: date('du'),
    fin: date('au'),
    categories: query.getAll('cat'),
    programmes: query.getAll('prog'),
    jour: date('jour'),
    article: query.get('article'),
  }
}

function ecrire(etat: EtatModule): string {
  const query = new URLSearchParams()
  if (etat.magasin) query.set('magasin', etat.magasin)
  if (etat.periode !== PERIODE_DEFAUT) query.set('periode', etat.periode)
  if (etat.periode === 'perso') {
    if (etat.debut) query.set('du', etat.debut)
    if (etat.fin) query.set('au', etat.fin)
  }
  etat.categories.forEach((valeur) => query.append('cat', valeur))
  etat.programmes.forEach((valeur) => query.append('prog', valeur))
  if (etat.jour) query.set('jour', etat.jour)
  if (etat.article) query.set('article', etat.article)
  const chaine = query.toString()
  return chaine ? `${CHEMINS[etat.onglet]}?${chaine}` : CHEMINS[etat.onglet]
}

export function useEtatModule() {
  const [etat, setEtat] = useState<EtatModule>(lire)

  useEffect(() => {
    const surRetour = () => setEtat(lire())
    window.addEventListener('popstate', surRetour)
    return () => window.removeEventListener('popstate', surRetour)
  }, [])

  const modifier = useCallback((changement: Partial<EtatModule>) => {
    setEtat((precedent) => {
      const suivant = { ...precedent, ...changement }
      const adresse = ecrire(suivant)
      if (suivant.onglet !== precedent.onglet) {
        window.history.pushState(null, '', adresse)
        window.scrollTo(0, 0)
      } else {
        window.history.replaceState(null, '', adresse)
      }
      return suivant
    })
  }, [])

  return { etat, modifier }
}

/**
 * Sélection envoyée au serveur, résolue à partir de l'état et du magasin.
 *
 * Une période glissante se compte depuis le DERNIER JOUR DE STOCK du magasin,
 * pas depuis aujourd'hui : après trois jours sans relevé, « 1 mois » doit
 * encore montrer un mois de données, pas un mois moins trois jours.
 */
export function useSelection(etat: EtatModule, magasin: Magasin | undefined): Selection | null {
  return useMemo(() => {
    if (!magasin) return null
    let debut: string | null = null
    let fin: string | null = null
    if (etat.periode === 'perso') {
      debut = etat.debut
      fin = etat.fin
    } else {
      const mois = PERIODES.find((periode) => periode.cle === etat.periode)?.mois ?? null
      if (mois !== null && magasin.date_max) debut = decalerMois(magasin.date_max, -mois)
      // La fenêtre dépasse l'historique : c'est « tout », et autant le dire au
      // serveur ainsi — même réponse, même entrée de cache, même nom d'export.
      if (debut && magasin.date_min && debut <= magasin.date_min) debut = null
    }
    return {
      magasin: magasin.magasin,
      debut,
      fin,
      categories: etat.categories,
      programmes: etat.programmes,
    }
  }, [magasin, etat.periode, etat.debut, etat.fin, etat.categories, etat.programmes])
}
