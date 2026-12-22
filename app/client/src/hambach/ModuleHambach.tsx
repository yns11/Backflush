/**
 * Module « MAF / Hambach » : rapprochement quotidien du stock que l'ERP
 * attribue à un magasin de Hambach et du relevé de son logisticien.
 *
 * Trois onglets partagent une même sélection — magasin, période, catégories,
 * programmes — tenue dans l'adresse (`etat.ts`). Le module ne fait que lire ce
 * que le job a publié dans Lakebase ; il n'interroge jamais le catalogue.
 */

import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'

import { ErreurApi } from '@/api/client'
import { EnteteModule } from '@/components/EnteteModule'
import { EtatErreur, EtatVide, Squelette } from '@/components/Etats'
import { SelecteurMultiple } from '@/components/SelecteurMultiple'
import { date, horodatage } from '@/lib/format'

import { apiHambach, exportsHambach } from './api'
import { PERIODES, useEtatModule, useSelection, type EtatModule, type Onglet } from './etat'
import { OngletArticle } from './OngletArticle'
import { OngletJour } from './OngletJour'
import { OngletQualite } from './OngletQualite'
import type { Magasin, Perimetre, Selection } from './types'

import './hambach.css'

const ONGLETS: Array<{ cle: Onglet; libelle: string }> = [
  { cle: 'jour', libelle: 'Par jour' },
  { cle: 'articles', libelle: 'Par article' },
  { cle: 'qualite', libelle: 'Qualité des données' },
]

export function ModuleHambach() {
  const { etat, modifier } = useEtatModule()
  const perimetre = useQuery({ queryKey: ['hambach', 'perimetre'], queryFn: apiHambach.perimetre })

  const magasins = perimetre.data?.magasins ?? []
  const magasin = magasins.find((m) => m.magasin === etat.magasin) ?? magasins[0]
  const selection = useSelection(etat, magasin)
  const vigilance = perimetre.data?.nb_points_vigilance ?? 0

  return (
    <div className="coquille">
      <EnteteModule titre="MAF / Hambach" sousTitre="Stock délesté & magasins avancés fournisseurs">
        <nav className="nav h-nav" aria-label="Onglets du module MAF / Hambach">
          {ONGLETS.map(({ cle, libelle }) => (
            <button
              key={cle}
              type="button"
              className="nav__lien"
              aria-current={etat.onglet === cle ? 'page' : undefined}
              onClick={() => modifier({ onglet: cle })}
            >
              {libelle}
              {cle === 'qualite' && vigilance > 0 && (
                <span className="h-compteur" title={`${vigilance} point(s) de vigilance`}>
                  {vigilance}
                </span>
              )}
            </button>
          ))}
        </nav>
      </EnteteModule>

      <main className="contenu">
        {perimetre.error ? (
          <Indisponible erreur={perimetre.error} onReessayer={() => perimetre.refetch()} />
        ) : !perimetre.data ? (
          <div className="pile">
            <Squelette hauteur={64} />
            <Squelette hauteur={360} />
          </div>
        ) : !magasin || !selection || magasin.nb_jours === 0 ? (
          <div className="carte">
            <EtatVide
              titre="Aucun relevé de stock pour l'instant"
              message="Les tables du module existent mais ne contiennent encore aucun jour de stock. Elles se remplissent au premier relevé transmis par le logisticien."
            />
          </div>
        ) : (
          <>
            <Fraicheur perimetre={perimetre.data} magasin={magasin} onQualite={() => modifier({ onglet: 'qualite' })} />
            {etat.onglet !== 'qualite' && (
              <BarreFiltres etat={etat} modifier={modifier} magasins={magasins} magasin={magasin} selection={selection} />
            )}
            {etat.onglet === 'qualite' && magasins.length > 1 && (
              <div className="filtres">
                <ChoixMagasin magasins={magasins} magasin={magasin} modifier={modifier} />
              </div>
            )}

            {etat.onglet === 'jour' && (
              <OngletJour
                selection={selection}
                magasin={magasin}
                jour={etat.jour}
                onJour={(jour) => modifier({ jour })}
                onArticle={(article) => modifier({ onglet: 'articles', article })}
              />
            )}
            {etat.onglet === 'articles' && (
              <OngletArticle
                selection={selection}
                magasin={magasin}
                article={etat.article}
                onArticle={(article) => modifier({ article })}
                onJour={(jour) => modifier({ onglet: 'jour', jour })}
              />
            )}
            {etat.onglet === 'qualite' && <OngletQualite magasin={magasin} />}
          </>
        )}
      </main>
    </div>
  )
}

/* -------------------------------------------------------------------------
   États d'ensemble
   ------------------------------------------------------------------------- */

/**
 * Le module vient d'être déployé et son job n'a pas encore tourné : ce n'est
 * pas une panne, et le message doit dire quoi faire plutôt que « erreur ».
 */
function Indisponible({ erreur, onReessayer }: { erreur: unknown; onReessayer: () => void }) {
  if (erreur instanceof ErreurApi && erreur.type === 'DonneesNonPublieesError') {
    return (
      <div className="carte">
        <EtatVide
          titre="Les données du module ne sont pas encore publiées"
          message={erreur.message}
          action={
            <button type="button" className="bouton" onClick={onReessayer}>
              Vérifier à nouveau
            </button>
          }
        />
      </div>
    )
  }
  return <EtatErreur erreur={erreur} onReessayer={onReessayer} />
}

function Fraicheur({
  perimetre,
  magasin,
  onQualite,
}: {
  perimetre: Perimetre
  magasin: Magasin
  onQualite: () => void
}) {
  const echec = perimetre.ingestion_en_echec.length > 0
  return (
    <>
      {echec && (
        <div className="bandeau bandeau--critique" role="alert">
          <strong>Dernière publication incomplète.</strong>
          <span>
            {perimetre.ingestion_en_echec.join(', ')} : la table affichée est celle de la publication précédente.
          </span>
        </div>
      )}
      <p className="h-fraicheur">
        <span>
          <strong>{magasin.magasin_libelle}</strong> · relevé {magasin.logisticien} · emplacement ERP{' '}
          <span className="mono">{magasin.emplacement_erp}</span>
        </span>
        <span>
          Dernier jour de stock : <strong>{date(magasin.date_max)}</strong>
        </span>
        <span>Publié le {horodatage(perimetre.derniere_ingestion)}</span>
        {perimetre.nb_points_vigilance > 0 && (
          <button type="button" className="h-lien" onClick={onQualite}>
            {perimetre.nb_points_vigilance} point{perimetre.nb_points_vigilance > 1 ? 's' : ''} de vigilance
          </button>
        )}
      </p>
    </>
  )
}

/* -------------------------------------------------------------------------
   Sélection commune aux onglets
   ------------------------------------------------------------------------- */

type Modifier = (changement: Partial<EtatModule>) => void

function ChoixMagasin({
  magasins,
  magasin,
  modifier,
}: {
  magasins: Magasin[]
  magasin: Magasin
  modifier: Modifier
}) {
  return (
    <div className="filtres__groupe">
      <label className="etiquette" htmlFor="h-magasin">
        Magasin
      </label>
      <select
        id="h-magasin"
        className="champ"
        value={magasin.magasin}
        // Les catégories, le jour et l'article n'ont de sens que pour un magasin.
        onChange={(evenement) =>
          modifier({ magasin: evenement.target.value, categories: [], programmes: [], jour: null, article: null })
        }
      >
        {magasins.map((m) => (
          <option key={m.magasin} value={m.magasin}>
            {m.magasin_libelle}
          </option>
        ))}
      </select>
    </div>
  )
}

function BarreFiltres({
  etat,
  modifier,
  magasins,
  magasin,
  selection,
}: {
  etat: EtatModule
  modifier: Modifier
  magasins: Magasin[]
  magasin: Magasin
  selection: Selection
}) {
  const [export_, setExport] = useState<{ enCours: boolean; erreur: string | null }>({ enCours: false, erreur: null })
  const filtre =
    etat.periode !== '6m' || etat.categories.length > 0 || etat.programmes.length > 0

  const exporter = async () => {
    setExport({ enCours: true, erreur: null })
    try {
      await exportsHambach.classeur(selection)
      setExport({ enCours: false, erreur: null })
    } catch (cause) {
      setExport({ enCours: false, erreur: cause instanceof ErreurApi ? cause.message : "L'export a échoué." })
    }
  }

  return (
    <div className="filtres">
      {/* Un seul magasin : le choix n'apporte rien, il n'est pas affiché. */}
      {magasins.length > 1 && <ChoixMagasin magasins={magasins} magasin={magasin} modifier={modifier} />}

      <div className="filtres__groupe">
        <span className="etiquette" id="h-periode">
          Période
        </span>
        <div className="bascule" role="group" aria-labelledby="h-periode">
          {PERIODES.map(({ cle, libelle }) => (
            <button
              key={cle}
              type="button"
              className="bascule__option"
              aria-pressed={etat.periode === cle}
              onClick={() => modifier({ periode: cle, debut: null, fin: null })}
            >
              {libelle}
            </button>
          ))}
        </div>
      </div>

      <div className="filtres__groupe">
        <label className="etiquette" htmlFor="h-du">
          Du
        </label>
        <input
          id="h-du"
          type="date"
          className="champ"
          min={magasin.date_min ?? undefined}
          max={selection.fin ?? magasin.date_max ?? undefined}
          value={selection.debut ?? magasin.date_min ?? ''}
          onChange={(evenement) =>
            modifier({ periode: 'perso', debut: evenement.target.value || null, fin: selection.fin })
          }
        />
      </div>
      <div className="filtres__groupe">
        <label className="etiquette" htmlFor="h-au">
          Au
        </label>
        <input
          id="h-au"
          type="date"
          className="champ"
          min={selection.debut ?? magasin.date_min ?? undefined}
          max={magasin.date_max ?? undefined}
          value={selection.fin ?? magasin.date_max ?? ''}
          onChange={(evenement) =>
            modifier({ periode: 'perso', debut: selection.debut, fin: evenement.target.value || null })
          }
        />
      </div>

      <SelecteurMultiple
        libelle="Catégories"
        options={magasin.categories}
        valeurs={etat.categories}
        onChangement={(categories) => modifier({ categories })}
        placeholder="Toutes"
        largeur={190}
      />
      <SelecteurMultiple
        libelle="Programmes"
        options={magasin.programmes}
        valeurs={etat.programmes}
        onChangement={(programmes) => modifier({ programmes })}
        placeholder="Tous"
        largeur={170}
      />

      <div className="filtres__actions">
        {export_.erreur && (
          <span className="h-erreur-export" role="alert">
            {export_.erreur}
          </span>
        )}
        {filtre && (
          <button
            type="button"
            className="bouton bouton--discret"
            onClick={() => modifier({ periode: '6m', debut: null, fin: null, categories: [], programmes: [] })}
          >
            Réinitialiser
          </button>
        )}
        <button
          type="button"
          className="bouton bouton--principal"
          onClick={exporter}
          disabled={export_.enCours}
          title="Classeur Excel de la période : synthèse par jour, détail jour × article, concordance par article."
        >
          {export_.enCours ? 'Export…' : 'Exporter le classeur'}
        </button>
      </div>
    </div>
  )
}
