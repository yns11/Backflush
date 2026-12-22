/**
 * Client HTTP du module « MAF / Hambach ».
 *
 * Tout est en lecture, et tous les filtres voyagent dans la chaîne de requête :
 * les exports se téléchargent par la même adresse que la table qu'ils
 * reproduisent, à l'extension près.
 */

import { ErreurApi } from '@/api/client'

import type {
  FicheArticle,
  JourStock,
  LigneStock,
  Page,
  Perimetre,
  Qualite,
  Selection,
  Sens,
  SyntheseArticle,
  VueLignes,
} from './types'

type Parametres = Record<string, string | number | boolean | string[] | null | undefined>

/** Chaîne de requête ; les valeurs vides sont omises, les listes répétées. */
function requete(parametres: Parametres): string {
  const query = new URLSearchParams()
  for (const [cle, valeur] of Object.entries(parametres)) {
    if (valeur === null || valeur === undefined || valeur === '' || valeur === false) continue
    if (Array.isArray(valeur)) valeur.forEach((element) => query.append(cle, element))
    else query.set(cle, String(valeur))
  }
  return query.toString()
}

function selectionEnParametres(selection: Selection, recherche?: string): Parametres {
  return {
    magasin: selection.magasin,
    debut: selection.debut,
    fin: selection.fin,
    categories: selection.categories,
    programmes: selection.programmes,
    recherche: recherche?.trim() || null,
  }
}

async function lireErreur(reponse: Response): Promise<ErreurApi> {
  const corps = await reponse.json().catch(() => null)
  const lire = (cle: string): string | undefined =>
    corps && typeof corps === 'object' && cle in corps
      ? String((corps as Record<string, unknown>)[cle])
      : undefined
  return new ErreurApi(
    lire('erreur') ?? `Erreur ${reponse.status}`,
    reponse.status,
    lire('type'),
    lire('detail'),
  )
}

async function lire<T>(chemin: string, parametres: Parametres = {}): Promise<T> {
  const chaine = requete(parametres)
  let reponse: Response
  try {
    reponse = await fetch(chaine ? `${chemin}?${chaine}` : chemin)
  } catch {
    throw new ErreurApi('Le serveur est injoignable. Vérifiez votre connexion.', 0)
  }
  if (!reponse.ok) throw await lireErreur(reponse)
  return (await reponse.json()) as T
}

export interface RequeteLignes {
  vue: VueLignes
  recherche: string
  tri: string
  sens: Sens
  page: number
  taille: number
}

export interface RequeteArticles {
  enEcart: boolean
  recherche: string
  tri: string
  sens: Sens
  page: number
  taille: number
}

export const apiHambach = {
  perimetre: () => lire<Perimetre>('/api/hambach/perimetre'),

  jours: (selection: Selection) =>
    lire<{ jours: JourStock[] }>('/api/hambach/jours', selectionEnParametres(selection)).then(
      (reponse) => reponse.jours,
    ),

  lignesJour: (selection: Selection, jour: string, r: RequeteLignes) =>
    lire<Page<LigneStock>>(`/api/hambach/jours/${jour}/articles`, {
      ...selectionEnParametres(selection, r.recherche),
      vue: r.vue,
      tri: r.tri,
      sens: r.sens,
      page: r.page,
      taille: r.taille,
    }),

  articles: (selection: Selection, r: RequeteArticles) =>
    lire<Page<SyntheseArticle>>('/api/hambach/articles', {
      ...selectionEnParametres(selection, r.recherche),
      en_ecart: r.enEcart,
      tri: r.tri,
      sens: r.sens,
      page: r.page,
      taille: r.taille,
    }),

  article: (selection: Selection, itemId: string) =>
    lire<FicheArticle>('/api/hambach/article', {
      ...selectionEnParametres(selection),
      item_id: itemId,
    }),

  qualite: (magasin: string) => lire<Qualite>('/api/hambach/qualite', { magasin }),
}

/* -------------------------------------------------------------------------
   Exports
   ------------------------------------------------------------------------- */

export type FormatExport = 'xlsx' | 'csv'

export const exportsHambach = {
  jour: (
    selection: Selection,
    jour: string,
    r: Pick<RequeteLignes, 'vue' | 'recherche' | 'tri' | 'sens'>,
    format: FormatExport,
  ) =>
    telecharger(`/api/hambach/export/jour.${format}`, {
      ...selectionEnParametres(selection, r.recherche),
      jour,
      vue: r.vue,
      tri: r.tri,
      sens: r.sens,
    }),

  articles: (
    selection: Selection,
    r: Pick<RequeteArticles, 'enEcart' | 'recherche' | 'tri' | 'sens'>,
    format: FormatExport,
  ) =>
    telecharger(`/api/hambach/export/articles.${format}`, {
      ...selectionEnParametres(selection, r.recherche),
      en_ecart: r.enEcart,
      tri: r.tri,
      sens: r.sens,
    }),

  classeur: (selection: Selection) =>
    telecharger('/api/hambach/export/classeur.xlsx', selectionEnParametres(selection)),
}

/**
 * Télécharge un export par `fetch` plutôt que par un simple lien : une erreur
 * du serveur (plafond dépassé, base indisponible) revient alors comme un
 * message lisible, pas comme un fichier JSON enregistré sous un nom en `.xlsx`.
 */
async function telecharger(chemin: string, parametres: Parametres): Promise<string> {
  let reponse: Response
  try {
    reponse = await fetch(`${chemin}?${requete(parametres)}`)
  } catch {
    throw new ErreurApi('Le serveur est injoignable. Vérifiez votre connexion.', 0)
  }
  if (!reponse.ok) throw await lireErreur(reponse)

  const blob = await reponse.blob()
  const entete = reponse.headers.get('Content-Disposition') ?? ''
  const encode = /filename\*=UTF-8''([^;]+)/i.exec(entete)
  const nom = encode?.[1] ? decodeURIComponent(encode[1]) : (chemin.split('/').pop() ?? 'export')

  const url = URL.createObjectURL(blob)
  const lien = document.createElement('a')
  lien.href = url
  lien.download = nom
  document.body.appendChild(lien)
  lien.click()
  lien.remove()
  // Libération différée : révoquer immédiatement annulerait le téléchargement
  // sur certains navigateurs.
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
  return nom
}
