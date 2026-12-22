/**
 * Dernière étape de `npm run build` : inscrit l'empreinte des sources à côté
 * de l'interface compilée. Voir `empreinte.mjs` pour le pourquoi.
 */
import { inscrireEmpreinte } from './empreinte.mjs'

console.log(`✓ Empreinte des sources inscrite : ${inscrireEmpreinte().slice(0, 12)}`)
