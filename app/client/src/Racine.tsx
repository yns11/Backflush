/**
 * Racine de l'application : aiguille vers l'accueil ou vers un module.
 *
 * Chaque module est un sous-arbre autonome, monté seulement quand on y entre.
 * Le backflush interroge Lakebase dès son montage ; le monter depuis l'accueil
 * ferait dépendre la page d'accueil — et le module douane — d'une base dont
 * ils n'ont pas besoin.
 */

import { ModuleBackflush } from './App'
import { ModuleDouane } from './douane/ModuleDouane'
import { ModuleHambach } from './hambach/ModuleHambach'
import { Accueil } from './pages/Accueil'
import { ModuleProvider, useModule } from './state/module'

export function App() {
  return (
    <ModuleProvider>
      <Aiguillage />
    </ModuleProvider>
  )
}

function Aiguillage() {
  const { module } = useModule()
  if (module === 'douane') return <ModuleDouane />
  if (module === 'hambach') return <ModuleHambach />
  if (module === 'backflush') return <ModuleBackflush />
  return <Accueil />
}
