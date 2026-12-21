/**
 * Onglet « Paramétrage » : tout ce qui figure sur les documents sans venir du
 * transport — adresses, désignations, poids, codes douaniers, courriel.
 *
 * Le formulaire travaille sur un brouillon local ; rien n'est envoyé avant
 * « Enregistrer ». Le serveur valide l'ensemble et l'écrit d'un bloc : il n'y
 * a pas d'état intermédiaire où la moitié d'une adresse serait enregistrée.
 */

import { useEffect, useMemo, useState, type ReactNode } from 'react'
import { useMutation, useQueryClient, type UseQueryResult } from '@tanstack/react-query'

import { apiDouane } from './api'
import { Bloc, Case, Champ, Erreur, IconeCorbeille, Nombre, Note, Sablier, Texte } from './composants'
import { horodatage } from './format'
import type { ArticleDouane, Emballage, EtatParametres, ParametresDouane } from './types'

const SECTIONS = [
  ['emetteur', 'Émetteur'],
  ['client', 'Client'],
  ['expedition', 'Expédition'],
  ['articles', 'Articles'],
  ['emballages', 'Emballages'],
  ['mentions', 'Mentions'],
  ['courriel', 'E-mail'],
  ['controles', 'Contrôles'],
] as const

export function Parametrage({
  requete,
  onModifie,
}: {
  requete: UseQueryResult<EtatParametres>
  onModifie: (modifie: boolean) => void
}) {
  const client = useQueryClient()
  const serveur = requete.data
  const [brouillon, setBrouillon] = useState<ParametresDouane | null>(null)
  const [enregistre, setEnregistre] = useState(false)

  // Le brouillon part de ce que le serveur a rendu, une seule fois : un
  // rechargement de la requête en arrière-plan ne doit pas écraser une saisie.
  useEffect(() => {
    if (serveur && brouillon === null) setBrouillon(structuredClone(serveur.parametres))
  }, [serveur, brouillon])

  const modifie = useMemo(
    () =>
      serveur !== undefined &&
      brouillon !== null &&
      JSON.stringify(serveur.parametres) !== JSON.stringify(brouillon),
    [serveur, brouillon],
  )
  useEffect(() => onModifie(modifie), [modifie, onModifie])

  const enregistrement = useMutation({
    mutationFn: apiDouane.enregistrerParametres,
    onSuccess: (etat) => {
      client.setQueryData(['douane', 'parametres'], etat)
      setBrouillon(structuredClone(etat.parametres))
      setEnregistre(true)
    },
  })
  const defauts = useMutation({
    mutationFn: apiDouane.parametresDefauts,
    onSuccess: (parametres) => setBrouillon(parametres),
  })

  if (requete.isPending) return <Sablier libelle="Chargement du paramétrage…" />
  if (requete.isError) {
    return (
      <Erreur erreur={requete.error}>
        <button type="button" className="bouton" onClick={() => void requete.refetch()}>
          Réessayer
        </button>
      </Erreur>
    )
  }
  if (!serveur || !brouillon) return null

  /** Met à jour une rubrique du brouillon. */
  const maj = <C extends keyof ParametresDouane>(rubrique: C, valeurs: Partial<ParametresDouane[C]>) => {
    setEnregistre(false)
    setBrouillon((precedent) =>
      precedent
        ? { ...precedent, [rubrique]: { ...(precedent[rubrique] as object), ...valeurs } }
        : precedent,
    )
  }
  const majListe = <C extends 'articles' | 'emballages'>(rubrique: C, liste: ParametresDouane[C]) => {
    setEnregistre(false)
    setBrouillon((precedent) => (precedent ? { ...precedent, [rubrique]: liste } : precedent))
  }
  const { emetteur, client: destinataire, expedition, mentions, courriel, controles } = brouillon

  return (
    <div className="d-parametrage">
      <nav className="d-sommaire" aria-label="Rubriques du paramétrage">
        {SECTIONS.map(([ancre, libelle]) => (
          <a key={ancre} href={`#param-${ancre}`} className="d-sommaire__lien">
            {libelle}
          </a>
        ))}
      </nav>

      <div className="pile d-parametrage__corps">
        {serveur.message && (
          <Note ton="avertissement" titre="Paramétrage d'origine affiché">
            {serveur.message}
          </Note>
        )}

        <Rubrique ancre="emetteur" titre="Émetteur" aide="En-tête, cachet et pied de chaque page.">
          <Champ libelle="Raison sociale">
            <Texte valeur={emetteur.raison_sociale} onChangement={(v) => maj('emetteur', { raison_sociale: v })} />
          </Champ>
          <Champ libelle="E-mail de contact">
            <Texte valeur={emetteur.contact_courriel} onChangement={(v) => maj('emetteur', { contact_courriel: v })} />
          </Champ>
          <Champ libelle="Coordonnées (sous la raison sociale)" large>
            <Bloc lignes={5} valeur={emetteur.coordonnees} onChangement={(v) => maj('emetteur', { coordonnees: v })} />
          </Champ>
          <Champ libelle="Libellé du contact">
            <Texte valeur={emetteur.contact_libelle} onChangement={(v) => maj('emetteur', { contact_libelle: v })} />
          </Champ>
          <Champ libelle="Texte du cachet" aide="Sous le logo, dans le cadre de visa.">
            <Bloc lignes={6} valeur={emetteur.cachet} onChangement={(v) => maj('emetteur', { cachet: v })} />
          </Champ>
          <Champ libelle="Pied de page" large>
            <Bloc lignes={2} valeur={emetteur.pied_de_page} onChangement={(v) => maj('emetteur', { pied_de_page: v })} />
          </Champ>
        </Rubrique>

        <Rubrique ancre="client" titre="Client" aide="Les trois cadres d'adresses des documents.">
          <Champ libelle="Customer Code">
            <Texte valeur={destinataire.code_client} onChangement={(v) => maj('client', { code_client: v })} />
          </Champ>
          <Champ libelle="Customer's VAT Number">
            <Texte valeur={destinataire.numero_tva} onChangement={(v) => maj('client', { numero_tva: v })} />
          </Champ>
          <Champ libelle="Postal address" large>
            <Bloc valeur={destinataire.adresse_postale} onChangement={(v) => maj('client', { adresse_postale: v })} />
          </Champ>
          <Champ
            libelle="Shipping Address"
            aide={
              <button type="button" className="d-lien" onClick={() => maj('client', { adresse_livraison: destinataire.adresse_postale })}>
                Reprendre l'adresse postale
              </button>
            }
          >
            <Bloc valeur={destinataire.adresse_livraison} onChangement={(v) => maj('client', { adresse_livraison: v })} />
          </Champ>
          <Champ
            libelle="Invoicing Address"
            aide={
              <button type="button" className="d-lien" onClick={() => maj('client', { adresse_facturation: destinataire.adresse_postale })}>
                Reprendre l'adresse postale
              </button>
            }
          >
            <Bloc valeur={destinataire.adresse_facturation} onChangement={(v) => maj('client', { adresse_facturation: v })} />
          </Champ>
        </Rubrique>

        <Rubrique ancre="expedition" titre="Expédition" aide="Conditions communes à tous les transports.">
          <Champ libelle="Incoterm">
            <Texte valeur={expedition.incoterm} onChangement={(v) => maj('expedition', { incoterm: v })} />
          </Champ>
          <Champ libelle="Dimension d'une palette">
            <Texte valeur={expedition.dimension_palette} onChangement={(v) => maj('expedition', { dimension_palette: v })} />
          </Champ>
          <Champ libelle="HS code — marchandise">
            <Texte className="mono" valeur={expedition.hs_code_marchandise} onChangement={(v) => maj('expedition', { hs_code_marchandise: v })} />
          </Champ>
          <Champ libelle="HS code — emballages">
            <Texte className="mono" valeur={expedition.hs_code_emballage} onChangement={(v) => maj('expedition', { hs_code_emballage: v })} />
          </Champ>
          <Champ libelle="Unité de poids">
            <Texte valeur={expedition.unite_poids} onChangement={(v) => maj('expedition', { unite_poids: v })} />
          </Champ>
          <Champ libelle="Devise">
            <Texte valeur={expedition.devise} onChangement={(v) => maj('expedition', { devise: v })} />
          </Champ>
        </Rubrique>

        <Rubrique
          ancre="articles"
          titre="Articles"
          aide="Désignation et poids portés sur la Packing List, par référence client."
          pleine
        >
          <TableArticles articles={brouillon.articles} onChangement={(liste) => majListe('articles', liste)} />
        </Rubrique>

        <Rubrique
          ancre="emballages"
          titre="Emballages consignés"
          aide="Par type d'UC du bordereau : désignations, poids et valeur en douane."
          pleine
        >
          <TableEmballages
            emballages={brouillon.emballages}
            devise={expedition.devise}
            onChangement={(liste) => majListe('emballages', liste)}
          />
        </Rubrique>

        <Rubrique ancre="mentions" titre="Mentions" aide="Textes fixes des pages d'emballages.">
          <Champ libelle="Commande (pages emballages)">
            <Texte valeur={mentions.commande_emballage} onChangement={(v) => maj('mentions', { commande_emballage: v })} />
          </Champ>
          <Champ libelle="Exportation temporaire">
            <Texte valeur={mentions.exportation_temporaire} onChangement={(v) => maj('mentions', { exportation_temporaire: v })} />
          </Champ>
          <Champ libelle="Sans valeur commerciale">
            <Texte valeur={mentions.sans_valeur_commerciale} onChangement={(v) => maj('mentions', { sans_valeur_commerciale: v })} />
          </Champ>
          <Champ libelle="Valeur en douane">
            <Texte valeur={mentions.valeur_douane} onChangement={(v) => maj('mentions', { valeur_douane: v })} />
          </Champ>
          <div className="d-champ--large">
            <Case coche={mentions.numeroter_lignes} onChangement={(v) => maj('mentions', { numeroter_lignes: v })}>
              Numéroter les lignes dans la colonne « Number of item » (laissée vide dans le modèle d'origine)
            </Case>
          </div>
        </Rubrique>

        <Rubrique ancre="courriel" titre="E-mail" aide="Message préparé à la fin d'un transport.">
          <Champ libelle="Destinataires" aide="Une adresse par ligne.">
            <Lignes valeurs={courriel.destinataires} onChangement={(v) => maj('courriel', { destinataires: v })} />
          </Champ>
          <Champ libelle="Copie" aide="Une adresse par ligne.">
            <Lignes valeurs={courriel.copie} onChangement={(v) => maj('courriel', { copie: v })} />
          </Champ>
          <Champ libelle="Objet" large>
            <Texte valeur={courriel.objet} onChangement={(v) => maj('courriel', { objet: v })} />
          </Champ>
          <Champ
            libelle="Corps du message"
            large
            aide={
              <span className="d-variables">
                Variables :{' '}
                {Object.entries(serveur.variables_courriel).map(([nom, sens]) => (
                  <code key={nom} title={sens}>{`{${nom}}`}</code>
                ))}
              </span>
            }
          >
            <Bloc lignes={10} valeur={courriel.corps} onChangement={(v) => maj('courriel', { corps: v })} />
          </Champ>
          <fieldset className="d-champ--large d-cases">
            <legend className="etiquette">Pièces jointes</legend>
            {(
              [
                ['bordereau', 'Bordereau de livraison'],
                ['factures', 'Factures'],
                ['packing_list', 'Packing List'],
                ['proforma', 'Proforma Invoice'],
              ] as const
            ).map(([cle, libelle]) => (
              <Case
                key={cle}
                coche={courriel.pieces_jointes[cle]}
                onChangement={(v) => maj('courriel', { pieces_jointes: { ...courriel.pieces_jointes, [cle]: v } })}
              >
                {libelle}
              </Case>
            ))}
          </fieldset>
        </Rubrique>

        <Rubrique ancre="controles" titre="Contrôles" aide="Seuils des contrôles de cohérence.">
          <div className="d-grille-champs d-grille-champs--etroite">
            <Champ
              libelle="Tolérance sur les poids"
              aide="Écart admis entre le poids calculé et celui du bordereau avant avertissement."
            >
              <Nombre valeur={controles.tolerance_poids_pct} suffixe="%" onChangement={(v) => maj('controles', { tolerance_poids_pct: v })} />
            </Champ>
          </div>
        </Rubrique>

        <div className="d-barre">
          <div className="d-barre__etat">
            {enregistrement.isPending ? (
              <Sablier libelle="Enregistrement…" />
            ) : modifie ? (
              <span className="d-pastille d-pastille--avertissement">Modifications non enregistrées</span>
            ) : enregistre ? (
              <span className="d-pastille d-pastille--succes">Enregistré</span>
            ) : serveur.source === 'base' ? (
              <span className="attenue">
                Dernière modification{serveur.modifie_par ? ` par ${serveur.modifie_par}` : ''}
                {serveur.modifie_le ? ` le ${horodatage(serveur.modifie_le)}` : ''}
              </span>
            ) : (
              <span className="attenue">Valeurs d'origine — jamais modifiées</span>
            )}
          </div>
          <button
            type="button"
            className="bouton bouton--discret"
            disabled={defauts.isPending || enregistrement.isPending}
            onClick={() => {
              if (window.confirm("Remplacer le formulaire par les valeurs d'origine ? Rien n'est enregistré tant que vous ne cliquez pas sur Enregistrer.")) {
                setEnregistre(false)
                defauts.mutate()
              }
            }}
          >
            Valeurs d'origine
          </button>
          <button
            type="button"
            className="bouton"
            disabled={!modifie || enregistrement.isPending}
            onClick={() => {
              enregistrement.reset()
              setBrouillon(structuredClone(serveur.parametres))
            }}
          >
            Annuler
          </button>
          <button
            type="button"
            className="bouton bouton--principal d-bouton-large"
            disabled={!modifie || enregistrement.isPending || !serveur.persistance}
            title={serveur.persistance ? undefined : 'Lakebase est indisponible : enregistrement impossible.'}
            onClick={() => enregistrement.mutate(brouillon)}
          >
            Enregistrer
          </button>
        </div>
        {enregistrement.isError && <Erreur erreur={enregistrement.error} />}
        {defauts.isError && <Erreur erreur={defauts.error} />}
      </div>
    </div>
  )
}

function Rubrique({
  ancre,
  titre,
  aide,
  pleine = false,
  children,
}: {
  ancre: string
  titre: string
  aide: string
  /** Vrai pour une rubrique qui porte un tableau plutôt qu'une grille de champs. */
  pleine?: boolean
  children: ReactNode
}) {
  return (
    <section className="carte d-rubrique" id={`param-${ancre}`}>
      <header className="carte__entete">
        <h2 className="carte__titre">{titre}</h2>
        <span className="carte__message">{aide}</span>
      </header>
      {pleine ? children : <div className="carte__corps d-grille-champs">{children}</div>}
    </section>
  )
}

/** Liste saisie à raison d'un élément par ligne. */
function Lignes({ valeurs, onChangement }: { valeurs: string[]; onChangement: (v: string[]) => void }) {
  const [texte, setTexte] = useState(valeurs.join('\n'))
  const [enSaisie, setEnSaisie] = useState(false)
  useEffect(() => {
    if (!enSaisie) setTexte(valeurs.join('\n'))
  }, [valeurs, enSaisie])
  return (
    <textarea
      className="champ d-bloc"
      rows={3}
      value={texte}
      onFocus={() => setEnSaisie(true)}
      onBlur={() => setEnSaisie(false)}
      onChange={(evenement) => {
        setTexte(evenement.target.value)
        onChangement(
          evenement.target.value
            .split(/[\n,;]/)
            .map((element) => element.trim())
            .filter(Boolean),
        )
      }}
    />
  )
}

function remplacer<T>(liste: T[], index: number, maj: Partial<T>): T[] {
  return liste.map((element, rang) => (rang === index ? { ...element, ...maj } : element))
}

function TableArticles({
  articles,
  onChangement,
}: {
  articles: ArticleDouane[]
  onChangement: (articles: ArticleDouane[]) => void
}) {
  return (
    <div className="d-defilement">
      <table className="d-table d-table--saisie">
        <thead>
          <tr>
            <th style={{ width: '22%' }}>Référence client (Part Number)</th>
            <th>Désignation</th>
            <th className="d-num" style={{ width: '18%' }}>Poids brut unitaire</th>
            <th style={{ width: 40 }} />
          </tr>
        </thead>
        <tbody>
          {articles.length === 0 && (
            <tr>
              <td colSpan={4} className="attenue">
                Aucun article : désignation et poids seront à saisir à chaque transport.
              </td>
            </tr>
          )}
          {articles.map((article, index) => (
            <tr key={index}>
              <td>
                <Texte
                  aria-label={`Référence client, ligne ${index + 1}`}
                  className="mono"
                  valeur={article.reference_client}
                  invalide={!article.reference_client.trim()}
                  onChangement={(v) => onChangement(remplacer(articles, index, { reference_client: v }))}
                />
              </td>
              <td>
                <Texte
                  aria-label={`Désignation, ligne ${index + 1}`}
                  valeur={article.designation}
                  onChangement={(v) => onChangement(remplacer(articles, index, { designation: v }))}
                />
              </td>
              <td>
                <Nombre
                  aria-label={`Poids brut unitaire, ligne ${index + 1}`}
                  valeur={article.poids_brut_unitaire_kg}
                  invalide={!(article.poids_brut_unitaire_kg > 0)}
                  suffixe="kg"
                  onChangement={(v) => onChangement(remplacer(articles, index, { poids_brut_unitaire_kg: v }))}
                />
              </td>
              <td>
                <button
                  type="button"
                  className="bouton bouton--icone bouton--discret"
                  title="Supprimer l'article"
                  aria-label={`Supprimer l'article ${index + 1}`}
                  onClick={() => onChangement(articles.filter((_, rang) => rang !== index))}
                >
                  <IconeCorbeille />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={4}>
              <button
                type="button"
                className="bouton"
                onClick={() => onChangement([...articles, { reference_client: '', designation: '', poids_brut_unitaire_kg: 0 }])}
              >
                + Ajouter un article
              </button>
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}

function TableEmballages({
  emballages,
  devise,
  onChangement,
}: {
  emballages: Emballage[]
  devise: string
  onChangement: (emballages: Emballage[]) => void
}) {
  return (
    <div className="d-defilement">
      <table className="d-table d-table--saisie">
        <thead>
          <tr>
            <th style={{ width: '12%' }}>Type d'UC</th>
            <th>Désignation — Packing List</th>
            <th>Désignation — Proforma</th>
            <th className="d-num" style={{ width: '14%' }}>Poids unitaire</th>
            <th className="d-num" style={{ width: '14%' }}>Valeur unitaire</th>
            <th style={{ width: 40 }} />
          </tr>
        </thead>
        <tbody>
          {emballages.length === 0 && (
            <tr>
              <td colSpan={6} className="attenue">
                Aucun emballage paramétré.
              </td>
            </tr>
          )}
          {emballages.map((emballage, index) => (
            <tr key={index}>
              <td>
                <Texte
                  aria-label={`Type d'UC, ligne ${index + 1}`}
                  className="mono"
                  valeur={emballage.type_uc}
                  invalide={!emballage.type_uc.trim()}
                  onChangement={(v) => onChangement(remplacer(emballages, index, { type_uc: v }))}
                />
              </td>
              <td>
                <Texte
                  aria-label={`Désignation Packing List, ligne ${index + 1}`}
                  valeur={emballage.designation_packing}
                  onChangement={(v) => onChangement(remplacer(emballages, index, { designation_packing: v }))}
                />
              </td>
              <td>
                <Texte
                  aria-label={`Désignation Proforma, ligne ${index + 1}`}
                  valeur={emballage.designation_proforma}
                  onChangement={(v) => onChangement(remplacer(emballages, index, { designation_proforma: v }))}
                />
              </td>
              <td>
                <Nombre
                  aria-label={`Poids unitaire, ligne ${index + 1}`}
                  valeur={emballage.poids_unitaire_kg}
                  suffixe="kg"
                  onChangement={(v) => onChangement(remplacer(emballages, index, { poids_unitaire_kg: v }))}
                />
              </td>
              <td>
                <Nombre
                  aria-label={`Valeur unitaire, ligne ${index + 1}`}
                  valeur={emballage.prix_unitaire}
                  suffixe={devise}
                  onChangement={(v) => onChangement(remplacer(emballages, index, { prix_unitaire: v }))}
                />
              </td>
              <td>
                <button
                  type="button"
                  className="bouton bouton--icone bouton--discret"
                  title="Supprimer l'emballage"
                  aria-label={`Supprimer l'emballage ${index + 1}`}
                  onClick={() => onChangement(emballages.filter((_, rang) => rang !== index))}
                >
                  <IconeCorbeille />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
        <tfoot>
          <tr>
            <td colSpan={6}>
              <button
                type="button"
                className="bouton"
                onClick={() =>
                  onChangement([
                    ...emballages,
                    { type_uc: '', designation_packing: '', designation_proforma: '', poids_unitaire_kg: 0, prix_unitaire: 0 },
                  ])
                }
              >
                + Ajouter un emballage
              </button>
            </td>
          </tr>
        </tfoot>
      </table>
    </div>
  )
}
