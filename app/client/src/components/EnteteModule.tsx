/**
 * En-tête commun à l'accueil et au module douane.
 *
 * Même gabarit que l'en-tête du backflush — logo, titre, navigation, bascule
 * de thème — pour que passer d'un module à l'autre ne donne pas l'impression
 * de changer d'application. Le logo ramène à l'accueil.
 */

import type { ReactNode } from 'react'

import { useModule } from '@/state/module'
import { useTheme } from '@/state/theme'

export function EnteteModule({
  titre,
  sousTitre,
  children,
}: {
  titre: string
  sousTitre: string
  /** Navigation propre au module, le cas échéant. */
  children?: ReactNode
}) {
  const { module, allerModule } = useModule()
  const { theme, basculer } = useTheme()
  const surAccueil = module === 'accueil'

  return (
    <header className="entete">
      <button
        type="button"
        className="entete__marque entete__accueil"
        onClick={() => allerModule('accueil')}
        title={surAccueil ? undefined : "Retour à l'accueil"}
        aria-label={surAccueil ? 'eMotors' : "Retour à l'accueil"}
        disabled={surAccueil}
      >
        <img src="/logo.png" alt="" className="entete__logo entete__logo--clair" />
        <img src="/logo-sombre.png" alt="" className="entete__logo entete__logo--sombre" />
        <span>
          {titre}
          <div className="entete__sous-titre">{sousTitre}</div>
        </span>
      </button>

      {children}

      <div className="entete__actions">
        {!surAccueil && (
          <button type="button" className="bouton bouton--discret" onClick={() => allerModule('accueil')}>
            <IconeModules />
            Modules
          </button>
        )}
        <button
          type="button"
          className="bouton bouton--icone"
          onClick={basculer}
          title={`Thème : ${theme === 'systeme' ? 'système' : theme === 'dark' ? 'sombre' : 'clair'}`}
          aria-label="Basculer le thème clair / sombre"
        >
          {theme === 'dark' ? '☾' : '☀'}
        </button>
      </div>
    </header>
  )
}

/** Quatre carrés : le pictogramme convenu d'un sélecteur d'applications. */
export function IconeModules() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
      <rect x="1" y="1" width="6" height="6" rx="1.5" />
      <rect x="9" y="1" width="6" height="6" rx="1.5" />
      <rect x="1" y="9" width="6" height="6" rx="1.5" />
      <rect x="9" y="9" width="6" height="6" rx="1.5" />
    </svg>
  )
}
