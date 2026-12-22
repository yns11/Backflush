/**
 * Onglet « Qualité des données » : peut-on se fier aux chiffres des deux
 * autres onglets ?
 *
 * Trois questions, dans l'ordre où elles se posent : les contrôles du job
 * sont-ils conformes, les deux sources sont-elles arrivées chaque jour, et
 * quels articles échappent au rapprochement faute de figurer dans la base
 * article.
 */

import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'

import { Carte } from '@/components/Carte'
import { EtatVide, Squelette, VueDonnees } from '@/components/Etats'
import { horodatage, nombre } from '@/lib/format'

import { apiHambach } from './api'
import { PastilleSeverite, PastilleStatut } from './composants'
import { jourLong, quantite } from './format'
import type { Controle, JourCouverture, Magasin, Qualite } from './types'

export function OngletQualite({ magasin }: { magasin: Magasin }) {
  const qualite = useQuery({
    queryKey: ['hambach', 'qualite', magasin.magasin],
    queryFn: () => apiHambach.qualite(magasin.magasin),
  })

  return (
    <VueDonnees
      chargement={qualite.isLoading}
      erreur={qualite.error}
      donnees={qualite.data}
      onReessayer={() => qualite.refetch()}
      squelette={
        <div className="pile">
          <Squelette hauteur={280} />
          <Squelette hauteur={200} />
        </div>
      }
    >
      {(donnees) => <Contenu donnees={donnees} magasin={magasin} />}
    </VueDonnees>
  )
}

function Contenu({ donnees, magasin }: { donnees: Qualite; magasin: Magasin }) {
  return (
    <div className="pile">
      <Controles controles={donnees.controles} />
      <Couverture jours={donnees.jours} magasin={magasin} />
      <HorsReferentiel donnees={donnees} magasin={magasin} />
    </div>
  )
}

/* -------------------------------------------------------------------------
   Contrôles du job
   ------------------------------------------------------------------------- */

function Controles({ controles }: { controles: Controle[] }) {
  // Les anomalies d'abord ; à gravité égale, l'ordre du serveur (par sévérité).
  const tries = useMemo(
    () => [...controles].sort((a, b) => Number(b.en_anomalie) - Number(a.en_anomalie)),
    [controles],
  )
  const nbAnomalies = controles.filter((c) => c.en_anomalie && c.severite !== 'INFO').length
  const calcul = controles[0]?.loaded_at ?? null

  return (
    <Carte
      titre="Contrôles du dernier traitement"
      message={
        <span className="attenue">
          {nbAnomalies === 0
            ? 'Aucun point de vigilance'
            : `${nbAnomalies} point${nbAnomalies > 1 ? 's' : ''} de vigilance`}
          {calcul && ` · calculés le ${horodatage(calcul)}`}
        </span>
      }
    >
      <div className="h-defilement">
        <table className="tableau h-tableau-libre">
          <thead>
            <tr>
              <th className="non-triable">État</th>
              <th className="non-triable">Contrôle</th>
              <th className="non-triable droite">Valeur</th>
              <th className="non-triable droite">Seuil</th>
              <th className="non-triable">Constat</th>
            </tr>
          </thead>
          <tbody>
            {tries.map((controle) => (
              <tr key={controle.controle}>
                <td>
                  <PastilleSeverite severite={controle.severite} active={controle.en_anomalie} />
                </td>
                <td className="mono">{controle.controle}</td>
                <td className="droite">{quantite(controle.valeur)}</td>
                <td className="droite attenue">{quantite(controle.seuil)}</td>
                <td className="h-constat">{controle.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Carte>
  )
}

/* -------------------------------------------------------------------------
   Couverture des sources, jour par jour
   ------------------------------------------------------------------------- */

type EtatJour = 'complet' | 'sans-erp' | 'manquant' | 'repos'

const ETATS: Record<EtatJour, { libelle: string; detail: string }> = {
  complet: { libelle: 'relevé et photo ERP', detail: 'Les deux sources sont arrivées.' },
  'sans-erp': {
    libelle: 'relevé sans photo ERP',
    detail: 'La photo ERP de la veille manquait : le jour n’est pas significatif.',
  },
  manquant: { libelle: 'jour ouvré sans relevé', detail: 'Aucun relevé reçu : le jour est absent des analyses.' },
  repos: { libelle: 'week-end sans relevé', detail: 'Aucun relevé attendu.' },
}

const MOIS = ['janv.', 'févr.', 'mars', 'avr.', 'mai', 'juin', 'juil.', 'août', 'sept.', 'oct.', 'nov.', 'déc.']

function etatDuJour(jour: JourCouverture): EtatJour {
  if (jour.releve_logistique) return jour.photo_erp ? 'complet' : 'sans-erp'
  return jour.jour_ouvre ? 'manquant' : 'repos'
}

function Couverture({ jours, magasin }: { jours: JourCouverture[]; magasin: Magasin }) {
  const compte = useMemo(() => {
    const total: Record<EtatJour, number> = { complet: 0, 'sans-erp': 0, manquant: 0, repos: 0 }
    jours.forEach((jour) => {
      total[etatDuJour(jour)] += 1
    })
    return total
  }, [jours])

  // Semaines en colonnes, du lundi au dimanche en lignes : un trou récurrent
  // (« jamais de relevé le lundi ») se lit d'un coup d'œil sur une ligne.
  const semaines = useMemo(() => {
    const colonnes: Array<Array<JourCouverture | null>> = []
    jours.forEach((jour) => {
      const [annee, mois, numero] = jour.stock_date.split('-').map(Number)
      const rang = (new Date(Date.UTC(annee ?? 1970, (mois ?? 1) - 1, numero ?? 1)).getUTCDay() + 6) % 7
      if (colonnes.length === 0 || rang === 0) colonnes.push(Array.from({ length: 7 }, () => null))
      const colonne = colonnes[colonnes.length - 1]
      if (colonne) colonne[rang] = jour
    })
    return colonnes
  }, [jours])

  const incidents = useMemo(
    () =>
      jours
        .filter((jour) => {
          const etat = etatDuJour(jour)
          return etat === 'sans-erp' || etat === 'manquant' || jour.nb_doublons_erp_divergents > 0
        })
        .reverse(),
    [jours],
  )

  if (jours.length === 0) {
    return (
      <Carte titre="Arrivée des sources">
        <EtatVide titre="Aucun jour à contrôler" message="Le calendrier se remplit au premier relevé reçu." />
      </Carte>
    )
  }

  return (
    <Carte
      titre="Arrivée des sources"
      aide={`Un jour de stock n'existe que si ${magasin.logisticien} a transmis son relevé ce jour-là. Il n'est significatif que si la photo ERP de la veille existe aussi.`}
    >
      <div className="h-couverture">
        <div className="h-calendrier" role="img" aria-label="Calendrier de l'arrivée des sources, une case par jour">
          <div className="h-calendrier__jours" aria-hidden="true">
            {['L', 'M', 'M', 'J', 'V', 'S', 'D'].map((lettre, index) => (
              <span key={index}>{lettre}</span>
            ))}
          </div>
          {semaines.map((semaine, index) => {
            const premier = semaine.find((jour) => jour !== null)
            return (
              <div key={premier?.stock_date ?? index} className="h-calendrier__semaine">
                {semaine.map((jour, rang) =>
                  jour ? (
                    <span
                      key={jour.stock_date}
                      className={`h-case-jour h-case-jour--${etatDuJour(jour)}`}
                      title={`${jourLong(jour.stock_date)} — ${ETATS[etatDuJour(jour)].libelle}`}
                    />
                  ) : (
                    <span key={rang} className="h-case-jour h-case-jour--vide" />
                  ),
                )}
                <span className="h-calendrier__repere">
                  {premier && Number(premier.stock_date.slice(8, 10)) <= 7
                    ? MOIS[Number(premier.stock_date.slice(5, 7)) - 1]
                    : ''}
                </span>
              </div>
            )
          })}
        </div>

        <ul className="h-couverture__legende">
          {(Object.keys(ETATS) as EtatJour[]).map((etat) => (
            <li key={etat}>
              <span className={`h-case-jour h-case-jour--${etat}`} aria-hidden="true" />
              <span>
                <strong>{compte[etat]}</strong> {ETATS[etat].libelle}
              </span>
            </li>
          ))}
        </ul>
      </div>

      {incidents.length > 0 && (
        <div className="h-defilement h-defilement--borne">
          <table className="tableau h-tableau-libre">
            <thead>
              <tr>
                <th className="non-triable">Jour</th>
                <th className="non-triable">Constat</th>
                <th className="non-triable droite">Articles relevés</th>
                <th className="non-triable droite">Articles ERP</th>
                <th className="non-triable droite">Doublons ERP divergents</th>
              </tr>
            </thead>
            <tbody>
              {incidents.map((jour) => {
                const etat = etatDuJour(jour)
                return (
                  <tr key={jour.stock_date}>
                    <td>{jourLong(jour.stock_date)}</td>
                    <td className="h-constat">
                      {etat === 'complet'
                        ? 'Des lignes ERP en double portent des quantités différentes : la plus grande est retenue.'
                        : ETATS[etat].detail}
                    </td>
                    <td className="droite">{nombre(jour.nb_articles_logistique)}</td>
                    <td className="droite">{nombre(jour.nb_articles_erp)}</td>
                    <td className="droite">{nombre(jour.nb_doublons_erp_divergents)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </Carte>
  )
}

/* -------------------------------------------------------------------------
   Articles hors base article
   ------------------------------------------------------------------------- */

function HorsReferentiel({ donnees, magasin }: { donnees: Qualite; magasin: Magasin }) {
  const articles = donnees.hors_referentiel
  return (
    <Carte
      titre="Articles absents de la base article"
      aide="Ces articles figurent dans le relevé ou dans la photo ERP, mais pas dans la base article. Ils sont exclus des indicateurs, comme dans l'outil d'origine, et listés ici pour être traités."
      message={
        <span className="attenue">
          {articles.length === 0 ? 'Aucun' : `${articles.length} article${articles.length > 1 ? 's' : ''}`} · exclus des
          indicateurs
        </span>
      }
    >
      {articles.length === 0 ? (
        <EtatVide
          titre="Tous les articles sont connus"
          message="Chaque article du relevé et de la photo ERP figure dans la base article."
        />
      ) : (
        <div className="h-defilement h-defilement--borne">
          <table className="tableau">
            <thead>
              <tr>
                <th className="non-triable">Article</th>
                <th className="non-triable">Premier jour</th>
                <th className="non-triable">Dernier jour</th>
                <th className="non-triable droite">Jours</th>
                <th className="non-triable droite">ERP (veille)</th>
                <th className="non-triable droite">{magasin.logisticien}</th>
                <th className="non-triable">Statut au dernier jour</th>
              </tr>
            </thead>
            <tbody>
              {articles.map((article) => (
                <tr key={article.item_id}>
                  <td className="mono">{article.item_id}</td>
                  <td>{jourLong(article.premier_jour)}</td>
                  <td>{jourLong(article.dernier_jour)}</td>
                  <td className="droite">{nombre(article.nb_jours)}</td>
                  <td className="droite">{quantite(article.qte_erp)}</td>
                  <td className="droite">{quantite(article.qte_logistique)}</td>
                  <td>
                    <PastilleStatut statut={article.statut} libelles={magasin.libelles_statut} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </Carte>
  )
}
