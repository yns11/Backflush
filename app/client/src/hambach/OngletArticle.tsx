/**
 * Onglet « Par article » : quels articles concordent le moins, et l'histoire
 * de chacun.
 *
 * À gauche la liste — elle sert de sélecteur ; à droite la fiche de l'article
 * choisi. Sans choix explicite, la fiche montre le premier article de la
 * liste, c'est-à-dire le moins concordant de la sélection : l'écran s'ouvre
 * sur ce qui mérite d'être regardé.
 */

import { useEffect, useMemo, useState } from 'react'
import { keepPreviousData, useQuery } from '@tanstack/react-query'

import { Carte, Legende } from '@/components/Carte'
import { EtatVide, Squelette, SqueletteLignes, VueDonnees } from '@/components/Etats'
import { euro, pourcent } from '@/lib/format'

import { apiHambach, exportsHambach } from './api'
import {
  BoutonsExport,
  ChampRecherche,
  EnteteTri,
  Pagination,
  PastilleStatut,
  Tuile,
  type Tri,
} from './composants'
import { ecartSigne, jourLong, quantite } from './format'
import { GraphiqueLignes } from './GraphiqueLignes'
import type { FicheArticle, Magasin, Selection } from './types'

const TAILLE_PAGE = 25
/** Le moins concordant d'abord : c'est l'ordre par défaut du serveur. */
const TRI_DEFAUT: Tri = { cle: 'taux_quantite', sens: 'asc' }

export function OngletArticle({
  selection,
  magasin,
  article,
  onArticle,
  onJour,
}: {
  selection: Selection
  magasin: Magasin
  /** Article demandé par l'adresse ; `null` = le moins concordant. */
  article: string | null
  onArticle: (itemId: string | null) => void
  onJour: (jour: string) => void
}) {
  const [enEcart, setEnEcart] = useState(false)
  const [recherche, setRecherche] = useState('')
  const [tri, setTri] = useState<Tri>(TRI_DEFAUT)
  const [page, setPage] = useState(1)

  useEffect(() => setPage(1), [selection, enEcart, recherche, tri])

  const requete = { enEcart, recherche, tri: tri.cle, sens: tri.sens, page, taille: TAILLE_PAGE }
  const liste = useQuery({
    queryKey: ['hambach', 'articles', selection, requete],
    queryFn: () => apiHambach.articles(selection, requete),
    placeholderData: keepPreviousData,
  })

  // Article affiché quand l'adresse n'en nomme aucun : le moins concordant de
  // la sélection, indépendamment de la recherche et du tri de la liste.
  const parDefaut = useQuery({
    queryKey: ['hambach', 'article-par-defaut', selection],
    queryFn: () =>
      apiHambach.articles(selection, {
        enEcart: false,
        recherche: '',
        tri: TRI_DEFAUT.cle,
        sens: TRI_DEFAUT.sens,
        page: 1,
        taille: 1,
      }),
    enabled: article === null,
  })
  const affiche = article ?? parDefaut.data?.lignes[0]?.item_id ?? null
  const libelles = magasin.libelles_statut

  return (
    <div className="h-deux-colonnes">
      <Carte
        titre="Concordance par article"
        aide="Sur la période : part des quantités communes aux deux sources, et nombre de jours strictement concordants. La colonne « Écart » donne la situation au dernier jour."
        actions={
          <BoutonsExport
            onExport={(format) =>
              exportsHambach.articles(selection, { enEcart, recherche, tri: tri.cle, sens: tri.sens }, format)
            }
          />
        }
      >
        <div className="h-barre">
          <ChampRecherche valeur={recherche} onChangement={setRecherche} libelle="Rechercher un article ou une désignation" />
          <label className="h-case">
            <input type="checkbox" checked={enEcart} onChange={(evenement) => setEnEcart(evenement.target.checked)} />
            En écart au dernier jour
          </label>
        </div>

        <VueDonnees
          chargement={liste.isLoading}
          erreur={liste.error}
          donnees={liste.data}
          onReessayer={() => liste.refetch()}
          squelette={<SqueletteLignes lignes={8} />}
        >
          {(resultat) => (
            <>
              <div className="h-defilement" style={{ opacity: liste.isPlaceholderData ? 0.6 : 1 }}>
                <table className="tableau">
                  <thead>
                    <tr>
                      <EnteteTri cle="item_id" libelle="Article" tri={tri} onTri={setTri} sensInitial="asc" />
                      <EnteteTri
                        cle="taux_quantite"
                        libelle="Conc. qté"
                        tri={tri}
                        onTri={setTri}
                        droite
                        sensInitial="asc"
                        aide="Σ min(ERP, relevé) / Σ max(ERP, relevé) sur la période."
                      />
                      <EnteteTri
                        cle="taux_jours"
                        libelle="Jours conc."
                        tri={tri}
                        onTri={setTri}
                        droite
                        sensInitial="asc"
                        aide="Jours strictement concordants sur les jours où l'article apparaît."
                      />
                      <EnteteTri
                        cle="ecart_abs"
                        libelle="Écart"
                        tri={tri}
                        onTri={setTri}
                        droite
                        aide="Écart au dernier jour de la période. Trié sur la valeur absolue."
                      />
                      <EnteteTri
                        cle="jours_en_ecart"
                        libelle="Depuis"
                        tri={tri}
                        onTri={setTri}
                        droite
                        aide="Jours de stock consécutifs en écart au dernier jour de la période."
                      />
                    </tr>
                  </thead>
                  <tbody>
                    {resultat.lignes.map((ligne) => (
                      <tr
                        key={ligne.item_id}
                        aria-selected={ligne.item_id === affiche}
                        className="h-ligne-cliquable"
                        onClick={() => onArticle(ligne.item_id)}
                      >
                        <td className="h-article">
                          <button type="button" className="h-lien mono" onClick={() => onArticle(ligne.item_id)}>
                            {ligne.item_id}
                          </button>
                          <span className="attenue h-article__nom" title={ligne.item_name ?? undefined}>
                            {ligne.item_name}
                          </span>
                        </td>
                        <td className="droite">{pourcent(ligne.taux_quantite)}</td>
                        <td className="droite">
                          {ligne.nb_jours_concordants} / {ligne.nb_jours}
                        </td>
                        <td className="droite h-ecart">{ecartSigne(ligne.ecart)}</td>
                        <td className="droite">
                          {ligne.jours_en_ecart > 0 ? `${ligne.jours_en_ecart} j` : <span className="attenue">—</span>}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {resultat.total === 0 && (
                  <EtatVide
                    titre="Aucun article ne correspond"
                    message={
                      enEcart && !recherche
                        ? 'Aucun article de la sélection n’est en écart au dernier jour.'
                        : 'Modifiez la recherche ou élargissez les filtres.'
                    }
                  />
                )}
              </div>
              <Pagination page={resultat.page} taille={resultat.taille} total={resultat.total} onPage={setPage} nom="article" />
            </>
          )}
        </VueDonnees>
      </Carte>

      <div className="pile">
        {affiche === null ? (
          parDefaut.isLoading ? (
            <Squelette hauteur={420} />
          ) : (
            <Carte titre="Article">
              <EtatVide titre="Aucun article sur cette sélection" message="Élargissez la période ou retirez un filtre." />
            </Carte>
          )
        ) : (
          <Fiche
            selection={selection}
            magasin={magasin}
            itemId={affiche}
            choisi={article !== null}
            onFermer={() => onArticle(null)}
            onJour={onJour}
            libelles={libelles}
          />
        )}
      </div>
    </div>
  )
}

/* -------------------------------------------------------------------------
   Fiche d'un article
   ------------------------------------------------------------------------- */

function Fiche({
  selection,
  magasin,
  itemId,
  choisi,
  onFermer,
  onJour,
  libelles,
}: {
  selection: Selection
  magasin: Magasin
  itemId: string
  /** L'article vient de l'adresse (et non du choix par défaut). */
  choisi: boolean
  onFermer: () => void
  onJour: (jour: string) => void
  libelles: Magasin['libelles_statut']
}) {
  const fiche = useQuery({
    queryKey: ['hambach', 'article', selection, itemId],
    queryFn: () => apiHambach.article(selection, itemId),
    placeholderData: keepPreviousData,
  })

  return (
    <VueDonnees
      chargement={fiche.isLoading}
      erreur={fiche.error}
      donnees={fiche.data}
      onReessayer={() => fiche.refetch()}
      squelette={<Squelette hauteur={420} />}
    >
      {(donnees) => (
        <ContenuFiche
          donnees={donnees}
          magasin={magasin}
          choisi={choisi}
          onFermer={onFermer}
          onJour={onJour}
          libelles={libelles}
        />
      )}
    </VueDonnees>
  )
}

function ContenuFiche({
  donnees,
  magasin,
  choisi,
  onFermer,
  onJour,
  libelles,
}: {
  donnees: FicheArticle
  magasin: Magasin
  choisi: boolean
  onFermer: () => void
  onJour: (jour: string) => void
  libelles: Magasin['libelles_statut']
}) {
  const { article, resume, historique } = donnees
  const logisticien = magasin.logisticien
  const unite = article.unite ?? undefined

  const { dates, series } = useMemo(
    () => ({
      dates: historique.map((ligne) => ligne.stock_date),
      series: [
        { nom: 'ERP (veille)', couleur: 'var(--serie-1)', valeurs: historique.map((l) => l.qte_erp) },
        { nom: logisticien, couleur: 'var(--serie-2)', valeurs: historique.map((l) => l.qte_logistique) },
      ],
    }),
    [historique, logisticien],
  )
  const recents = useMemo(() => [...historique].reverse(), [historique])

  return (
    <>
      <div className="carte h-fiche">
        <div className="h-fiche__titre">
          <span className="mono h-fiche__code">{article.item_id}</span>
          <span>{article.item_name ?? 'Désignation inconnue'}</span>
          {choisi ? (
            <button type="button" className="bouton bouton--discret" onClick={onFermer} title="Revenir à l'article le moins concordant">
              Fermer
            </button>
          ) : (
            <span className="h-note">le moins concordant de la sélection</span>
          )}
        </div>
        <div className="attenue h-fiche__faits">
          <span>Catégorie : {article.categorie}</span>
          <span>Programme : {article.programme}</span>
          <span>Unité : {article.unite ?? '—'}</span>
          <span>Coût standard : {article.cout_standard === null ? 'non renseigné' : euro(article.cout_standard, 2)}</span>
        </div>
      </div>

      <div className="h-tuiles h-tuiles--fiche">
        <Tuile
          libelle="Concordance des quantités"
          valeur={pourcent(resume.taux_quantite)}
          aide="Σ min(ERP, relevé) / Σ max(ERP, relevé) sur les jours de la période."
        />
        <Tuile
          libelle="Jours concordants"
          valeur={`${resume.nb_jours_concordants} / ${resume.nb_jours}`}
          aide="Jours où les deux quantités sont strictement égales, sur les jours où l'article apparaît."
          pied={<span className="attenue">{pourcent(resume.taux_jours)}</span>}
        />
        <Tuile
          libelle="Écart au dernier jour"
          valeur={ecartSigne(resume.ecart_dernier_jour)}
          unite={unite}
          aide={`${logisticien} − ERP au dernier jour où l'article apparaît.`}
          pied={
            <span className="attenue">
              {resume.dernier_jour ? jourLong(resume.dernier_jour) : '—'}
              {resume.jours_en_ecart > 0 && ` · depuis ${resume.jours_en_ecart} j`}
            </span>
          }
        />
        <Tuile
          libelle="Écart valorisé"
          valeur={euro(resume.ecart_valorise_dernier_jour)}
          aide="Écart du dernier jour × coût standard."
          pied={<PastilleStatut statut={resume.statut_dernier_jour} libelles={libelles} />}
        />
      </div>

      <Carte
        titre="Stock jour par jour"
        aide="Une courbe interrompue signale un jour où l'article est absent de cette source. L'axe ne part pas de zéro."
        legende={<Legende items={series.map((s) => ({ libelle: s.nom, couleur: s.couleur }))} />}
      >
        <GraphiqueLignes
          jours={dates}
          series={series}
          formater={(valeur) => `${quantite(valeur)}${unite ? ` ${unite}` : ''}`}
          formaterAxe={quantite}
          onSelection={onJour}
          description={`Stock de l'article ${article.item_id} jour par jour, selon l'ERP et selon ${logisticien}.`}
        />
      </Carte>

      <Carte titre="Historique de l'article" pliCle="hambach-historique-article">
        <div className="h-defilement h-defilement--borne">
          <table className="tableau">
            <thead>
              <tr>
                <th className="non-triable">Jour de stock</th>
                <th className="non-triable droite">ERP (veille)</th>
                <th className="non-triable droite">{logisticien}</th>
                <th className="non-triable droite">Écart</th>
                <th className="non-triable">Statut</th>
                <th className="non-triable droite">Écart valorisé</th>
              </tr>
            </thead>
            <tbody>
              {recents.map((ligne) => (
                <tr key={ligne.stock_date}>
                  <td>
                    <button type="button" className="h-lien" onClick={() => onJour(ligne.stock_date)} title="Ouvrir ce jour">
                      {jourLong(ligne.stock_date)}
                    </button>
                  </td>
                  <td className="droite">{quantite(ligne.qte_erp)}</td>
                  <td className="droite">{quantite(ligne.qte_logistique)}</td>
                  <td className="droite h-ecart">{ecartSigne(ligne.ecart)}</td>
                  <td>
                    <PastilleStatut statut={ligne.statut} libelles={libelles} />
                  </td>
                  <td className="droite">{ligne.ecart_valorise === null ? '—' : euro(ligne.ecart_valorise)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Carte>
    </>
  )
}
