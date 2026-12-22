/**
 * Page d'accueil : le choix du module.
 *
 * Une porte par module, et rien d'autre. L'accueil ne charge aucune donnée :
 * il doit s'afficher même si Lakebase est injoignable, puisque le module
 * douane, lui, sait travailler sans base.
 */

import type { ReactNode } from 'react'

import { EnteteModule } from '@/components/EnteteModule'
import { useModule, type Module } from '@/state/module'

import '@/styles/accueil.css'

export function Accueil() {
  const { allerModule } = useModule()

  return (
    <div className="coquille">
      <EnteteModule titre="eMotors" sousTitre="Applications logistique et production" />
      <main className="accueil">
        <h1 className="accueil__titre">Choisissez un module</h1>
        <p className="accueil__chapeau">
          Trois outils, une même application. Vous pouvez revenir ici à tout moment par le logo ou
          le bouton « Modules ».
        </p>

        <div className="accueil__modules">
          <Porte
            module="backflush"
            onOuvrir={allerModule}
            icone={<IconeBackflush />}
            titre="Backflush"
            description="Analyse des écarts de consommation composant issus du backflush de production."
            points={[
              'Synthèse, programmes, périmètres et références',
              'Détail par ordre de fabrication',
              'Paramétrage du référentiel et assistant IA',
            ]}
          />
          <Porte
            module="douane"
            onOuvrir={allerModule}
            icone={<IconeDouane />}
            titre="Gestion Douane"
            description="Création de la Packing List et de la Proforma Invoice d'un transport, à partir du BL et des factures de l'ERP."
            points={[
              'Lecture automatique du BL et des factures',
              'Contrôle de cohérence entre les documents',
              'PDF prêts à envoyer, e-mail Outlook préparé',
            ]}
          />
          <Porte
            module="hambach"
            onOuvrir={allerModule}
            icone={<IconeHambach />}
            titre="MAF / Hambach"
            description="Rapprochement quotidien du stock délesté à Hambach : ce que l'ERP y attribue, face au relevé du logisticien."
            points={[
              'Concordance jour par jour, écarts nouveaux et résolus',
              'Historique et écart valorisé de chaque article',
              'Contrôle de l’arrivée des deux sources',
            ]}
          />
        </div>
      </main>
    </div>
  )
}

function Porte({
  module,
  onOuvrir,
  icone,
  titre,
  description,
  points,
}: {
  module: Module
  onOuvrir: (module: Module) => void
  icone: ReactNode
  titre: string
  description: string
  points: string[]
}) {
  return (
    <button type="button" className="porte" onClick={() => onOuvrir(module)}>
      <span className="porte__icone">{icone}</span>
      <span className="porte__titre">{titre}</span>
      <span className="porte__description">{description}</span>
      <ul className="porte__points">
        {points.map((point) => (
          <li key={point}>{point}</li>
        ))}
      </ul>
      <span className="porte__ouvrir">
        Ouvrir
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <path d="M3 8h10M9 4l4 4-4 4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </span>
    </button>
  )
}

/** Un écart autour d'une ligne de référence : ce que mesure le backflush. */
function IconeBackflush() {
  return (
    <svg viewBox="0 0 48 48" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M6 24h36" strokeDasharray="1 5" />
      <rect x="9" y="13" width="6" height="11" rx="1.5" />
      <rect x="21" y="24" width="6" height="12" rx="1.5" />
      <rect x="33" y="8" width="6" height="16" rx="1.5" />
      <path d="M6 42h36" />
    </svg>
  )
}

/** Deux piles de stock et le signe qui les compare : l'objet du module Hambach. */
function IconeHambach() {
  return (
    <svg viewBox="0 0 48 48" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="5" y="31" width="15" height="10" rx="1.5" />
      <rect x="5" y="19" width="15" height="10" rx="1.5" />
      <rect x="28" y="31" width="15" height="10" rx="1.5" />
      <rect x="28" y="19" width="15" height="10" rx="1.5" />
      <rect x="28" y="7" width="15" height="10" rx="1.5" />
      <path d="M7 9.5h11M7 14.5h11M10 17.5l5-11" />
    </svg>
  )
}

/** Un colis et son document visé : ce que produit le module douane. */
function IconeDouane() {
  return (
    <svg viewBox="0 0 48 48" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M5 17l14-7 14 7v16l-14 7-14-7z" />
      <path d="M5 17l14 7 14-7M19 24v16" />
      <rect x="27" y="23" width="16" height="20" rx="2" fill="var(--surface)" />
      <path d="M31 29h8M31 33h8" />
      <path d="M31 38l2.2 2 4.3-4.2" />
    </svg>
  )
}
