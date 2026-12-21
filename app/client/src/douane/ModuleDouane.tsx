/**
 * Module « Gestion Douane » : deux onglets, un transport en cours.
 *
 * Les deux onglets restent montés en permanence — l'inactif est seulement
 * masqué. Passer au paramétrage pour ajouter un article manquant, puis revenir,
 * ne doit perdre ni les fichiers chargés ni les corrections en cours.
 */

import { useCallback, useEffect, useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { EnteteModule } from '@/components/EnteteModule'
import { useModule } from '@/state/module'

import { apiDouane } from './api'
import { NouveauTransport } from './NouveauTransport'
import { Parametrage } from './Parametrage'
import { useTransport } from './useTransport'

import './douane.css'

type Onglet = 'transport' | 'parametrage'

const CHEMINS: Record<Onglet, string> = {
  transport: '/douane',
  parametrage: '/douane/parametrage',
}

const ongletDepuisChemin = (chemin: string): Onglet =>
  /^\/douane\/parametrage\/?$/.test(chemin) ? 'parametrage' : 'transport'

export function ModuleDouane() {
  const { garderAvantDeQuitter } = useModule()
  const [onglet, setOnglet] = useState<Onglet>(() => ongletDepuisChemin(window.location.pathname))
  const [parametrageModifie, setParametrageModifie] = useState(false)

  const etatDouane = useQuery({ queryKey: ['douane', 'etat'], queryFn: apiDouane.etat })
  const parametres = useQuery({ queryKey: ['douane', 'parametres'], queryFn: apiDouane.parametres })
  const actions = useTransport(etatDouane.data?.limites)

  useEffect(() => {
    const surRetour = () => setOnglet(ongletDepuisChemin(window.location.pathname))
    window.addEventListener('popstate', surRetour)
    return () => window.removeEventListener('popstate', surRetour)
  }, [])

  const allerOnglet = useCallback((cible: Onglet) => {
    setOnglet(cible)
    window.history.pushState(null, '', CHEMINS[cible])
    window.scrollTo(0, 0)
  }, [])

  // Quitter le module démonte tout : on prévient s'il y a quelque chose à perdre.
  const aPerdre = actions.travailEnCours || parametrageModifie
  useEffect(() => {
    if (!aPerdre) return undefined
    const retirer = garderAvantDeQuitter(() =>
      window.confirm(
        parametrageModifie
          ? 'Le paramétrage modifié n’est pas enregistré. Quitter le module quand même ?'
          : 'Le transport en cours sera perdu. Quitter le module quand même ?',
      ),
    )
    const surFermeture = (evenement: BeforeUnloadEvent) => evenement.preventDefault()
    window.addEventListener('beforeunload', surFermeture)
    return () => {
      retirer()
      window.removeEventListener('beforeunload', surFermeture)
    }
  }, [aPerdre, parametrageModifie, garderAvantDeQuitter])

  return (
    <div className="coquille">
      <EnteteModule titre="Gestion Douane" sousTitre="Packing List & Proforma Invoice">
        <nav className="nav" aria-label="Onglets du module douane">
          <button
            type="button"
            className="nav__lien"
            aria-current={onglet === 'transport' ? 'page' : undefined}
            onClick={() => allerOnglet('transport')}
          >
            Nouveau transport
          </button>
          <button
            type="button"
            className="nav__lien"
            aria-current={onglet === 'parametrage' ? 'page' : undefined}
            onClick={() => allerOnglet('parametrage')}
          >
            Paramétrage
            {parametrageModifie && <span className="d-point" title="Modifications non enregistrées" />}
          </button>
        </nav>
      </EnteteModule>

      <main className="contenu d-contenu">
        <div hidden={onglet !== 'transport'}>
          <NouveauTransport
            actions={actions}
            etatDouane={etatDouane.data}
            parametres={parametres.data?.parametres}
            versionParametres={parametres.data?.modifie_le ?? null}
            onParametrer={() => allerOnglet('parametrage')}
          />
        </div>
        <div hidden={onglet !== 'parametrage'}>
          <Parametrage requete={parametres} onModifie={setParametrageModifie} />
        </div>
      </main>
    </div>
  )
}
