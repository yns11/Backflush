/**
 * Onglet « Nouveau transport » : le fil des trois étapes.
 */

import { EtapeDocuments } from './EtapeDocuments'
import { EtapeEdition } from './EtapeEdition'
import { EtapeVerification } from './EtapeVerification'
import type { EtatDouane, ParametresDouane } from './types'
import type { ActionsTransport, Etape } from './useTransport'

const ETAPES: Array<{ cle: Etape; titre: string; aide: string }> = [
  { cle: 'documents', titre: 'Documents', aide: 'Charger le BL et les factures' },
  { cle: 'verification', titre: 'Vérification', aide: 'Contrôler et confirmer les valeurs' },
  { cle: 'edition', titre: 'Packing List & Proforma', aide: 'Consulter, télécharger, envoyer' },
]

export function NouveauTransport({
  actions,
  etatDouane,
  parametres,
  versionParametres,
  onParametrer,
}: {
  actions: ActionsTransport
  etatDouane: EtatDouane | undefined
  parametres: ParametresDouane | undefined
  versionParametres: string | null
  onParametrer: () => void
}) {
  const { etat } = actions
  const rang = ETAPES.findIndex((etape) => etape.cle === etat.etape)
  // On peut revenir à une étape déjà franchie, pas sauter par-dessus une étape à faire.
  const atteignable = (cle: Etape) =>
    cle === 'documents' ||
    (cle === 'verification' && etat.transport !== null) ||
    (cle === 'edition' && etat.packingList !== null)
  const occupe = etat.analyseEnCours || etat.editionEnCours

  return (
    <div className="pile">
      <ol className="d-fil" aria-label="Étapes du transport">
        {ETAPES.map((etape, index) => (
          <li key={etape.cle} className="d-fil__etape">
            <button
              type="button"
              className="d-fil__bouton"
              aria-current={etat.etape === etape.cle ? 'step' : undefined}
              data-fait={index < rang || undefined}
              disabled={occupe || !atteignable(etape.cle) || etat.etape === etape.cle}
              onClick={() => actions.allerEtape(etape.cle)}
            >
              <span className="d-fil__numero">{index < rang ? '✓' : index + 1}</span>
              <span>
                <span className="d-fil__titre">{etape.titre}</span>
                <span className="d-fil__aide">{etape.aide}</span>
              </span>
            </button>
          </li>
        ))}
      </ol>

      {etat.etape === 'documents' && (
        <EtapeDocuments actions={actions} etatDouane={etatDouane} versionParametres={versionParametres} />
      )}
      {etat.etape === 'verification' && (
        <EtapeVerification
          actions={actions}
          etatDouane={etatDouane}
          parametres={parametres}
          versionParametres={versionParametres}
        />
      )}
      {etat.etape === 'edition' && (
        <EtapeEdition actions={actions} parametres={parametres} onParametrer={onParametrer} />
      )}
    </div>
  )
}
