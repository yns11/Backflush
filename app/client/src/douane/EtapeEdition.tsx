/**
 * Étape 3 — les deux PDF, consultables et téléchargeables, et le courriel.
 */

import { useState } from 'react'

import { apiDouane, telechargerFichier } from './api'
import { Erreur, IconeCourriel, IconePdf, IconeTelecharger, Note, Sablier } from './composants'
import { taille } from './format'
import type { ParametresDouane } from './types'
import type { ActionsTransport, DocumentEdite } from './useTransport'

export function EtapeEdition({
  actions,
  parametres,
  onParametrer,
}: {
  actions: ActionsTransport
  parametres: ParametresDouane | undefined
  onParametrer: () => void
}) {
  const { etat } = actions
  const { packingList, proforma, transport } = etat
  if (!packingList || !transport) return null

  return (
    <div className="pile d-etape">
      <Note ton="succes" titre={`Documents du transport ${transport.numero_bl} créés`}>
        Relisez-les avant envoi. Pour corriger une valeur, revenez à la vérification : les
        documents seront recréés.
      </Note>

      <div className="d-deux-colonnes">
        <Apercu titre="Packing List" document={packingList} />
        {proforma ? (
          <Apercu titre="Proforma Invoice" document={proforma} />
        ) : (
          <section className="carte">
            <header className="carte__entete">
              <h2 className="carte__titre">Proforma Invoice</h2>
            </header>
            <div className="carte__corps attenue">
              Ce transport ne déclare aucun emballage consigné : il n'y a pas de Proforma Invoice à
              créer.
            </div>
          </section>
        )}
      </div>

      <Courriel actions={actions} parametres={parametres} onParametrer={onParametrer} />

      <div className="d-actions">
        <button type="button" className="bouton" onClick={() => actions.allerEtape('verification')}>
          ← Modifier le transport
        </button>
        <div className="d-actions__aide" />
        <button
          type="button"
          className="bouton"
          onClick={() => {
            if (window.confirm('Commencer un nouveau transport ? Les documents affichés seront fermés.')) {
              actions.reinitialiser()
            }
          }}
        >
          Nouveau transport
        </button>
      </div>
    </div>
  )
}

function Apercu({ titre, document }: { titre: string; document: DocumentEdite }) {
  return (
    <section className="carte d-apercu">
      <header className="carte__entete">
        <h2 className="carte__titre">{titre}</h2>
        <span className="carte__message d-apercu__nom" title={document.nom}>
          {document.nom} · {taille(document.blob.size)}
        </span>
        <span className="d-apercu__actions">
          <a className="bouton" href={document.url} target="_blank" rel="noreferrer">
            <IconePdf />
            Ouvrir
          </a>
          <button type="button" className="bouton bouton--principal" onClick={() => telechargerFichier(document)}>
            <IconeTelecharger />
            Télécharger
          </button>
        </span>
      </header>
      {/* `#view=FitH` : la page occupe la largeur du cadre dès l'ouverture. */}
      <iframe className="d-apercu__cadre" src={`${document.url}#view=FitH&toolbar=0`} title={`Aperçu — ${titre}`} />
    </section>
  )
}

function Courriel({
  actions,
  parametres,
  onParametrer,
}: {
  actions: ActionsTransport
  parametres: ParametresDouane | undefined
  onParametrer: () => void
}) {
  const { etat } = actions
  const [enCours, setEnCours] = useState(false)
  const [erreur, setErreur] = useState<unknown>(null)
  const [prepare, setPrepare] = useState<string | null>(null)
  const courriel = parametres?.courriel
  const transport = etat.transport

  const pieces: string[] = []
  if (courriel?.pieces_jointes.bordereau && etat.bl) pieces.push(etat.bl.fichier.name)
  if (courriel?.pieces_jointes.factures) pieces.push(...etat.factures.map((piece) => piece.fichier.name))
  if (courriel?.pieces_jointes.packing_list && etat.packingList) pieces.push(etat.packingList.nom)
  if (courriel?.pieces_jointes.proforma && etat.proforma) pieces.push(etat.proforma.nom)

  const preparer = async () => {
    if (!transport) return
    setEnCours(true)
    setErreur(null)
    try {
      const brouillon = await apiDouane.courriel(
        transport,
        etat.bl?.fichier ?? null,
        etat.factures.map((piece) => piece.fichier),
      )
      telechargerFichier(brouillon)
      setPrepare(brouillon.nom)
    } catch (echec) {
      setErreur(echec)
    } finally {
      setEnCours(false)
    }
  }

  return (
    <section className="carte">
      <header className="carte__entete">
        <h2 className="carte__titre">Envoi par e-mail</h2>
        <span className="carte__message">nouveau message Outlook, pièces jointes comprises</span>
      </header>
      <div className="carte__corps d-courriel">
        <dl className="d-fiche">
          <dt>À</dt>
          <dd>{courriel?.destinataires.join(', ') || <span className="attenue">aucun destinataire paramétré</span>}</dd>
          {courriel && courriel.copie.length > 0 && (
            <>
              <dt>Cc</dt>
              <dd>{courriel.copie.join(', ')}</dd>
            </>
          )}
          <dt>Pièces jointes</dt>
          <dd>
            {pieces.length === 0 ? (
              <span className="attenue">aucune</span>
            ) : (
              pieces.map((piece) => (
                <span key={piece} className="d-etiquette-fichier">
                  {piece}
                </span>
              ))
            )}
          </dd>
        </dl>

        <div className="pile d-courriel__action">
          <button type="button" className="bouton bouton--principal d-bouton-large" disabled={enCours} onClick={() => void preparer()}>
            <IconeCourriel />
            Préparer l'e-mail Outlook
          </button>
          {enCours && <Sablier libelle="Préparation du message…" />}
          <button type="button" className="d-lien" onClick={onParametrer}>
            Modifier destinataires, objet, corps et pièces jointes
          </button>
        </div>

        {erreur !== null && <Erreur erreur={erreur} />}
        {prepare && (
          <Note ton="information" titre={`« ${prepare} » a été téléchargé`}>
            Ouvrez ce fichier : Outlook crée un nouveau message, destinataires, objet, corps et
            pièces jointes déjà en place — il ne reste qu'à relire et envoyer. Avec le « nouvel
            Outlook » ou Outlook sur le web, le fichier s'ouvre en lecture seule : utilisez alors
            « Transférer ».
          </Note>
        )}
      </div>
    </section>
  )
}
