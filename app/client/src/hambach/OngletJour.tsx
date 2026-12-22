/**
 * Onglet « Par jour » : la situation d'un jour de stock, et son évolution.
 *
 * De haut en bas, du résumé au détail : le jour consulté et ses indicateurs,
 * les deux courbes qui le replacent dans la période, les articles du jour,
 * puis l'historique chiffré — qui est aussi la vue tabulaire des courbes.
 */

import { useCallback, useEffect, useMemo, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'

import { Carte, Legende } from '@/components/Carte'
import { EtatVide, Squelette, SqueletteLignes, VueDonnees } from '@/components/Etats'
import { euro, nombre, pourcent } from '@/lib/format'

import { apiHambach, exportsHambach } from './api'
import {
  BoutonsExport,
  ChampRecherche,
  EnteteTri,
  Pagination,
  PastilleStatut,
  Tuile,
  type Tendance,
  type Tri,
} from './composants'
import { deltaNombre, deltaPoints, ecartSigne, jourLong, quantite } from './format'
import { GraphiqueLignes } from './GraphiqueLignes'
import type { JourStock, Magasin, Selection, VueLignes } from './types'

const TAILLE_PAGE = 50
const TRI_DEFAUT: Tri = { cle: 'ecart_abs', sens: 'desc' }

/** Sens d'une variation : `sensFavorable` vaut +1 si « plus » est une bonne nouvelle. */
function tendance(delta: number | null, sensFavorable: 1 | -1): Tendance {
  if (delta === null || delta === 0) return 'neutre'
  return Math.sign(delta) === sensFavorable ? 'favorable' : 'defavorable'
}

const difference = (a: number | null | undefined, b: number | null | undefined): number | null =>
  a === null || a === undefined || b === null || b === undefined ? null : a - b

/** Écart de taux arrondi au dixième de point : en dessous, c'est une égalité. */
const differencePoints = (a: number | null | undefined, b: number | null | undefined): number | null => {
  const ecart = difference(a, b)
  return ecart === null ? null : Math.round(ecart * 10) / 10
}

export function OngletJour({
  selection,
  magasin,
  jour,
  onJour,
  onArticle,
}: {
  selection: Selection
  magasin: Magasin
  /** Jour demandé par l'adresse ; `null` = le dernier disponible. */
  jour: string | null
  onJour: (jour: string | null) => void
  onArticle: (itemId: string) => void
}) {
  const serie = useQuery({
    queryKey: ['hambach', 'jours', selection],
    queryFn: () => apiHambach.jours(selection),
    placeholderData: keepPreviousData,
  })

  return (
    <VueDonnees
      chargement={serie.isLoading}
      erreur={serie.error}
      donnees={serie.data}
      estVide={(jours) => jours.length === 0}
      onReessayer={() => serie.refetch()}
      squelette={
        <div className="pile">
          <Squelette hauteur={84} />
          <Squelette hauteur={260} />
          <Squelette hauteur={320} />
        </div>
      }
      vide={
        <EtatVide
          titre="Aucun jour de stock sur cette sélection"
          message="Élargissez la période ou retirez un filtre de catégorie ou de programme."
        />
      }
    >
      {(jours) => (
        <Contenu
          jours={jours}
          selection={selection}
          magasin={magasin}
          jourDemande={jour}
          onJour={onJour}
          onArticle={onArticle}
        />
      )}
    </VueDonnees>
  )
}

function Contenu({
  jours,
  selection,
  magasin,
  jourDemande,
  onJour,
  onArticle,
}: {
  jours: JourStock[]
  selection: Selection
  magasin: Magasin
  jourDemande: string | null
  onJour: (jour: string | null) => void
  onArticle: (itemId: string) => void
}) {
  // Le jour de l'adresse peut être sorti de la période : on retombe alors sur
  // le dernier jour, sans réécrire l'adresse derrière le dos de l'utilisateur.
  const index = useMemo(() => {
    const trouve = jourDemande ? jours.findIndex((j) => j.stock_date === jourDemande) : -1
    return trouve >= 0 ? trouve : jours.length - 1
  }, [jours, jourDemande])
  const courant = jours[index]
  const precedent = index > 0 ? jours[index - 1] : undefined
  const dernier = jours[jours.length - 1]

  const choisir = useCallback(
    (cible: string) => onJour(cible === dernier?.stock_date ? null : cible),
    [onJour, dernier],
  )

  if (!courant) return null
  const logisticien = magasin.logisticien

  return (
    <div className="pile">
      <div className="h-jour">
        <button
          type="button"
          className="bouton bouton--icone"
          disabled={index <= 0}
          onClick={() => precedent && choisir(precedent.stock_date)}
          aria-label="Jour de stock précédent"
          title="Jour de stock précédent"
        >
          ‹
        </button>
        <select
          className="champ h-jour__choix"
          aria-label="Jour de stock"
          value={courant.stock_date}
          onChange={(evenement) => choisir(evenement.target.value)}
        >
          {[...jours].reverse().map((j) => (
            <option key={j.stock_date} value={j.stock_date}>
              {jourLong(j.stock_date)}
              {j.photo_erp ? '' : ' — photo ERP absente'}
            </option>
          ))}
        </select>
        <button
          type="button"
          className="bouton bouton--icone"
          disabled={index >= jours.length - 1}
          onClick={() => {
            const suivant = jours[index + 1]
            if (suivant) choisir(suivant.stock_date)
          }}
          aria-label="Jour de stock suivant"
          title="Jour de stock suivant"
        >
          ›
        </button>
        {index < jours.length - 1 && (
          <button type="button" className="bouton bouton--discret" onClick={() => onJour(null)}>
            Dernier jour
          </button>
        )}
        <span className="attenue h-jour__regle">
          Relevé {logisticien} du jour comparé à la photo ERP de la veille ({magasin.emplacement_erp}).
        </span>
      </div>

      {!courant.photo_erp && (
        <div className="bandeau bandeau--attention" role="status">
          <strong>Photo ERP de la veille absente.</strong>
          <span>
            Aucun stock ERP n’a pu être rapproché ce jour-là : tous les articles apparaissent «{' '}
            {magasin.libelles_statut.LOGISTIQUE_SEUL} ». Ce jour n’est pas significatif et il est
            écarté des courbes.
          </span>
        </div>
      )}

      <Indicateurs courant={courant} precedent={precedent} logisticien={logisticien} />

      <Courbes jours={jours} courant={courant.stock_date} logisticien={logisticien} onJour={choisir} />

      <TableArticles
        selection={selection}
        magasin={magasin}
        jour={courant}
        onArticle={onArticle}
      />

      <Historique jours={jours} courant={courant.stock_date} logisticien={logisticien} onJour={choisir} />
    </div>
  )
}

/* -------------------------------------------------------------------------
   Indicateurs du jour
   ------------------------------------------------------------------------- */

function Indicateurs({
  courant,
  precedent,
  logisticien,
}: {
  courant: JourStock
  precedent: JourStock | undefined
  logisticien: string
}) {
  // Un jour sans photo ERP n'est comparable à rien : ni lui ni son voisin ne
  // doivent produire une variation spectaculaire et fausse.
  const comparable = precedent && precedent.photo_erp && courant.photo_erp ? precedent : undefined
  const veille = comparable ? 'vs jour précédent' : null

  const dArticles = differencePoints(courant.taux_articles, comparable?.taux_articles)
  const dQuantite = differencePoints(courant.taux_quantite, comparable?.taux_quantite)
  const dEcarts = difference(courant.nb_en_ecart, comparable?.nb_en_ecart)
  const dValeur = difference(courant.ecart_abs_valorise, comparable?.ecart_abs_valorise)

  return (
    <div className="h-tuiles">
      <Tuile
        libelle="Concordance des articles"
        valeur={courant.photo_erp ? pourcent(courant.taux_articles) : '—'}
        aide="Part des articles dont la quantité ERP et la quantité relevée sont strictement égales."
        delta={veille && deltaPoints(dArticles)}
        tendance={tendance(dArticles, 1)}
        pied={
          <span className="attenue">
            {nombre(courant.nb_concordants)} / {nombre(courant.nb_articles)} articles
          </span>
        }
      />
      <Tuile
        libelle="Concordance des quantités"
        valeur={courant.photo_erp ? pourcent(courant.taux_quantite) : '—'}
        aide="Quantité commune aux deux sources rapportée à la plus grande des deux, article par article : Σ min(ERP, relevé) / Σ max(ERP, relevé)."
        delta={veille && deltaPoints(dQuantite)}
        tendance={tendance(dQuantite, 1)}
        pied={veille && <span className="attenue">{veille}</span>}
      />
      <Tuile
        libelle="Articles en écart"
        valeur={nombre(courant.nb_en_ecart)}
        aide="Articles dont les deux quantités diffèrent, ou présents d'un seul côté."
        delta={veille && deltaNombre(dEcarts)}
        tendance={tendance(dEcarts, -1)}
        pied={
          <span className="attenue">
            {courant.nb_nouveaux_ecarts} nouveau{courant.nb_nouveaux_ecarts > 1 ? 'x' : ''} ·{' '}
            {courant.nb_ecarts_resolus} résolu{courant.nb_ecarts_resolus > 1 ? 's' : ''}
          </span>
        }
      />
      <Tuile
        libelle="Stock ERP (veille)"
        valeur={courant.photo_erp ? quantite(courant.qte_erp) : '—'}
        aide="Somme des quantités de la photo ERP de la veille, sur les articles de la sélection. Les unités sont mêlées : à lire comme un ordre de grandeur."
        pied={<span className="attenue">{euro(courant.photo_erp ? courant.valeur_erp : null)}</span>}
      />
      <Tuile
        libelle={`Stock ${logisticien}`}
        valeur={quantite(courant.qte_logistique)}
        aide="Somme des quantités du relevé du jour, sur les articles de la sélection. Les unités sont mêlées : à lire comme un ordre de grandeur."
        pied={
          <span className="attenue">
            {euro(courant.valeur_logistique)} · écart net {ecartSigne(courant.ecart_net)}
          </span>
        }
      />
      <Tuile
        libelle="Écart valorisé"
        valeur={courant.photo_erp ? euro(courant.ecart_abs_valorise) : '—'}
        aide="Somme des écarts en valeur absolue, valorisés au coût standard. Un excédent ne compense pas un manquant."
        delta={veille && dValeur !== null ? `${dValeur > 0 ? '+' : dValeur < 0 ? '-' : ''}${euro(Math.abs(dValeur))}` : null}
        tendance={tendance(dValeur, -1)}
        pied={
          !courant.photo_erp ? (
            <span className="attenue">non significatif</span>
          ) : courant.nb_ecarts_non_valorises > 0 ? (
            <span className="attenue" title="Écarts sur des articles sans coût standard : ils comptent pour 0 €.">
              {courant.nb_ecarts_non_valorises} écart{courant.nb_ecarts_non_valorises > 1 ? 's' : ''} sans coût
            </span>
          ) : (
            <span className="attenue">net {euro(courant.ecart_net_valorise)}</span>
          )
        }
      />
    </div>
  )
}

/* -------------------------------------------------------------------------
   Courbes de la période
   ------------------------------------------------------------------------- */

function Courbes({
  jours,
  courant,
  logisticien,
  onJour,
}: {
  jours: JourStock[]
  courant: string
  logisticien: string
  onJour: (jour: string) => void
}) {
  const { dates, taux, stocks, notes } = useMemo(() => {
    // Sans photo ERP, le taux du jour vaut 0 par construction, pas par mesure :
    // le point est retiré, la courbe s'interrompt.
    const mesure = <T,>(jour: JourStock, valeur: T): T | null => (jour.photo_erp ? valeur : null)
    return {
      dates: jours.map((j) => j.stock_date),
      taux: [
        { nom: 'Articles', couleur: 'var(--serie-3)', valeurs: jours.map((j) => mesure(j, j.taux_articles)) },
        { nom: 'Quantités', couleur: 'var(--serie-4)', valeurs: jours.map((j) => mesure(j, j.taux_quantite)) },
      ],
      stocks: [
        { nom: 'ERP (veille)', couleur: 'var(--serie-1)', valeurs: jours.map((j) => mesure(j, j.qte_erp)) },
        { nom: logisticien, couleur: 'var(--serie-2)', valeurs: jours.map((j) => j.qte_logistique) },
      ],
      notes: Object.fromEntries(
        jours.filter((j) => !j.photo_erp).map((j) => [j.stock_date, 'Photo ERP absente : jour non significatif']),
      ),
    }
  }, [jours, logisticien])

  return (
    <div className="h-graphiques">
      <Carte
        titre="Taux de concordance"
        aide="Part des articles strictement concordants, et part des quantités communes aux deux sources. L'axe ne part pas de zéro."
        legende={<Legende items={taux.map((s) => ({ libelle: s.nom, couleur: s.couleur }))} />}
      >
        <GraphiqueLignes
          jours={dates}
          series={taux}
          formater={(valeur) => pourcent(valeur)}
          formaterAxe={(valeur) => pourcent(valeur, 0)}
          plafond={100}
          jourSelectionne={courant}
          onSelection={onJour}
          notes={notes}
          description="Évolution jour par jour du taux de concordance des articles et des quantités."
        />
      </Carte>
      <Carte
        titre="Stock total"
        aide="Somme des quantités des deux sources sur la sélection, toutes unités confondues. L'axe ne part pas de zéro."
        legende={<Legende items={stocks.map((s) => ({ libelle: s.nom, couleur: s.couleur }))} />}
      >
        <GraphiqueLignes
          jours={dates}
          series={stocks}
          formater={quantite}
          formaterAxe={quantite}
          jourSelectionne={courant}
          onSelection={onJour}
          notes={notes}
          description={`Évolution jour par jour du stock total selon l'ERP et selon ${logisticien}.`}
        />
      </Carte>
    </div>
  )
}

/* -------------------------------------------------------------------------
   Articles du jour
   ------------------------------------------------------------------------- */

function TableArticles({
  selection,
  magasin,
  jour,
  onArticle,
}: {
  selection: Selection
  magasin: Magasin
  jour: JourStock
  onArticle: (itemId: string) => void
}) {
  const [vue, setVue] = useState<VueLignes>('ecarts')
  const [recherche, setRecherche] = useState('')
  const [tri, setTri] = useState<Tri>(TRI_DEFAUT)
  const [page, setPage] = useState(1)

  // Tout changement de critère ramène à la première page.
  useEffect(() => setPage(1), [selection, jour.stock_date, vue, recherche, tri])

  const requete = { vue, recherche, tri: tri.cle, sens: tri.sens, page, taille: TAILLE_PAGE }
  const lignes = useQuery({
    queryKey: ['hambach', 'lignes', selection, jour.stock_date, requete],
    queryFn: () => apiHambach.lignesJour(selection, jour.stock_date, requete),
    placeholderData: keepPreviousData,
  })

  const libelles = magasin.libelles_statut
  const vues: Array<{ cle: VueLignes; libelle: string; nombre: number }> = [
    { cle: 'ecarts', libelle: 'Tous les écarts', nombre: jour.nb_en_ecart },
    { cle: 'ECART', libelle: libelles.ECART, nombre: jour.nb_ecart_quantite },
    { cle: 'ERP_SEUL', libelle: libelles.ERP_SEUL, nombre: jour.nb_erp_seul },
    { cle: 'LOGISTIQUE_SEUL', libelle: libelles.LOGISTIQUE_SEUL, nombre: jour.nb_logistique_seul },
    { cle: 'CONCORDANT', libelle: libelles.CONCORDANT, nombre: jour.nb_concordants },
    { cle: 'tous', libelle: 'Tous les articles', nombre: jour.nb_articles },
  ]

  return (
    <Carte
      titre={`Articles du ${jourLong(jour.stock_date)}`}
      actions={
        <BoutonsExport
          onExport={(format) =>
            exportsHambach.jour(selection, jour.stock_date, { vue, recherche, tri: tri.cle, sens: tri.sens }, format)
          }
        />
      }
    >
      <div className="h-barre">
        <select
          className="champ"
          aria-label="Articles affichés"
          value={vue}
          onChange={(evenement) => setVue(evenement.target.value as VueLignes)}
        >
          {vues.map((option) => (
            <option key={option.cle} value={option.cle}>
              {option.libelle} ({nombre(option.nombre)})
            </option>
          ))}
        </select>
        <ChampRecherche valeur={recherche} onChangement={setRecherche} libelle="Rechercher un article ou une désignation" />
      </div>

      <VueDonnees
        chargement={lignes.isLoading}
        erreur={lignes.error}
        donnees={lignes.data}
        onReessayer={() => lignes.refetch()}
        squelette={<SqueletteLignes />}
      >
        {(resultat) => (
          <>
            <div className="h-defilement" style={{ opacity: lignes.isPlaceholderData ? 0.6 : 1 }}>
              <table className="tableau">
                <thead>
                  <tr>
                    <EnteteTri cle="item_id" libelle="Article" tri={tri} onTri={setTri} sensInitial="asc" />
                    <EnteteTri cle="item_name" libelle="Désignation" tri={tri} onTri={setTri} sensInitial="asc" />
                    <EnteteTri cle="categorie" libelle="Catégorie" tri={tri} onTri={setTri} sensInitial="asc" />
                    <EnteteTri cle="programme" libelle="Programme" tri={tri} onTri={setTri} sensInitial="asc" />
                    <EnteteTri cle="qte_erp" libelle="ERP (veille)" tri={tri} onTri={setTri} droite />
                    <EnteteTri cle="qte_logistique" libelle={magasin.logisticien} tri={tri} onTri={setTri} droite />
                    <EnteteTri
                      cle="ecart_abs"
                      libelle="Écart"
                      tri={tri}
                      onTri={setTri}
                      droite
                      aide={`${magasin.logisticien} − ERP. Trié sur la valeur absolue.`}
                    />
                    <EnteteTri
                      cle="taux_quantite"
                      libelle="Concordance"
                      tri={tri}
                      onTri={setTri}
                      droite
                      sensInitial="asc"
                      aide="min(ERP, relevé) / max(ERP, relevé)"
                    />
                    <EnteteTri cle="statut" libelle="Statut" tri={tri} onTri={setTri} sensInitial="asc" />
                    <EnteteTri
                      cle="jours_en_ecart"
                      libelle="Depuis"
                      tri={tri}
                      onTri={setTri}
                      droite
                      aide="Nombre de jours de stock consécutifs en écart, celui-ci compris."
                    />
                    <EnteteTri
                      cle="ecart_valorise"
                      libelle="Écart valorisé"
                      tri={tri}
                      onTri={setTri}
                      droite
                      aide="Écart × coût standard. Trié sur la valeur absolue."
                    />
                  </tr>
                </thead>
                <tbody>
                  {resultat.lignes.map((ligne) => (
                    <tr key={ligne.item_id}>
                      <td>
                        <button
                          type="button"
                          className="h-lien mono"
                          onClick={() => onArticle(ligne.item_id)}
                          title="Ouvrir l'historique de cet article"
                        >
                          {ligne.item_id}
                        </button>
                      </td>
                      <td className="h-designation" title={ligne.item_name ?? undefined}>
                        {ligne.item_name ?? <span className="attenue">—</span>}
                      </td>
                      <td>{ligne.categorie}</td>
                      <td>{ligne.programme}</td>
                      <td className="droite">{quantite(ligne.qte_erp)}</td>
                      <td className="droite">{quantite(ligne.qte_logistique)}</td>
                      <td className="droite h-ecart">{ecartSigne(ligne.ecart)}</td>
                      <td className="droite">{pourcent(ligne.taux_quantite)}</td>
                      <td>
                        <PastilleStatut statut={ligne.statut} libelles={libelles} />
                      </td>
                      <td className="droite">
                        {ligne.jours_en_ecart === 0 ? (
                          <span className="attenue">—</span>
                        ) : ligne.jours_en_ecart === 1 ? (
                          <span className="h-nouveau">nouveau</span>
                        ) : (
                          `${ligne.jours_en_ecart} j`
                        )}
                      </td>
                      <td className="droite">
                        {ligne.ecart_valorise === null ? (
                          <span className="attenue" title="Article sans coût standard">
                            —
                          </span>
                        ) : (
                          euro(ligne.ecart_valorise)
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
              {resultat.total === 0 && (
                <EtatVide
                  titre={vue === 'ecarts' && !recherche ? 'Aucun écart ce jour-là' : 'Aucun article ne correspond'}
                  message={
                    vue === 'ecarts' && !recherche
                      ? 'Les deux sources concordent sur tous les articles de la sélection.'
                      : 'Modifiez la recherche ou le statut affiché.'
                  }
                />
              )}
            </div>
            <Pagination page={resultat.page} taille={resultat.taille} total={resultat.total} onPage={setPage} nom="article" />
          </>
        )}
      </VueDonnees>
    </Carte>
  )
}

/* -------------------------------------------------------------------------
   Historique chiffré — la vue tabulaire des courbes
   ------------------------------------------------------------------------- */

function Historique({
  jours,
  courant,
  logisticien,
  onJour,
}: {
  jours: JourStock[]
  courant: string
  logisticien: string
  onJour: (jour: string) => void
}) {
  const lignes = useMemo(() => [...jours].reverse(), [jours])
  return (
    <Carte titre="Historique jour par jour" pliCle="hambach-historique-jours">
      <div className="h-defilement h-defilement--borne">
        <table className="tableau">
          <thead>
            <tr>
              <th className="non-triable">Jour de stock</th>
              <th className="non-triable droite">Articles</th>
              <th className="non-triable droite">Concordants</th>
              <th className="non-triable droite">En écart</th>
              <th className="non-triable droite">Conc. articles</th>
              <th className="non-triable droite">Conc. quantités</th>
              <th className="non-triable droite">ERP (veille)</th>
              <th className="non-triable droite">{logisticien}</th>
              <th className="non-triable droite">Écart net</th>
              <th className="non-triable droite">Écart valorisé</th>
            </tr>
          </thead>
          <tbody>
            {lignes.map((jour) => (
              <tr
                key={jour.stock_date}
                aria-selected={jour.stock_date === courant}
                className="h-ligne-cliquable"
                onClick={() => onJour(jour.stock_date)}
              >
                <td>
                  <button type="button" className="h-lien" onClick={() => onJour(jour.stock_date)}>
                    {jourLong(jour.stock_date)}
                  </button>
                  {!jour.photo_erp && (
                    <span className="h-note" title="La photo ERP de la veille manquait : jour non significatif.">
                      photo ERP absente
                    </span>
                  )}
                </td>
                <td className="droite">{nombre(jour.nb_articles)}</td>
                <td className="droite">{nombre(jour.nb_concordants)}</td>
                <td className="droite">{nombre(jour.nb_en_ecart)}</td>
                <td className="droite">{jour.photo_erp ? pourcent(jour.taux_articles) : '—'}</td>
                <td className="droite">{jour.photo_erp ? pourcent(jour.taux_quantite) : '—'}</td>
                <td className="droite">{jour.photo_erp ? quantite(jour.qte_erp) : '—'}</td>
                <td className="droite">{quantite(jour.qte_logistique)}</td>
                <td className="droite">{jour.photo_erp ? ecartSigne(jour.ecart_net) : '—'}</td>
                <td className="droite">{jour.photo_erp ? euro(jour.ecart_abs_valorise) : '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Carte>
  )
}
