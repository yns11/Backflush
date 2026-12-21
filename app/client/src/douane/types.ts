/**
 * Types du module douane — le miroir des modèles Pydantic du serveur
 * (`app/server/douane/modeles.py` et `parametres.py`).
 */

// -- Paramétrage -------------------------------------------------------------
export interface Emetteur {
  raison_sociale: string
  coordonnees: string
  contact_libelle: string
  contact_courriel: string
  cachet: string
  pied_de_page: string
}

export interface Client {
  code_client: string
  numero_tva: string
  adresse_postale: string
  adresse_livraison: string
  adresse_facturation: string
}

export interface Expedition {
  incoterm: string
  dimension_palette: string
  hs_code_marchandise: string
  hs_code_emballage: string
  unite_poids: string
  devise: string
}

export interface ArticleDouane {
  reference_client: string
  designation: string
  poids_brut_unitaire_kg: number
}

export interface Emballage {
  type_uc: string
  designation_packing: string
  designation_proforma: string
  poids_unitaire_kg: number
  prix_unitaire: number
}

export interface Mentions {
  commande_emballage: string
  exportation_temporaire: string
  sans_valeur_commerciale: string
  valeur_douane: string
  numeroter_lignes: boolean
}

export interface PiecesJointes {
  bordereau: boolean
  factures: boolean
  packing_list: boolean
  proforma: boolean
}

export interface Courriel {
  destinataires: string[]
  copie: string[]
  objet: string
  corps: string
  pieces_jointes: PiecesJointes
}

export interface ParametresDouane {
  emetteur: Emetteur
  client: Client
  expedition: Expedition
  articles: ArticleDouane[]
  emballages: Emballage[]
  mentions: Mentions
  courriel: Courriel
  controles: { tolerance_poids_pct: number }
}

export interface EtatParametres {
  parametres: ParametresDouane
  /** `base` : lu dans Lakebase. `defaut` : valeurs d'origine. */
  source: 'base' | 'defaut'
  /** Faux si un enregistrement n'a aucune chance d'aboutir. */
  persistance: boolean
  message: string | null
  modifie_par: string | null
  modifie_le: string | null
  variables_courriel: Record<string, string>
}

export interface EtatDouane {
  ia: { active: boolean; endpoint: string }
  limites: { taille_max_fichier_mo: number; factures_max: number; pages_max: number }
  /** Date que porteront les documents (AAAA-MM-JJ), fixée par le serveur. */
  date_du_jour: string
}

// -- Lecture des documents ----------------------------------------------------
export interface InfosLecture {
  nom_fichier: string
  pages: number
  couche_texte: boolean
  appels: number
  duree_s: number
  alertes: string[]
}

/** Transcription d'un document. Opaque pour l'interface, renvoyée telle quelle au serveur. */
export interface Extraction {
  type_document: 'bordereau_de_livraison' | 'facture' | 'autre'
  lecture: InfosLecture | null
  [champ: string]: unknown
}

export interface ExtractionBL extends Extraction {
  numero_bl: string | null
}

export interface ExtractionFacture extends Extraction {
  numero_facture: string | null
}

// -- Rapprochement ------------------------------------------------------------
export type Niveau = 'anomalie' | 'avertissement' | 'information'

export interface Controle {
  niveau: Niveau
  code: string
  titre: string
  detail: string
  documents: string[]
}

export interface ArticleBL {
  numero_article: string | null
  reference_client: string | null
  designation: string | null
  commande: string | null
  types_uc: string[]
  quantite: number
  nombre_uc: number
  expedie_annonce: number[]
  pages: number[]
}

export interface ArticleFacture {
  numero_article: string | null
  reference_client: string | null
  quantite: number
  montant: number
  factures: string[]
}

export interface LigneTransport {
  reference_client: string
  designation: string
  quantite: number
  poids_brut_unitaire_kg: number
  numero_article?: string | null
}

export interface EmballageTransport {
  type_uc: string
  designation_packing: string
  designation_proforma: string
  quantite: number
  poids_unitaire_kg: number
  prix_unitaire: number
}

/** Champs dynamiques d'un transport : proposés par l'analyse, confirmés par l'utilisateur. */
export interface Transport {
  numero_bl: string
  factures: string[]
  commandes: string[]
  lignes: LigneTransport[]
  emballages: EmballageTransport[]
}

export interface Rapprochement {
  proposition: Transport
  controles: Controle[]
  articles_bl: ArticleBL[]
  articles_factures: ArticleFacture[]
}
