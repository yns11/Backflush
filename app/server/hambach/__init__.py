"""Module « MAF / Hambach » : stock des magasins gérés à Hambach.

Aujourd'hui le stock délesté, rapproché chaque jour entre l'ERP et le relevé du
logisticien ; demain les magasins avancés fournisseurs, par le même modèle (la
donnée est au grain du magasin de bout en bout).

Le paquet ne calcule pas le rapprochement : il est fait dans Unity Catalog par
le job (``src/sql/hambach/``) et publié dans Lakebase. Ici, on agrège, on
filtre, on pagine et on exporte.

* ``modele``  — vocabulaire métier, filtres, indicateurs dérivés ; sans SQL ni HTTP ;
* ``depot``   — lecture de Lakebase ;
* ``export``  — classeurs Excel et CSV ;
* ``routes``  — la seule couche qui connaît HTTP.
"""
