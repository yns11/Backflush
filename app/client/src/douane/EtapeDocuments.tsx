/**
 * Étape 1 — charger le bordereau et les factures, puis lancer l'analyse.
 *
 * L'analyse ne part qu'à la demande, une fois tous les fichiers déposés : la
 * lecture d'un document coûte un appel au modèle, et rien ne sert de lire une
 * facture que l'utilisateur va retirer la seconde suivante.
 */

import {
  Erreur,
  IconeCorbeille,
  IconePdf,
  Note,
  Sablier,
  ZoneDepot,
} from './composants'
import { taille } from './format'
import type { EtatDouane, Extraction } from './types'
import type { ActionsTransport, Piece } from './useTransport'

export function EtapeDocuments({
  actions,
  etatDouane,
  versionParametres,
}: {
  actions: ActionsTransport
  etatDouane: EtatDouane | undefined
  versionParametres: string | null
}) {
  const { etat } = actions
  const { bl, factures, analyseEnCours } = etat
  const iaActive = etatDouane?.ia.active ?? true
  const pieces: Piece<Extraction>[] = [...(bl ? [bl] : []), ...factures]
  const enEchec = pieces.filter((piece) => piece.statut === 'erreur')
  const complet = bl !== null && factures.length > 0
  const toutLu = complet && pieces.every((piece) => piece.statut === 'lu')

  return (
    <div className="pile d-etape">
      {!iaActive && (
        <Note ton="avertissement" titre="La lecture automatique est désactivée sur cette instance">
          Les documents ne peuvent pas être analysés. Vous pouvez saisir le transport à la main :
          les deux PDF seront créés de la même façon.
        </Note>
      )}

      <div className="d-deux-colonnes">
        <section className="carte">
          <header className="carte__entete">
            <h2 className="carte__titre">Bordereau de livraison</h2>
            <span className="carte__message">un seul par transport</span>
          </header>
          <div className="carte__corps pile">
            {bl ? (
              <LignePiece
                piece={bl}
                desactive={analyseEnCours}
                onRetirer={actions.retirerBl}
                onRelire={() => void actions.relire(bl.id)}
              />
            ) : (
              <ZoneDepot
                titre="Déposez le BL ici"
                consigne="PDF édité par l'ERP"
                desactive={analyseEnCours}
                onFichiers={actions.choisirBl}
              />
            )}
          </div>
        </section>

        <section className="carte">
          <header className="carte__entete">
            <h2 className="carte__titre">Factures</h2>
            <span className="carte__message">
              {factures.length === 0
                ? 'une ou plusieurs'
                : `${factures.length} facture${factures.length > 1 ? 's' : ''}`}
            </span>
          </header>
          <div className="carte__corps pile">
            {factures.map((piece) => (
              <LignePiece
                key={piece.id}
                piece={piece}
                desactive={analyseEnCours}
                onRetirer={() => actions.retirerFacture(piece.id)}
                onRelire={() => void actions.relire(piece.id)}
              />
            ))}
            <ZoneDepot
              titre={factures.length === 0 ? 'Déposez les factures ici' : 'Ajouter des factures'}
              consigne="Un PDF par facture — plusieurs fichiers à la fois acceptés"
              multiple
              desactive={analyseEnCours}
              onFichiers={actions.ajouterFactures}
            />
          </div>
        </section>
      </div>

      {etat.refus.length > 0 && (
        <Note ton="avertissement" titre="Fichiers non retenus">
          {etat.refus.map((motif) => (
            <div key={motif}>{motif}</div>
          ))}
        </Note>
      )}

      {enEchec.length > 0 && !analyseEnCours && (
        <Note ton="anomalie" titre="Certains documents n'ont pas pu être lus">
          Relancez leur lecture, ou retirez-les pour poursuivre avec les autres. Le rapprochement
          signalera ce qui manque.
        </Note>
      )}

      {etat.erreurRapprochement && <Erreur erreur={etat.erreurRapprochement} />}

      <div className="d-actions">
        <div className="attenue d-actions__aide">
          {analyseEnCours ? (
            <Sablier libelle="Lecture des documents en cours — comptez jusqu'à une minute par document." />
          ) : !complet ? (
            'Chargez le bordereau et au moins une facture pour lancer l’analyse.'
          ) : toutLu ? (
            'Tous les documents sont lus.'
          ) : (
            `${pieces.length} document${pieces.length > 1 ? 's' : ''} prêt${pieces.length > 1 ? 's' : ''} à être analysé${pieces.length > 1 ? 's' : ''}.`
          )}
        </div>
        <button
          type="button"
          className="bouton bouton--discret"
          disabled={analyseEnCours}
          onClick={actions.saisirALaMain}
        >
          Saisir le transport à la main
        </button>
        <button
          type="button"
          className="bouton bouton--principal d-bouton-large"
          disabled={!complet || analyseEnCours || !iaActive}
          onClick={() => void actions.analyser(versionParametres)}
        >
          {toutLu ? 'Rapprocher les documents' : enEchec.length > 0 ? 'Relancer l’analyse' : 'Analyser les documents'}
        </button>
      </div>
    </div>
  )
}

function LignePiece({
  piece,
  desactive,
  onRetirer,
  onRelire,
}: {
  piece: Piece<Extraction>
  desactive: boolean
  onRetirer: () => void
  onRelire: () => void
}) {
  const lecture = piece.extraction?.lecture
  return (
    <div className={`d-piece d-piece--${piece.statut}`}>
      <span className="d-piece__icone">
        <IconePdf />
      </span>
      <div className="d-piece__corps">
        <div className="d-piece__nom" title={piece.fichier.name}>
          {piece.fichier.name}
        </div>
        <div className="attenue">
          {taille(piece.fichier.size)}
          {lecture &&
            ` · ${lecture.pages} page${lecture.pages > 1 ? 's' : ''} · ${
              lecture.couche_texte ? 'texte' : 'image'
            } · lu en ${String(lecture.duree_s).replace('.', ',')} s`}
        </div>
        {piece.erreur && (
          <div className="d-piece__erreur" role="alert">
            {piece.erreur.message}
            {piece.erreur.detail && <span className="d-piece__detail"> {piece.erreur.detail}</span>}
          </div>
        )}
      </div>
      <Statut piece={piece} />
      {piece.statut === 'erreur' && (
        <button type="button" className="bouton" disabled={desactive} onClick={onRelire}>
          Réessayer
        </button>
      )}
      <button
        type="button"
        className="bouton bouton--icone bouton--discret"
        disabled={desactive || piece.statut === 'lecture'}
        onClick={onRetirer}
        title="Retirer ce fichier"
        aria-label={`Retirer ${piece.fichier.name}`}
      >
        <IconeCorbeille />
      </button>
    </div>
  )
}

function Statut({ piece }: { piece: Piece<Extraction> }) {
  if (piece.statut === 'lecture') return <Sablier libelle="Lecture…" />
  if (piece.statut === 'lu') return <span className="d-pastille d-pastille--succes">Lu</span>
  if (piece.statut === 'erreur') return <span className="d-pastille d-pastille--anomalie">Échec</span>
  return <span className="d-pastille">En attente</span>
}
