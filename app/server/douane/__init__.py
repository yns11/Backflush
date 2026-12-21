"""Module « Gestion Douane » : documents d'exportation d'un transport.

Le module remplace un classeur Excel rempli à la main. À partir du bordereau de
livraison et des factures édités par l'ERP, il produit deux documents :

* la **Packing List** — une page pour la marchandise, une pour les emballages ;
* la **Proforma Invoice** — la valeur en douane des emballages consignés, qui
  voyagent sans facture puisqu'ils reviennent.

Répartition des responsabilités, qui est aussi l'ordre de lecture du paquet :

``parametres``
    Ce qui ne dépend pas du transport : adresses, désignations, poids, codes
    douaniers, gabarit du courriel. Modifiable par le key-user.
``lecture_pdf``
    Ouvre un PDF, en tire la couche texte et une image par page.
``extraction``
    Fait **transcrire** les documents par le modèle de fondation. Le modèle lit,
    il ne calcule pas : aucune somme, aucun rapprochement ne lui est demandé.
``rapprochement``
    Tout le raisonnement, en Python déterministe : regroupement par article,
    sommes, proposition de transport, contrôles de cohérence.
``documents``
    Mise en page des deux PDF.
``courriel``
    Brouillon de message, pièces jointes comprises, ouvrable dans Outlook.
``routes``
    La seule couche qui connaît HTTP.

Le module ne partage avec l'analytique backflush que le socle (``core``) : il
peut évoluer, ou être retiré, sans la toucher.
"""
