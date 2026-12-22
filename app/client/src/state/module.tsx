/**
 * Module actif de l'application : l'accueil, l'analytique backflush, la
 * gestion douane ou le stock de Hambach.
 *
 * Même parti pris que `navigation.tsx` : pas de routeur, le chemin de l'URL
 * fait foi. `/` est l'accueil, `/douane…` et `/hambach…` leurs modules, et
 * tout autre chemin appartient au backflush — ses écrans gardent ainsi les
 * adresses qu'ils avaient avant l'arrivée des autres modules, et les liens
 * partagés restent valides.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from 'react'

export type Module = 'accueil' | 'backflush' | 'douane' | 'hambach'

const CHEMINS: Record<Module, string> = {
  accueil: '/',
  backflush: '/synthese',
  douane: '/douane',
  hambach: '/hambach',
}

export function moduleDepuisChemin(chemin: string): Module {
  const segment = chemin.replace(/^\/+|\/+$/g, '').split('/')[0] ?? ''
  if (segment === '') return 'accueil'
  if (segment === 'douane' || segment === 'hambach') return segment
  return 'backflush'
}

interface ContexteModule {
  module: Module
  /** Change de module. Rend `false` si l'utilisateur a refusé de quitter un travail en cours. */
  allerModule: (cible: Module) => boolean
  /**
   * Déclare une vérification à passer avant de quitter le module courant
   * (saisie non enregistrée, transport en cours). Rend la fonction de retrait.
   */
  garderAvantDeQuitter: (garde: () => boolean) => () => void
}

const Contexte = createContext<ContexteModule | null>(null)

export function ModuleProvider({ children }: { children: ReactNode }) {
  const [module, setModule] = useState<Module>(() =>
    typeof window === 'undefined' ? 'accueil' : moduleDepuisChemin(window.location.pathname),
  )
  const garde = useRef<(() => boolean) | null>(null)

  useEffect(() => {
    const surRetour = () => setModule(moduleDepuisChemin(window.location.pathname))
    window.addEventListener('popstate', surRetour)
    return () => window.removeEventListener('popstate', surRetour)
  }, [])

  const allerModule = useCallback((cible: Module) => {
    if (garde.current && !garde.current()) return false
    garde.current = null
    window.history.pushState(null, '', CHEMINS[cible])
    setModule(cible)
    window.scrollTo(0, 0)
    return true
  }, [])

  const garderAvantDeQuitter = useCallback((fonction: () => boolean) => {
    garde.current = fonction
    return () => {
      if (garde.current === fonction) garde.current = null
    }
  }, [])

  const valeur = useMemo(
    () => ({ module, allerModule, garderAvantDeQuitter }),
    [module, allerModule, garderAvantDeQuitter],
  )
  return <Contexte.Provider value={valeur}>{children}</Contexte.Provider>
}

export function useModule(): ContexteModule {
  const contexte = useContext(Contexte)
  if (!contexte) throw new Error('useModule doit être utilisé dans un ModuleProvider.')
  return contexte
}
