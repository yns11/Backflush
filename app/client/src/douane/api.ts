/**
 * Appels HTTP du module douane.
 *
 * Séparés du client de l'analytique pour deux raisons : le module envoie des
 * fichiers (`FormData`) et reçoit des binaires, ce que l'autre ne fait pas ; et
 * il doit pouvoir évoluer sans toucher au reste de l'application.
 */

import { ErreurApi } from '@/api/client'

import type {
  EtatDouane,
  EtatParametres,
  ExtractionBL,
  ExtractionFacture,
  ParametresDouane,
  Rapprochement,
  Transport,
} from './types'

const RACINE = '/api/douane'

/** Document reçu du serveur, prêt à être affiché ou téléchargé. */
export interface Fichier {
  nom: string
  blob: Blob
}

/**
 * Traduit une réponse en erreur lisible.
 *
 * Deux formats coexistent : celui de l'application (`{erreur, detail}`) et
 * celui de la validation FastAPI (`{detail: [{loc, msg}]}`), qui désigne le
 * champ fautif par son chemin. Le second est reformulé : « body.lignes.0.quantite :
 * Input should be greater than 0 » n'aide personne.
 */
async function erreurDepuis(reponse: Response): Promise<ErreurApi> {
  const corps: unknown = await reponse.json().catch(() => null)
  if (corps && typeof corps === 'object') {
    const objet = corps as Record<string, unknown>
    if (typeof objet.erreur === 'string') {
      return new ErreurApi(
        objet.erreur,
        reponse.status,
        typeof objet.type === 'string' ? objet.type : undefined,
        typeof objet.detail === 'string' ? objet.detail : undefined,
      )
    }
    if (Array.isArray(objet.detail)) {
      const lignes = (objet.detail as Array<{ loc?: unknown[]; msg?: string }>)
        .slice(0, 5)
        .map((element) => {
          const chemin = (element.loc ?? []).filter((segment) => segment !== 'body').join(' › ')
          const message = (element.msg ?? '').replace(/^Value error, /, '')
          return chemin ? `${chemin} : ${message}` : message
        })
      return new ErreurApi(
        'Certaines valeurs ne sont pas acceptées.',
        reponse.status,
        'Validation',
        lignes.join('\n'),
      )
    }
  }
  return new ErreurApi(
    reponse.status === 504 || reponse.status === 502
      ? "Le serveur n'a pas répondu à temps."
      : `Erreur ${reponse.status}`,
    reponse.status,
  )
}

async function requete(chemin: string, options: RequestInit = {}): Promise<Response> {
  let reponse: Response
  try {
    reponse = await fetch(`${RACINE}${chemin}`, options)
  } catch {
    throw new ErreurApi('Le serveur est injoignable. Vérifiez votre connexion.', 0)
  }
  if (!reponse.ok) throw await erreurDepuis(reponse)
  return reponse
}

async function lire<T>(chemin: string): Promise<T> {
  return (await (await requete(chemin)).json()) as T
}

async function envoyerJson<T>(chemin: string, corps: unknown, methode = 'POST'): Promise<T> {
  const reponse = await requete(chemin, {
    method: methode,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(corps),
  })
  return (await reponse.json()) as T
}

async function envoyerFichier<T>(chemin: string, fichier: File): Promise<T> {
  const formulaire = new FormData()
  formulaire.append('fichier', fichier, fichier.name)
  // Pas d'en-tête Content-Type : le navigateur pose lui-même la frontière multipart.
  return (await (await requete(chemin, { method: 'POST', body: formulaire })).json()) as T
}

function nomDepuisEntete(entete: string | null, defaut: string): string {
  const encode = /filename\*=UTF-8''([^;]+)/i.exec(entete ?? '')
  if (encode?.[1]) return decodeURIComponent(encode[1])
  return /filename="?([^";]+)"?/i.exec(entete ?? '')?.[1] ?? defaut
}

async function fichierDepuis(reponse: Response, defaut: string): Promise<Fichier> {
  return {
    nom: nomDepuisEntete(reponse.headers.get('Content-Disposition'), defaut),
    blob: await reponse.blob(),
  }
}

async function editer(chemin: string, transport: Transport, defaut: string): Promise<Fichier> {
  const reponse = await requete(chemin, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(transport),
  })
  return fichierDepuis(reponse, defaut)
}

export const apiDouane = {
  etat: () => lire<EtatDouane>('/etat'),

  parametres: () => lire<EtatParametres>('/parametres'),
  parametresDefauts: () => lire<ParametresDouane>('/parametres/defauts'),
  enregistrerParametres: (parametres: ParametresDouane) =>
    envoyerJson<EtatParametres>('/parametres', parametres, 'PUT'),

  lireBl: (fichier: File) => envoyerFichier<ExtractionBL>('/extraction/bl', fichier),
  lireFacture: (fichier: File) => envoyerFichier<ExtractionFacture>('/extraction/facture', fichier),

  rapprocher: (bl: ExtractionBL, factures: ExtractionFacture[]) =>
    envoyerJson<Rapprochement>('/rapprochement', { bl, factures }),

  packingList: (transport: Transport) =>
    editer('/documents/packing-list.pdf', transport, 'Packing_List.pdf'),
  proforma: (transport: Transport) =>
    editer('/documents/proforma.pdf', transport, 'Proforma_Invoice.pdf'),

  /**
   * Brouillon de courriel. Les originaux repartent avec la demande : le
   * serveur ne garde aucun fichier entre deux appels.
   */
  courriel: async (transport: Transport, bordereau: File | null, factures: File[]) => {
    const formulaire = new FormData()
    formulaire.append('transport', JSON.stringify(transport))
    if (bordereau) formulaire.append('bordereau', bordereau, bordereau.name)
    for (const facture of factures) formulaire.append('factures', facture, facture.name)
    const reponse = await requete('/courriel', { method: 'POST', body: formulaire })
    return fichierDepuis(reponse, 'Transport.eml')
  },
}

/** Déclenche l'enregistrement d'un fichier par le navigateur. */
export function telechargerFichier(fichier: Fichier): void {
  const url = URL.createObjectURL(fichier.blob)
  const lien = document.createElement('a')
  lien.href = url
  lien.download = fichier.nom
  document.body.appendChild(lien)
  lien.click()
  lien.remove()
  // Révoquer tout de suite annulerait le téléchargement sur certains navigateurs.
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}
