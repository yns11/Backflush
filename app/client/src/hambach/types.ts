/**
 * Types du module « MAF / Hambach » — miroir des réponses de `/api/hambach`.
 *
 * Les quantités arrivent en nombres ; un côté absent du rapprochement est
 * `null`, jamais 0 : « l'ERP ne connaît pas cet article ici » et « l'ERP en a
 * zéro » sont deux constats différents.
 */

export type Statut = 'CONCORDANT' | 'ECART' | 'ERP_SEUL' | 'LOGISTIQUE_SEUL'

/** Sous-ensemble de lignes affiché dans la table d'un jour. */
export type VueLignes = 'ecarts' | 'tous' | Statut

export type Sens = 'asc' | 'desc'

export interface Magasin {
  magasin: string
  magasin_libelle: string
  /** Nom affiché de la source du relevé (« Eurologistique »). */
  logisticien: string
  emplacement_erp: string
  date_debut: string | null
  libelles_statut: Record<Statut, string>
  date_min: string | null
  date_max: string | null
  nb_jours: number
  nb_articles: number
  categories: string[]
  programmes: string[]
}

export interface Perimetre {
  magasins: Magasin[]
  derniere_ingestion: string | null
  ingestion_en_echec: string[]
  nb_points_vigilance: number
}

/** Sélection commune aux trois onglets. */
export interface Selection {
  magasin: string
  debut: string | null
  fin: string | null
  categories: string[]
  programmes: string[]
}

/** Agrégat d'un jour de stock sur la sélection. */
export interface JourStock {
  stock_date: string
  nb_articles: number
  nb_concordants: number
  nb_en_ecart: number
  nb_ecart_quantite: number
  nb_erp_seul: number
  nb_logistique_seul: number
  qte_erp: number
  qte_logistique: number
  ecart_net: number
  ecart_abs: number
  ecart_net_valorise: number
  ecart_abs_valorise: number
  valeur_erp: number
  valeur_logistique: number
  nb_ecarts_non_valorises: number
  nb_nouveaux_ecarts: number
  nb_ecarts_resolus: number
  /** Faux : la photo ERP de la veille manquait, le jour n'est pas significatif. */
  photo_erp: boolean
  /** En points de pourcentage ; `null` si aucun article. */
  taux_articles: number | null
  taux_quantite: number | null
}

export interface LigneStock {
  stock_date: string
  item_id: string
  item_name: string | null
  categorie: string
  programme: string
  unite: string | null
  qte_erp: number | null
  qte_logistique: number | null
  ecart: number
  statut: Statut
  statut_veille: Statut | null
  jours_en_ecart: number
  cout_standard: number | null
  ecart_valorise: number | null
  taux_quantite: number
}

export interface Page<T> {
  total: number
  page: number
  taille: number
  lignes: T[]
}

/** Synthèse d'un article sur la période, et sa situation au dernier jour. */
export interface SyntheseArticle {
  item_id: string
  item_name: string | null
  categorie: string
  programme: string
  unite: string | null
  nb_jours: number
  nb_jours_concordants: number
  ecart_abs_cumule: number
  taux_jours: number | null
  taux_quantite: number | null
  /** Situation au dernier jour de la sélection ; `null` si l'article n'y figure pas. */
  qte_erp: number | null
  qte_logistique: number | null
  ecart: number | null
  statut: Statut | null
  jours_en_ecart: number
  ecart_valorise: number | null
}

export interface FicheArticle {
  article: {
    item_id: string
    item_name: string | null
    categorie: string
    programme: string
    unite: string | null
    cout_standard: number | null
  }
  resume: {
    nb_jours: number
    nb_jours_concordants: number
    taux_jours: number | null
    taux_quantite: number | null
    ecart_abs_cumule: number
    dernier_jour: string | null
    ecart_dernier_jour: number | null
    statut_dernier_jour: Statut | null
    jours_en_ecart: number
    ecart_valorise_dernier_jour: number | null
  }
  historique: LigneStock[]
}

export type Severite = 'ERREUR' | 'ALERTE' | 'INFO'

export interface Controle {
  controle: string
  severite: Severite
  domaine: string
  valeur: number
  seuil: number
  en_anomalie: boolean
  message: string
  loaded_at: string | null
}

/** Couverture des sources pour un jour calendaire. */
export interface JourCouverture {
  stock_date: string
  jour_ouvre: boolean
  releve_logistique: boolean
  photo_erp: boolean
  nb_articles_logistique: number
  nb_articles_erp: number
  nb_hors_referentiel: number
  nb_doublons_erp: number
  nb_doublons_erp_divergents: number
}

export interface ArticleHorsReferentiel {
  item_id: string
  nb_jours: number
  premier_jour: string
  dernier_jour: string
  qte_erp: number | null
  qte_logistique: number | null
  statut: Statut
}

export interface Qualite {
  controles: Controle[]
  jours: JourCouverture[]
  hors_referentiel: ArticleHorsReferentiel[]
}
