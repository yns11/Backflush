/**
 * Étape 2 — relire ce que l'analyse propose, corriger, confirmer.
 *
 * Trois blocs, dans l'ordre où on les lit : ce qui cloche (les contrôles), ce
 * qui a été lu (le rapprochement par article), et ce qui partira sur les
 * documents (le formulaire). Tout champ du formulaire est modifiable : c'est
 * l'utilisateur, pas l'analyse, qui signe le document.
 */

import { useEffect, useMemo, useState } from 'react'

import { Case, Champ, Erreur, IconeCorbeille, Nombre, Note, Sablier, Texte } from './composants'
import { dateFr, entier, lireListe, montant, nombre } from './format'
import type {
  Controle,
  EmballageTransport,
  EtatDouane,
  LigneTransport,
  Niveau,
  ParametresDouane,
  Rapprochement,
  Transport,
} from './types'
import type { ActionsTransport } from './useTransport'

const LIBELLES: Record<Niveau, { un: string; plusieurs: string }> = {
  anomalie: { un: 'anomalie', plusieurs: 'anomalies' },
  avertissement: { un: 'avertissement', plusieurs: 'avertissements' },
  information: { un: 'information', plusieurs: 'informations' },
}

/** Ce qui empêche d'éditer les documents — les mêmes règles que le serveur. */
export function erreursTransport(transport: Transport): string[] {
  const erreurs: string[] = []
  if (!transport.numero_bl.trim()) erreurs.push('Le numéro de BL est requis.')
  if (transport.lignes.length === 0) erreurs.push('Il faut au moins une ligne de marchandise.')
  transport.lignes.forEach((ligne, index) => {
    if (!ligne.reference_client.trim()) erreurs.push(`Marchandise, ligne ${index + 1} : référence manquante.`)
    if (!(ligne.quantite > 0)) erreurs.push(`Marchandise, ligne ${index + 1} : la quantité doit être positive.`)
  })
  transport.emballages.forEach((emballage, index) => {
    if (!emballage.type_uc.trim()) erreurs.push(`Emballages, ligne ${index + 1} : type manquant.`)
    if (!(emballage.quantite > 0) || !Number.isInteger(emballage.quantite)) {
      erreurs.push(`Emballages, ligne ${index + 1} : la quantité doit être un entier positif.`)
    }
  })
  return erreurs
}

export function EtapeVerification({
  actions,
  etatDouane,
  parametres,
  versionParametres,
}: {
  actions: ActionsTransport
  etatDouane: EtatDouane | undefined
  parametres: ParametresDouane | undefined
  versionParametres: string | null
}) {
  const { etat } = actions
  const { rapprochement, editionEnCours } = etat
  const transport = etat.transport
  const [anomaliesVues, setAnomaliesVues] = useState(false)

  const anomalies = rapprochement?.controles.filter((c) => c.niveau === 'anomalie').length ?? 0
  // Une nouvelle analyse remet l'accusé de lecture à zéro : il portait sur l'ancienne.
  useEffect(() => setAnomaliesVues(false), [rapprochement])

  const erreurs = useMemo(() => (transport ? erreursTransport(transport) : []), [transport])
  const modifie = useMemo(
    () =>
      rapprochement !== null &&
      JSON.stringify(rapprochement.proposition) !== JSON.stringify(transport),
    [rapprochement, transport],
  )

  if (!transport) return null
  const parametrageChange = rapprochement !== null && etat.versionParametres !== versionParametres
  const unite = parametres?.expedition.unite_poids ?? 'KGS'
  const devise = parametres?.expedition.devise ?? '€'

  return (
    <div className="pile d-etape">
      {etat.saisieManuelle ? (
        <Note titre="Saisie manuelle">
          Aucun document n'a été analysé : les contrôles de cohérence ne s'appliquent pas. Les
          désignations, poids et valeurs sont à saisir tels qu'ils doivent figurer sur les documents.
        </Note>
      ) : (
        rapprochement && <Controles rapprochement={rapprochement} />
      )}

      {parametrageChange && (
        <Note ton="avertissement" titre="Le paramétrage a changé depuis l'analyse">
          La proposition ci-dessous utilise l'ancien paramétrage.{' '}
          <button
            type="button"
            className="d-lien"
            disabled={etat.analyseEnCours}
            onClick={() => void actions.rapprocher(versionParametres)}
          >
            Recalculer la proposition
          </button>{' '}
          — vos corrections manuelles seront remplacées.
        </Note>
      )}
      {etat.erreurRapprochement && <Erreur erreur={etat.erreurRapprochement} />}

      {rapprochement && !etat.saisieManuelle && <LuDansLesDocuments rapprochement={rapprochement} />}

      <section className="carte">
        <header className="carte__entete">
          <h2 className="carte__titre">Transport</h2>
          <span className="carte__message">
            {etat.saisieManuelle
              ? 'à renseigner'
              : modifie
                ? 'proposition modifiée par vos soins'
                : 'proposé par l’analyse — tout est modifiable'}
          </span>
        </header>
        <div className="carte__corps d-grille-champs">
          <Champ libelle="Numéro de BL" aide="Sert aussi de numéro de Proforma Invoice.">
            <Texte
              valeur={transport.numero_bl}
              invalide={!transport.numero_bl.trim()}
              onChangement={(numero_bl) => actions.modifierTransport({ ...transport, numero_bl })}
            />
          </Champ>
          <Champ libelle="Factures" aide="Séparées par une virgule.">
            <Liste
              valeurs={transport.factures}
              onChangement={(factures) => actions.modifierTransport({ ...transport, factures })}
            />
          </Champ>
          <Champ libelle="Commandes client" aide="Séparées par une virgule.">
            <Liste
              valeurs={transport.commandes}
              onChangement={(commandes) => actions.modifierTransport({ ...transport, commandes })}
            />
          </Champ>
          <Champ libelle="Date des documents" aide="Toujours la date du jour.">
            <input className="champ" value={dateFr(etatDouane?.date_du_jour)} readOnly disabled />
          </Champ>
        </div>
      </section>

      <TableMarchandise transport={transport} unite={unite} onChangement={actions.modifierTransport} />
      <TableEmballages
        transport={transport}
        unite={unite}
        devise={devise}
        onChangement={actions.modifierTransport}
      />

      {erreurs.length > 0 && (
        <Note ton="anomalie" titre="À compléter avant de créer les documents">
          {erreurs.slice(0, 6).map((erreur) => (
            <div key={erreur}>{erreur}</div>
          ))}
          {erreurs.length > 6 && <div>… et {erreurs.length - 6} autres.</div>}
        </Note>
      )}
      {etat.erreurEdition && <Erreur erreur={etat.erreurEdition} />}

      <div className="d-actions">
        <button type="button" className="bouton" disabled={editionEnCours} onClick={() => actions.allerEtape('documents')}>
          ← Documents
        </button>
        {modifie && (
          <button type="button" className="bouton bouton--discret" disabled={editionEnCours} onClick={actions.retablirProposition}>
            Rétablir la proposition
          </button>
        )}
        <div className="d-actions__aide">
          {editionEnCours ? (
            <Sablier libelle="Création des documents…" />
          ) : (
            anomalies > 0 && (
              <Case coche={anomaliesVues} onChangement={setAnomaliesVues}>
                J'ai vérifié {anomalies > 1 ? `les ${anomalies} anomalies signalées` : 'l’anomalie signalée'}
              </Case>
            )
          )}
        </div>
        <button
          type="button"
          className="bouton bouton--principal d-bouton-large"
          disabled={erreurs.length > 0 || editionEnCours || (anomalies > 0 && !anomaliesVues)}
          onClick={() => void actions.valider(transport)}
        >
          Valider et créer les documents
        </button>
      </div>
    </div>
  )
}

// -- Contrôles ----------------------------------------------------------------
function Controles({ rapprochement }: { rapprochement: Rapprochement }) {
  const { controles } = rapprochement
  const compte = (niveau: Niveau) => controles.filter((c) => c.niveau === niveau).length
  const resume = (['anomalie', 'avertissement', 'information'] as Niveau[])
    .map((niveau) => ({ niveau, n: compte(niveau) }))
    .filter(({ n }) => n > 0)
  const sansEcart = compte('anomalie') === 0 && compte('avertissement') === 0

  return (
    <section className="carte">
      <header className="carte__entete">
        <h2 className="carte__titre">Contrôles de cohérence</h2>
        <span className="d-resume-controles">
          {resume.length === 0
            ? 'aucun constat'
            : resume.map(({ niveau, n }) => (
                <span key={niveau} className={`d-pastille d-pastille--${niveau}`}>
                  {n} {n > 1 ? LIBELLES[niveau].plusieurs : LIBELLES[niveau].un}
                </span>
              ))}
        </span>
      </header>
      <div className="carte__corps pile">
        {sansEcart && (
          <Note ton="succes" titre="Les documents concordent">
            Numéro de BL, quantités par article et totaux du bordereau se recoupent entre le BL et
            les factures.
          </Note>
        )}
        {controles.map((controle, index) => (
          <LigneControle key={`${controle.code}-${index}`} controle={controle} />
        ))}
      </div>
    </section>
  )
}

function LigneControle({ controle }: { controle: Controle }) {
  return (
    <div className={`d-alerte d-alerte--${controle.niveau}`}>
      <div className="d-alerte__titre">
        <span className="d-alerte__niveau">{LIBELLES[controle.niveau].un}</span>
        {controle.titre}
      </div>
      <div className="d-alerte__detail">{controle.detail}</div>
      {controle.documents.length > 0 && (
        <div className="d-alerte__documents">
          {controle.documents.map((document) => (
            <span key={document} className="d-etiquette-fichier">
              {document}
            </span>
          ))}
        </div>
      )}
    </div>
  )
}

// -- Ce qui a été lu ------------------------------------------------------------
const cle = (valeur: string | null | undefined) => (valeur ?? '').toUpperCase().replace(/[^A-Z0-9]/g, '')

function LuDansLesDocuments({ rapprochement }: { rapprochement: Rapprochement }) {
  const { articles_bl: articlesBl, articles_factures: articlesFactures } = rapprochement
  if (articlesBl.length === 0 && articlesFactures.length === 0) return null

  const factureDe = (numero: string | null, reference: string | null) =>
    articlesFactures.find((a) => cle(numero) !== '' && cle(a.numero_article) === cle(numero)) ??
    articlesFactures.find((a) => cle(reference) !== '' && cle(a.reference_client) === cle(reference))
  const rapproches = new Set(articlesBl.map((a) => factureDe(a.numero_article, a.reference_client)))
  const orphelins = articlesFactures.filter((article) => !rapproches.has(article))

  return (
    <section className="carte">
      <header className="carte__entete">
        <h2 className="carte__titre">Lu dans les documents</h2>
        <span className="carte__message">
          quantité du BL = somme de la colonne « Quantité/UC », jamais de la colonne « Expédié »
        </span>
      </header>
      <div className="d-defilement">
        <table className="d-table">
          <thead>
            <tr>
              <th>Référence client</th>
              <th>Article ERP</th>
              <th className="d-num">BL — quantité</th>
              <th className="d-num">BL — « Expédié »</th>
              <th className="d-num">UC</th>
              <th>Pages du BL</th>
              <th className="d-num">Factures — quantité</th>
              <th>Factures</th>
            </tr>
          </thead>
          <tbody>
            {articlesBl.map((article, index) => {
              const facture = factureDe(article.numero_article, article.reference_client)
              const ecart = facture !== undefined && Math.abs(facture.quantite - article.quantite) > 1e-6
              return (
                <tr key={`bl-${index}`}>
                  <td className="mono">{article.reference_client ?? '—'}</td>
                  <td className="mono">{article.numero_article ?? '—'}</td>
                  <td className="d-num d-fort">{nombre(article.quantite)}</td>
                  <td className="d-num">{article.expedie_annonce.map(nombre).join(' / ') || '—'}</td>
                  <td className="d-num">{entier(article.nombre_uc)}</td>
                  <td>{article.pages.join(', ') || '—'}</td>
                  <td className={`d-num d-fort${ecart || !facture ? ' d-ecart' : ''}`}>
                    {facture ? nombre(facture.quantite) : 'absent'}
                  </td>
                  <td>{facture?.factures.join(', ') || '—'}</td>
                </tr>
              )
            })}
            {orphelins.map((article, index) => (
              <tr key={`facture-${index}`}>
                <td className="mono">{article.reference_client ?? '—'}</td>
                <td className="mono">{article.numero_article ?? '—'}</td>
                <td className="d-num d-fort d-ecart">absent</td>
                <td className="d-num">—</td>
                <td className="d-num">—</td>
                <td>—</td>
                <td className="d-num d-fort">{nombre(article.quantite)}</td>
                <td>{article.factures.join(', ') || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}

// -- Formulaire -----------------------------------------------------------------
/** Liste saisie en texte libre ; le texte se réaligne sur la liste à la sortie du champ. */
function Liste({ valeurs, onChangement }: { valeurs: string[]; onChangement: (v: string[]) => void }) {
  const [texte, setTexte] = useState(valeurs.join(', '))
  const [enSaisie, setEnSaisie] = useState(false)
  useEffect(() => {
    if (!enSaisie) setTexte(valeurs.join(', '))
  }, [valeurs, enSaisie])
  return (
    <input
      type="text"
      className="champ"
      value={texte}
      onFocus={() => setEnSaisie(true)}
      onBlur={() => setEnSaisie(false)}
      onChange={(evenement) => {
        setTexte(evenement.target.value)
        onChangement(lireListe(evenement.target.value))
      }}
    />
  )
}

function remplacer<T>(liste: T[], index: number, maj: Partial<T>): T[] {
  return liste.map((element, rang) => (rang === index ? { ...element, ...maj } : element))
}

function TableMarchandise({
  transport,
  unite,
  onChangement,
}: {
  transport: Transport
  unite: string
  onChangement: (transport: Transport) => void
}) {
  const { lignes } = transport
  const maj = (index: number, valeurs: Partial<LigneTransport>) =>
    onChangement({ ...transport, lignes: remplacer(lignes, index, valeurs) })
  const quantite = lignes.reduce((somme, ligne) => somme + ligne.quantite, 0)
  const poids = lignes.reduce((somme, l) => somme + l.quantite * l.poids_brut_unitaire_kg, 0)

  return (
    <section className="carte">
      <header className="carte__entete">
        <h2 className="carte__titre">Marchandise</h2>
        <span className="carte__message">Packing List, page 1</span>
      </header>
      <div className="d-defilement">
        <table className="d-table d-table--saisie">
          <thead>
            <tr>
              <th style={{ width: '17%' }}>Part Number</th>
              <th>Désignation</th>
              <th className="d-num" style={{ width: '12%' }}>Quantité</th>
              <th className="d-num" style={{ width: '15%' }}>Poids brut unitaire</th>
              <th className="d-num" style={{ width: '13%' }}>Poids brut</th>
              <th style={{ width: 40 }} />
            </tr>
          </thead>
          <tbody>
            {lignes.map((ligne, index) => (
              <tr key={index}>
                <td>
                  <Texte
                    aria-label={`Part Number, ligne ${index + 1}`}
                    className="mono"
                    valeur={ligne.reference_client}
                    invalide={!ligne.reference_client.trim()}
                    onChangement={(reference_client) => maj(index, { reference_client })}
                  />
                  {ligne.numero_article && <div className="d-sous-cellule mono">{ligne.numero_article}</div>}
                </td>
                <td>
                  <Texte
                    aria-label={`Désignation, ligne ${index + 1}`}
                    valeur={ligne.designation}
                    onChangement={(designation) => maj(index, { designation })}
                  />
                </td>
                <td>
                  <Nombre
                    aria-label={`Quantité, ligne ${index + 1}`}
                    valeur={ligne.quantite}
                    invalide={!(ligne.quantite > 0)}
                    onChangement={(valeur) => maj(index, { quantite: valeur })}
                  />
                </td>
                <td>
                  <Nombre
                    aria-label={`Poids brut unitaire, ligne ${index + 1}`}
                    valeur={ligne.poids_brut_unitaire_kg}
                    suffixe="kg"
                    onChangement={(valeur) => maj(index, { poids_brut_unitaire_kg: valeur })}
                  />
                </td>
                <td className="d-num">{nombre(ligne.quantite * ligne.poids_brut_unitaire_kg)} kg</td>
                <td>
                  <button
                    type="button"
                    className="bouton bouton--icone bouton--discret"
                    title="Supprimer la ligne"
                    aria-label={`Supprimer la ligne ${index + 1}`}
                    onClick={() => onChangement({ ...transport, lignes: lignes.filter((_, rang) => rang !== index) })}
                  >
                    <IconeCorbeille />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={2}>
                <button
                  type="button"
                  className="bouton"
                  onClick={() =>
                    onChangement({
                      ...transport,
                      lignes: [...lignes, { reference_client: '', designation: '', quantite: 0, poids_brut_unitaire_kg: 0 }],
                    })
                  }
                >
                  + Ajouter une ligne
                </button>
              </td>
              <td className="d-num d-fort">{nombre(quantite)}</td>
              <td className="d-num attenue">Total gross weight</td>
              <td className="d-num d-fort" title={`${nombre(poids)} kg avant arrondi`}>
                {entier(poids)} {unite}
              </td>
              <td />
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  )
}

function TableEmballages({
  transport,
  unite,
  devise,
  onChangement,
}: {
  transport: Transport
  unite: string
  devise: string
  onChangement: (transport: Transport) => void
}) {
  const { emballages } = transport
  const maj = (index: number, valeurs: Partial<EmballageTransport>) =>
    onChangement({ ...transport, emballages: remplacer(emballages, index, valeurs) })
  const quantite = emballages.reduce((somme, e) => somme + e.quantite, 0)
  const poids = emballages.reduce((somme, e) => somme + e.quantite * e.poids_unitaire_kg, 0)
  const valeur = emballages.reduce((somme, e) => somme + e.quantite * e.prix_unitaire, 0)

  return (
    <section className="carte">
      <header className="carte__entete">
        <h2 className="carte__titre">Emballages consignés</h2>
        <span className="carte__message">Packing List, page 2 — et Proforma Invoice</span>
      </header>
      <div className="d-defilement">
        <table className="d-table d-table--saisie">
          <thead>
            <tr>
              <th style={{ width: '11%' }}>Type</th>
              <th>Désignation — Packing List</th>
              <th>Désignation — Proforma</th>
              <th className="d-num" style={{ width: '9%' }}>Quantité</th>
              <th className="d-num" style={{ width: '12%' }}>Poids unitaire</th>
              <th className="d-num" style={{ width: '12%' }}>Valeur unitaire</th>
              <th style={{ width: 40 }} />
            </tr>
          </thead>
          <tbody>
            {emballages.length === 0 && (
              <tr>
                <td colSpan={7} className="attenue">
                  Aucun emballage : la Packing List tiendra en une page et aucune Proforma Invoice
                  ne sera créée.
                </td>
              </tr>
            )}
            {emballages.map((emballage, index) => (
              <tr key={index}>
                <td>
                  <Texte
                    aria-label={`Type d'emballage, ligne ${index + 1}`}
                    className="mono"
                    valeur={emballage.type_uc}
                    invalide={!emballage.type_uc.trim()}
                    onChangement={(type_uc) => maj(index, { type_uc })}
                  />
                </td>
                <td>
                  <Texte
                    aria-label={`Désignation Packing List, ligne ${index + 1}`}
                    valeur={emballage.designation_packing}
                    onChangement={(designation_packing) => maj(index, { designation_packing })}
                  />
                </td>
                <td>
                  <Texte
                    aria-label={`Désignation Proforma, ligne ${index + 1}`}
                    valeur={emballage.designation_proforma}
                    onChangement={(designation_proforma) => maj(index, { designation_proforma })}
                  />
                </td>
                <td>
                  <Nombre
                    aria-label={`Quantité d'emballages, ligne ${index + 1}`}
                    valeur={emballage.quantite}
                    invalide={!(emballage.quantite > 0) || !Number.isInteger(emballage.quantite)}
                    onChangement={(v) => maj(index, { quantite: v })}
                  />
                </td>
                <td>
                  <Nombre
                    aria-label={`Poids unitaire, ligne ${index + 1}`}
                    valeur={emballage.poids_unitaire_kg}
                    suffixe="kg"
                    onChangement={(v) => maj(index, { poids_unitaire_kg: v })}
                  />
                </td>
                <td>
                  <Nombre
                    aria-label={`Valeur unitaire, ligne ${index + 1}`}
                    valeur={emballage.prix_unitaire}
                    suffixe={devise}
                    onChangement={(v) => maj(index, { prix_unitaire: v })}
                  />
                </td>
                <td>
                  <button
                    type="button"
                    className="bouton bouton--icone bouton--discret"
                    title="Supprimer la ligne"
                    aria-label={`Supprimer l'emballage ${index + 1}`}
                    onClick={() => onChangement({ ...transport, emballages: emballages.filter((_, rang) => rang !== index) })}
                  >
                    <IconeCorbeille />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
          <tfoot>
            <tr>
              <td colSpan={3}>
                <button
                  type="button"
                  className="bouton"
                  onClick={() =>
                    onChangement({
                      ...transport,
                      emballages: [
                        ...emballages,
                        { type_uc: '', designation_packing: '', designation_proforma: '', quantite: 0, poids_unitaire_kg: 0, prix_unitaire: 0 },
                      ],
                    })
                  }
                >
                  + Ajouter un emballage
                </button>
              </td>
              <td className="d-num d-fort">{entier(quantite)}</td>
              <td className="d-num d-fort">
                {entier(poids)} {unite}
              </td>
              <td className="d-num d-fort" title="Value for customs only">
                {montant(valeur)} {devise}
              </td>
              <td />
            </tr>
          </tfoot>
        </table>
      </div>
    </section>
  )
}
