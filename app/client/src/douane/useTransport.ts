/**
 * État d'un transport en cours de préparation, et les actions qui le font
 * avancer : charger des documents, les faire lire, rapprocher, valider.
 *
 * Toute la logique d'enchaînement vit ici ; les écrans ne font qu'afficher
 * l'état et appeler ces actions. Rien n'est conservé hors de la mémoire de la
 * page : le serveur ne stocke aucun fichier, et un transport abandonné ne
 * laisse aucune trace.
 */

import { useCallback, useEffect, useRef, useState } from 'react'

import { ErreurApi } from '@/api/client'

import { apiDouane, type Fichier } from './api'
import type {
  EtatDouane,
  Extraction,
  ExtractionBL,
  ExtractionFacture,
  Rapprochement,
  Transport,
} from './types'

export type Etape = 'documents' | 'verification' | 'edition'
export type StatutLecture = 'attente' | 'lecture' | 'lu' | 'erreur'

export interface Piece<T extends Extraction> {
  id: string
  fichier: File
  statut: StatutLecture
  extraction: T | null
  erreur: ErreurApi | null
}

/** Un PDF édité, affichable par son URL d'objet. */
export interface DocumentEdite extends Fichier {
  url: string
}

export interface EtatTransport {
  etape: Etape
  bl: Piece<ExtractionBL> | null
  factures: Piece<ExtractionFacture>[]
  /** Fichiers refusés au dépôt, avec la raison — affichés jusqu'au dépôt suivant. */
  refus: string[]
  analyseEnCours: boolean
  rapprochement: Rapprochement | null
  /** Version du paramétrage (`modifie_le`) utilisée par le rapprochement. */
  versionParametres: string | null
  erreurRapprochement: ErreurApi | null
  /** Le transport tel que l'utilisateur le voit et le corrige. */
  transport: Transport | null
  /** Vrai si le transport a été saisi sans analyse des documents. */
  saisieManuelle: boolean
  editionEnCours: boolean
  erreurEdition: ErreurApi | null
  packingList: DocumentEdite | null
  proforma: DocumentEdite | null
}

const INITIAL: EtatTransport = {
  etape: 'documents',
  bl: null,
  factures: [],
  refus: [],
  analyseEnCours: false,
  rapprochement: null,
  versionParametres: null,
  erreurRapprochement: null,
  transport: null,
  saisieManuelle: false,
  editionEnCours: false,
  erreurEdition: null,
  packingList: null,
  proforma: null,
}

/** Lectures simultanées. Chaque lecture mobilise déjà plusieurs appels au modèle côté serveur. */
const LECTURES_PARALLELES = 3

let compteur = 0
function nouvellePiece<T extends Extraction>(fichier: File): Piece<T> {
  compteur += 1
  return { id: `piece-${compteur}`, fichier, statut: 'attente', extraction: null, erreur: null }
}

function enErreur(erreur: unknown): ErreurApi {
  return erreur instanceof ErreurApi
    ? erreur
    : new ErreurApi("Une erreur inattendue s'est produite.", 0)
}

/** Raison de refuser un fichier avant tout envoi, ou `null` s'il est acceptable. */
function motifDeRefus(fichier: File, limites: EtatDouane['limites'] | undefined): string | null {
  const estPdf = fichier.type === 'application/pdf' || /\.pdf$/i.test(fichier.name)
  if (!estPdf) return `« ${fichier.name} » n'est pas un PDF.`
  if (fichier.size === 0) return `« ${fichier.name} » est vide.`
  if (limites && fichier.size > limites.taille_max_fichier_mo * 1024 * 1024) {
    return `« ${fichier.name} » dépasse ${limites.taille_max_fichier_mo} Mo.`
  }
  return null
}

const memeFichier = (a: File, b: File) =>
  a.name === b.name && a.size === b.size && a.lastModified === b.lastModified

export function transportVide(): Transport {
  return {
    numero_bl: '',
    factures: [],
    commandes: [],
    lignes: [{ reference_client: '', designation: '', quantite: 0, poids_brut_unitaire_kg: 0 }],
    emballages: [],
  }
}

export function useTransport(limites: EtatDouane['limites'] | undefined) {
  const [etat, setEtat] = useState<EtatTransport>(INITIAL)

  // La référence fait foi, l'état React n'en est que le reflet à l'écran.
  // Les actions sont asynchrones et s'enchaînent : « toutes les pièces
  // sont-elles lues ? » doit se décider sur l'état à l'instant de la question,
  // pas sur celui du dernier rendu — React regroupe les mises à jour, et la
  // dernière lecture terminée n'y figurerait pas encore.
  const courant = useRef(etat)

  const modifier = useCallback((maj: (precedent: EtatTransport) => EtatTransport) => {
    const suivant = maj(courant.current)
    courant.current = suivant
    setEtat(suivant)
  }, [])

  // Les URL d'objet tiennent un PDF en mémoire tant qu'elles ne sont pas
  // révoquées : on les libère dès qu'un document est remplacé, et au démontage.
  const urls = useRef<string[]>([])
  const libererDocuments = useCallback(() => {
    for (const url of urls.current) URL.revokeObjectURL(url)
    urls.current = []
  }, [])
  useEffect(() => libererDocuments, [libererDocuments])

  /** Un changement de documents périme tout ce qui en a été déduit. */
  const perimer = (precedent: EtatTransport): EtatTransport => ({
    ...precedent,
    rapprochement: null,
    erreurRapprochement: null,
  })

  // -- Dépôt des fichiers ---------------------------------------------------
  const choisirBl = useCallback(
    (fichiers: File[]) => {
      const fichier = fichiers[0]
      if (!fichier) return
      const refus = motifDeRefus(fichier, limites)
      modifier((precedent) =>
        refus
          ? { ...precedent, refus: [refus] }
          : {
              ...perimer(precedent),
              bl: nouvellePiece<ExtractionBL>(fichier),
              refus:
                fichiers.length > 1
                  ? ['Un seul bordereau par transport : seul le premier fichier a été retenu.']
                  : [],
            },
      )
    },
    [limites, modifier],
  )

  const retirerBl = useCallback(
    () => modifier((precedent) => ({ ...perimer(precedent), bl: null, refus: [] })),
    [modifier],
  )

  const ajouterFactures = useCallback(
    (fichiers: File[]) => {
      modifier((precedent) => {
        const refus: string[] = []
        const factures = [...precedent.factures]
        for (const fichier of fichiers) {
          const motif = motifDeRefus(fichier, limites)
          if (motif) refus.push(motif)
          else if (factures.some((piece) => memeFichier(piece.fichier, fichier))) {
            refus.push(`« ${fichier.name} » est déjà dans la liste.`)
          } else if (limites && factures.length >= limites.factures_max) {
            refus.push(`« ${fichier.name} » : ${limites.factures_max} factures au plus par transport.`)
          } else factures.push(nouvellePiece<ExtractionFacture>(fichier))
        }
        const ajout = factures.length > precedent.factures.length
        return { ...(ajout ? perimer(precedent) : precedent), factures, refus }
      })
    },
    [limites, modifier],
  )

  const retirerFacture = useCallback(
    (id: string) =>
      modifier((precedent) => ({
        ...perimer(precedent),
        factures: precedent.factures.filter((piece) => piece.id !== id),
        refus: [],
      })),
    [modifier],
  )

  // -- Lecture --------------------------------------------------------------
  const majPiece = useCallback(
    (id: string, maj: Partial<Piece<Extraction>>) =>
      modifier((precedent) => ({
        ...precedent,
        bl: precedent.bl?.id === id ? ({ ...precedent.bl, ...maj } as Piece<ExtractionBL>) : precedent.bl,
        factures: precedent.factures.map((piece) =>
          piece.id === id ? ({ ...piece, ...maj } as Piece<ExtractionFacture>) : piece,
        ),
      })),
    [modifier],
  )

  const lirePiece = useCallback(
    async (id: string) => {
      const { bl, factures } = courant.current
      const estBl = bl?.id === id
      const piece = estBl ? bl : factures.find((candidate) => candidate.id === id)
      if (!piece) return
      majPiece(id, { statut: 'lecture', erreur: null })
      try {
        const extraction = estBl
          ? await apiDouane.lireBl(piece.fichier)
          : await apiDouane.lireFacture(piece.fichier)
        // Si la pièce a été retirée entre-temps, la mise à jour ne trouve
        // personne et le résultat est simplement abandonné.
        majPiece(id, { statut: 'lu', extraction })
      } catch (erreur) {
        majPiece(id, { statut: 'erreur', erreur: enErreur(erreur) })
      }
    },
    [majPiece],
  )

  const rapprocher = useCallback(
    async (versionParametres: string | null) => {
      const { bl, factures } = courant.current
      if (!bl?.extraction) return
      const lues = factures.flatMap((piece) => (piece.extraction ? [piece.extraction] : []))
      modifier((precedent) => ({ ...precedent, analyseEnCours: true, erreurRapprochement: null }))
      try {
        const rapprochement = await apiDouane.rapprocher(bl.extraction, lues)
        modifier((precedent) => ({
          ...precedent,
          analyseEnCours: false,
          rapprochement,
          versionParametres,
          // Copie profonde : la proposition reste intacte, pour pouvoir y revenir.
          transport: structuredClone(rapprochement.proposition),
          saisieManuelle: false,
          etape: 'verification',
        }))
      } catch (erreur) {
        modifier((precedent) => ({
          ...precedent,
          analyseEnCours: false,
          erreurRapprochement: enErreur(erreur),
        }))
      }
    },
    [modifier],
  )

  /** Lit toutes les pièces qui ne le sont pas encore, puis rapproche si tout est lu. */
  const analyser = useCallback(
    async (versionParametres: string | null) => {
      const { bl, factures } = courant.current
      if (!bl || courant.current.analyseEnCours) return
      const aLire = [bl, ...factures].filter((piece) => piece.statut !== 'lu').map((p) => p.id)
      modifier((precedent) => ({ ...precedent, analyseEnCours: true, refus: [] }))

      const file = [...aLire]
      const ouvrier = async () => {
        for (let id = file.shift(); id; id = file.shift()) await lirePiece(id)
      }
      await Promise.all(Array.from({ length: Math.min(LECTURES_PARALLELES, file.length) }, ouvrier))

      const apres = courant.current
      const toutLu =
        apres.bl?.statut === 'lu' &&
        apres.factures.length > 0 &&
        apres.factures.every((piece) => piece.statut === 'lu')
      if (toutLu) await rapprocher(versionParametres)
      else modifier((precedent) => ({ ...precedent, analyseEnCours: false }))
    },
    [lirePiece, modifier, rapprocher],
  )

  // -- Confirmation ---------------------------------------------------------
  const saisirALaMain = useCallback(
    () =>
      modifier((precedent) => ({
        ...precedent,
        etape: 'verification',
        rapprochement: null,
        transport: precedent.saisieManuelle && precedent.transport ? precedent.transport : transportVide(),
        saisieManuelle: true,
      })),
    [modifier],
  )

  const modifierTransport = useCallback(
    (transport: Transport) => modifier((precedent) => ({ ...precedent, transport })),
    [modifier],
  )

  const retablirProposition = useCallback(
    () =>
      modifier((precedent) =>
        precedent.rapprochement
          ? { ...precedent, transport: structuredClone(precedent.rapprochement.proposition) }
          : precedent,
      ),
    [modifier],
  )

  const allerEtape = useCallback(
    (etape: Etape) => modifier((precedent) => ({ ...precedent, etape, erreurEdition: null })),
    [modifier],
  )

  /** Édite les deux PDF à partir du transport confirmé. */
  const valider = useCallback(
    async (transport: Transport) => {
      modifier((precedent) => ({ ...precedent, transport, editionEnCours: true, erreurEdition: null }))
      try {
        const [packingList, proforma] = await Promise.all([
          apiDouane.packingList(transport),
          // Sans emballage, il n'y a rien à déclarer en valeur : pas de proforma.
          transport.emballages.length > 0 ? apiDouane.proforma(transport) : Promise.resolve(null),
        ])
        libererDocuments()
        const avecUrl = (fichier: Fichier): DocumentEdite => {
          const url = URL.createObjectURL(fichier.blob)
          urls.current.push(url)
          return { ...fichier, url }
        }
        modifier((precedent) => ({
          ...precedent,
          editionEnCours: false,
          packingList: avecUrl(packingList),
          proforma: proforma ? avecUrl(proforma) : null,
          etape: 'edition',
        }))
      } catch (erreur) {
        modifier((precedent) => ({
          ...precedent,
          editionEnCours: false,
          erreurEdition: enErreur(erreur),
        }))
      }
    },
    [libererDocuments, modifier],
  )

  const reinitialiser = useCallback(() => {
    libererDocuments()
    modifier(() => INITIAL)
  }, [libererDocuments, modifier])

  /** Vrai dès qu'il y aurait quelque chose à perdre en quittant la page. */
  const travailEnCours =
    etat.bl !== null || etat.factures.length > 0 || etat.transport !== null

  return {
    etat,
    travailEnCours,
    choisirBl,
    retirerBl,
    ajouterFactures,
    retirerFacture,
    analyser,
    relire: lirePiece,
    rapprocher,
    saisirALaMain,
    modifierTransport,
    retablirProposition,
    allerEtape,
    valider,
    reinitialiser,
  }
}

export type ActionsTransport = ReturnType<typeof useTransport>
