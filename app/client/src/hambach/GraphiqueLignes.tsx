/**
 * Courbes d'évolution jour par jour — une ou deux séries sur un même axe.
 *
 * Règles tenues, dans la lignée de `components/charts/primitives` :
 *
 * - un seul axe des ordonnées : les séries d'un graphique ont la même unité ;
 * - l'échelle ne part pas de zéro. Ce sont des courbes, pas des barres : on y
 *   lit une variation, et 93 % contre 95 % sur un axe 0-100 serait une ligne
 *   plate. Les graduations sont écrites, l'origine tronquée n'est pas cachée ;
 * - un point sans valeur (photo ERP manquante) interrompt le trait au lieu de
 *   plonger vers zéro — un trou de données ne doit pas se lire comme une chute ;
 * - l'identité d'une série ne tient pas à sa seule couleur : légende dans
 *   l'en-tête de la carte, et nom écrit au bout du trait ;
 * - survol : repère vertical et infobulle donnant toutes les séries du jour ;
 *   la cible est la colonne entière, pas le point.
 */

import { useEffect, useMemo, useRef, useState } from 'react'

import { useInfobulle } from '@/components/charts/primitives'

import { jourCourt, jourLong } from './format'

export interface SerieLigne {
  nom: string
  couleur: string
  /** Une valeur par jour, alignée sur `jours` ; `null` = pas de mesure. */
  valeurs: Array<number | null>
}

const MARGES = { haut: 12, droite: 112, bas: 24, gauche: 52 }

/** Graduations « rondes » couvrant [min, max], sans imposer le zéro. */
function graduationsLibres(min: number, max: number, cible = 4): number[] {
  if (min === max) {
    const marge = Math.abs(min) * 0.05 || 1
    min -= marge
    max += marge
  }
  const brut = (max - min) / cible
  const magnitude = 10 ** Math.floor(Math.log10(brut))
  const normalise = brut / magnitude
  const pas = (normalise >= 5 ? 10 : normalise >= 2 ? 5 : normalise >= 1 ? 2 : 1) * magnitude
  const debut = Math.floor(min / pas) * pas
  const fin = Math.ceil(max / pas) * pas
  const valeurs: number[] = []
  for (let valeur = debut; valeur <= fin + pas / 2; valeur += pas) {
    valeurs.push(Number(valeur.toPrecision(12)))
  }
  return valeurs
}

/** Largeur disponible du conteneur, suivie au redimensionnement. */
function useLargeur(): [React.RefObject<HTMLDivElement | null>, number] {
  const reference = useRef<HTMLDivElement | null>(null)
  const [largeur, setLargeur] = useState(720)
  useEffect(() => {
    const element = reference.current
    if (!element) return undefined
    const mesurer = () => setLargeur(Math.max(260, Math.floor(element.clientWidth)))
    mesurer()
    const observateur = new ResizeObserver(mesurer)
    observateur.observe(element)
    return () => observateur.disconnect()
  }, [])
  return [reference, largeur]
}

export function GraphiqueLignes({
  jours,
  series,
  formater,
  formaterAxe = formater,
  jourSelectionne,
  onSelection,
  plafond,
  notes,
  hauteur = 220,
  description,
}: {
  /** Jours de stock, au format ISO, dans l'ordre chronologique. */
  jours: string[]
  series: SerieLigne[]
  formater: (valeur: number) => string
  formaterAxe?: (valeur: number) => string
  jourSelectionne?: string | null
  onSelection?: (jour: string) => void
  /** Borne haute naturelle de la mesure (100 pour un taux). */
  plafond?: number
  /** Remarque par jour, ajoutée à l'infobulle (« photo ERP absente »). */
  notes?: Record<string, string>
  hauteur?: number
  /** Texte alternatif : ce que le graphique montre. */
  description: string
}) {
  const [reference, largeur] = useLargeur()
  const { afficher, masquer, element } = useInfobulle()
  const [survol, setSurvol] = useState<number | null>(null)

  const trace = useMemo(() => {
    const valeurs = series.flatMap((serie) => serie.valeurs).filter((v): v is number => v !== null)
    if (valeurs.length === 0 || jours.length === 0) return null

    let ticks = graduationsLibres(Math.min(...valeurs), Math.max(...valeurs))
    if (plafond !== undefined) ticks = ticks.filter((tick) => tick <= plafond)
    const bas = Math.min(...ticks, ...valeurs)
    const haut = Math.max(...ticks, ...valeurs)
    const etendue = haut - bas || 1

    const largeurTrace = largeur - MARGES.gauche - MARGES.droite
    const hauteurTrace = hauteur - MARGES.haut - MARGES.bas
    const x = (index: number) =>
      MARGES.gauche + (jours.length === 1 ? largeurTrace / 2 : (index / (jours.length - 1)) * largeurTrace)
    const y = (valeur: number) => MARGES.haut + hauteurTrace - ((valeur - bas) / etendue) * hauteurTrace

    // Un segment par plage continue de valeurs : un `null` rompt le trait.
    const chemins = series.map((serie) => {
      let chemin = ''
      let leve = true
      serie.valeurs.forEach((valeur, index) => {
        if (valeur === null) {
          leve = true
          return
        }
        chemin += `${leve ? 'M' : 'L'} ${x(index).toFixed(1)} ${y(valeur).toFixed(1)} `
        leve = false
      })
      return chemin
    })

    // Étiquettes de fin de trait, écartées l'une de l'autre si elles se touchent.
    const fins = series
      .map((serie, rang) => {
        const dernier = serie.valeurs.reduce<number>((acc, v, i) => (v !== null ? i : acc), -1)
        const valeur = dernier >= 0 ? serie.valeurs[dernier] : null
        return valeur === null || valeur === undefined
          ? null
          : { rang, nom: serie.nom, x: x(dernier), y: y(valeur) }
      })
      .filter((fin): fin is NonNullable<typeof fin> => fin !== null)
      .sort((a, b) => a.y - b.y)
    for (let i = 1; i < fins.length; i += 1) {
      const precedent = fins[i - 1]
      const courant = fins[i]
      if (precedent && courant && courant.y - precedent.y < 13) courant.y = precedent.y + 13
    }

    const pasEtiquette = Math.max(1, Math.ceil(jours.length / Math.max(1, Math.floor(largeurTrace / 56))))
    return { ticks, x, y, chemins, fins, pasEtiquette, largeurTrace, hauteurTrace }
  }, [jours, series, largeur, hauteur, plafond])

  if (!trace) return <div ref={reference} className="h-graphique h-graphique--vide" />

  const { ticks, x, y, chemins, fins, pasEtiquette, largeurTrace, hauteurTrace } = trace
  const indexSelection = jourSelectionne ? jours.indexOf(jourSelectionne) : -1

  /** Jour le plus proche du pointeur : la cible est la colonne, pas le point. */
  const indexDepuis = (evenement: React.MouseEvent<SVGRectElement>): number => {
    const cadre = evenement.currentTarget.getBoundingClientRect()
    const ratio = (evenement.clientX - cadre.left) / (cadre.width || 1)
    return Math.min(jours.length - 1, Math.max(0, Math.round(ratio * (jours.length - 1))))
  }

  const surSurvol = (evenement: React.MouseEvent<SVGRectElement>) => {
    const index = indexDepuis(evenement)
    const jour = jours[index]
    if (jour === undefined) return
    setSurvol(index)
    afficher(evenement, {
      titre: jourLong(jour),
      lignes: series.map((serie) => {
        const valeur = serie.valeurs[index]
        return {
          libelle: serie.nom,
          valeur: valeur === null || valeur === undefined ? '—' : formater(valeur),
          couleur: serie.couleur,
        }
      }),
      note: notes?.[jour] ?? (onSelection ? 'Cliquer pour ouvrir ce jour' : undefined),
    })
  }

  return (
    <div ref={reference} className="h-graphique">
      <svg
        width={largeur}
        height={hauteur}
        viewBox={`0 0 ${largeur} ${hauteur}`}
        role="img"
        aria-label={description}
      >
        {ticks.map((tick) => (
          <g key={tick}>
            <line
              x1={MARGES.gauche}
              x2={largeur - MARGES.droite}
              y1={y(tick)}
              y2={y(tick)}
              stroke="var(--grille)"
              strokeWidth={1}
            />
            <text x={MARGES.gauche - 6} y={y(tick) + 3} textAnchor="end" fontSize={10} fill="var(--encre-attenuee)">
              {formaterAxe(tick)}
            </text>
          </g>
        ))}

        {jours.map((jour, index) =>
          index % pasEtiquette === 0 ? (
            <text key={jour} x={x(index)} y={hauteur - 6} textAnchor="middle" fontSize={10} fill="var(--encre-attenuee)">
              {jourCourt(jour)}
            </text>
          ) : null,
        )}

        {/* Jour ouvert dans la page : repère permanent, discret. */}
        {indexSelection >= 0 && (
          <line
            x1={x(indexSelection)}
            x2={x(indexSelection)}
            y1={MARGES.haut}
            y2={MARGES.haut + hauteurTrace}
            stroke="var(--axe)"
            strokeWidth={1}
            strokeDasharray="3 3"
          />
        )}
        {survol !== null && (
          <line
            x1={x(survol)}
            x2={x(survol)}
            y1={MARGES.haut}
            y2={MARGES.haut + hauteurTrace}
            stroke="var(--encre-attenuee)"
            strokeWidth={1}
          />
        )}

        {chemins.map((chemin, rang) => (
          <path
            key={series[rang]?.nom}
            d={chemin}
            fill="none"
            stroke={series[rang]?.couleur}
            strokeWidth={2}
            strokeLinejoin="round"
            strokeLinecap="round"
          />
        ))}

        {/* Points : seulement là où ils portent une information — un jour
            isolé entre deux trous (invisible en trait seul), le jour ouvert,
            le jour survolé. Anneau de surface pour les détacher des traits. */}
        {series.map((serie) =>
          serie.valeurs.map((valeur, index) => {
            if (valeur === null) return null
            const isole =
              (serie.valeurs[index - 1] ?? null) === null && (serie.valeurs[index + 1] ?? null) === null
            const actif = index === survol || index === indexSelection
            if (!isole && !actif) return null
            return (
              <circle
                key={`${serie.nom}-${index}`}
                cx={x(index)}
                cy={y(valeur)}
                r={actif ? 4 : 2.5}
                fill={serie.couleur}
                stroke="var(--surface)"
                strokeWidth={2}
              />
            )
          }),
        )}

        {fins.map((fin) => (
          <text key={fin.nom} x={fin.x + 8} y={fin.y + 3.5} fontSize={10.5} fontWeight={600} fill="var(--encre-secondaire)">
            {fin.nom}
          </text>
        ))}

        <rect
          x={MARGES.gauche}
          y={MARGES.haut}
          width={largeurTrace}
          height={hauteurTrace}
          fill="transparent"
          style={{ cursor: onSelection ? 'pointer' : 'default' }}
          onMouseMove={surSurvol}
          onMouseLeave={() => {
            setSurvol(null)
            masquer()
          }}
          onClick={(evenement) => {
            const jour = jours[indexDepuis(evenement)]
            if (jour !== undefined) onSelection?.(jour)
          }}
        />
      </svg>
      {element}
    </div>
  )
}
