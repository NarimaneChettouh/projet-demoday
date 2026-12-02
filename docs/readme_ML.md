# Machine learning : prédire la pollution du jour à partir de la météo

Ce document explique le modèle de machine learning du projet : les données utilisées, les choix faits et leurs raisons, la méthode, les résultats et les limites.

## 1. Objectif

Répondre à la question du projet, « les données météorologiques peuvent-elles avoir un rôle prédictif ? », en **prédisant la pollution d'un jour** pour chaque station de mesure, à partir de la météo.

- **Polluants** : NO₂ (dioxyde d'azote) et O₃ (ozone). Les autres polluants ont été écartés par l'équipe car leurs données étaient incomplètes.
- **Zone** : France métropolitaine et Suisse.
- **Ce qu'on prédit** (colonne `cible`, en µg/m³) : l'indicateur officiel de chaque polluant, celui des seuils santé de l'OMS.
  - **O₃** : `max_moyenne_glissante_8h` de `mesures_journalieres`, le moment le plus pollué de la journée en moyenne sur 8 heures d'affilée. L'ozone se forme au soleil et culmine l'après-midi : c'est ce pic, et non la moyenne du jour (qui inclut la nuit), qui compte pour la santé.
  - **NO₂** : `moyenne` de `mesures_journalieres`, la moyenne du jour.
  - Les deux sont rangées dans une seule colonne `cible` dès la lecture (étape 1), pour que tout le reste du code soit identique pour les deux polluants.
- **Un modèle par polluant** : le NO₂ et l'O₃ ne réagissent pas du tout de la même façon à la météo (voir section 4).

---

## 2. Fichiers et lancement

| Fichier | Rôle |
|---|---|
| `models/Train.ipynb` | Le notebook principal : lecture des données dans Neon, préparation, corrélations, entraînement des modèles bloc par bloc, graphiques, sauvegarde |
| `models/reglage_xgboost.ipynb` | Bonus : teste 7 réglages de XGBoost sur une année de validation (section 7) |

**Prérequis**
- Le fichier `.env` à la racine du projet contient `DATABASE_URL=...` (l'adresse de la base Neon). Elle n'est jamais écrite dans le code.
- Les bibliothèques pour lire Neon (`sqlalchemy`, `psycopg[binary]`, `python-dotenv`) : la première cellule les installe si elles manquent. Il faut aussi `pandas`, `numpy`, `scikit-learn`, `xgboost`, `matplotlib` et `joblib`.

**Lancement**
- Notebooks : ouvrir dans VS Code ou Jupyter, puis lancer les cellules dans l'ordre (Maj + Entrée).
- Durée indicative : quelques minutes pour lire Neon, environ 1 à 3 minutes par modèle XGBoost, 10 à 30 minutes pour le notebook de réglage.

**Sorties**, dans `models/` : `resultats.csv`, `modele_O3.joblib`, `modele_NO2.joblib` et les graphiques `.png`. Le dossier `models/` n'est **pas** exclu de git : les modèles `.joblib` y sont partagés avec l'équipe (l'API `api/api.py` les lit dans ce dossier). Relancer `Train.ipynb` remplace ces fichiers : bien vérifier avant de les committer.

**À savoir avant de committer un notebook** : les sorties (tableaux, graphiques) sont enregistrées *dans* le fichier `.ipynb`. Pour envoyer un notebook propre : Clear All Outputs, puis Ctrl + S.

**Cellules à ne pas relancer seules** dans `Train.ipynb` :
- **6.0 (les outils)** : elle vide le tableau des scores (`resultats = []`) ;
- **étape 4** : la relancer seule est sans risque tant qu'elle commence par le regroupement (`groupby`). En cas de doute, relancer à partir de l'étape 1, dans l'ordre.

---

## 3. Données utilisées

Les données sont lues dans la base Neon de l'équipe (voir [`schema_bdd.md`](schema_bdd.md)). Elles y sont déjà nettoyées : pollution par `src/filtre_pollution.py`, météo par `src/load_meteo.py`. Les colonnes gardent les noms de Neon.

| Table | Ce qu'on en prend |
|---|---|
| `mesures_journalieres` | `station_code`, `code_pays`, `polluant`, `date`, `moyenne` (NO₂), `max_moyenne_glissante_8h` (O₃) |
| `stations` | `type_station`, `zone`, `ville_id` (ville météo la plus proche), `distance_ville_km` |
| `meteo_journaliere` | les 10 variables météo du jour, par `ville_id` et `date_utc` |

**Filtres appliqués, et pourquoi**

| Filtre | Raison |
|---|---|
| Stations à **20 km au plus** de leur ville météo | ERA5 a une résolution d'environ 25 km. Au-delà, la météo de la ville ne représente plus celle de la station |
| Dates **avant le 01.01.2026** (2013 à 2025) | Seules les données **vérifiées** par l'EEA (jeu E1a) servent à apprendre et à évaluer. 2026 est dans Neon mais pas encore vérifiée |
| Stations avec **au moins 365 jours** de mesures pour un polluant | Trop peu de jours pour apprendre quelque chose de fiable |
| Jointure pollution × météo sur la **ville et le jour** | On ne garde que les jours où l'on a les deux. Les deux sont des jours UTC dans Neon |
| Jours O₃ sans `max_moyenne_glissante_8h` | Pas assez d'heures mesurées ce jour-là pour calculer le max sur 8 h : rien à prédire, jour retiré |
| Stations sans métadonnées (14 sur 2013-2025) | Écartées automatiquement par la jointure avec `stations` : on ne peut pas les localiser. 18 stations n'ont pas de métadonnées, mais 17 seulement ont des mesures dans Neon (FR25500 n'en a aucune) et 3 de ces 17 n'ont que des mesures de 2026, déjà exclues par le filtre de date (voir `docs/stations.md`) |

**Valeurs négatives** : de petites valeurs juste sous zéro existent (bruit des appareils quand l'air est très propre). Le script de l'équipe retire les heures trop basses (sous −2 µg/m³ pour le NO₂, −3 pour l'O₃). Les petites négatives restantes sont **gardées telles quelles**, comme décidé par l'équipe : les retirer ou les remplacer par 0 tirerait les moyennes vers le haut. Leur effet sur le modèle est négligeable (environ 0,06 % des lignes, toutes entre 0 et −3,6 µg/m³).

---

## 4. Les variables (ce que le modèle « voit »)

### 4.1 La météo du jour (10 variables)

| Variable | Signification | Lien avec la pollution |
|---|---|---|
| `temp_c`, `temp_max_c` | température moyenne et maximale (°C) | la chaleur accélère la fabrication d'ozone |
| `solar_mj_m2` | rayonnement solaire (MJ/m²) | le soleil fabrique l'ozone |
| `pblh_m` | hauteur de la couche limite (m) | basse = la pollution reste « coincée » près du sol (surtout NO₂) |
| `wind_ms`, `gust_ms` | vent moyen et rafale max (m/s) | le vent disperse la pollution |
| `precip_mm` | pluie (mm) | la pluie « lave » l'air |
| `rh_pct` | humidité (%) | air humide = souvent nuageux, moins d'ozone |
| `cloud_fraction` | nuages (0 à 1) | moins de soleil, moins d'ozone |
| `mslp_hpa` | pression (hPa) | haute pression = anticyclone, air stagnant |

### 4.2 Le calendrier (3 variables tirées de la date)

Une partie de la pollution suit le rythme de nos vies, pas la météo :
- `jour_semaine` (0 = lundi … 6 = dimanche) et `week_end` (1 = samedi ou dimanche) : le trafic, et donc le NO₂, est plus faible le week-end. `week_end` est gardé en plus de `jour_semaine` car il donne directement l'information « jour travaillé ou pas », que la régression linéaire ne peut pas déduire d'un nombre de 0 à 6 ;
- `mois` (1 à 12) : saison (soleil fort en été pour l'ozone, chauffage en hiver pour le NO₂, vacances d'août).

### 4.3 Le type de station (colonnes 0/1)

`type_station` (trafic, fond, industrielle), `zone` (urbaine, périurbaine, rurale…) et `code_pays` sont du texte. Ils sont transformés en colonnes 0/1 (« one-hot »), par exemple `type_station_traffic = 1` pour une station trafic. On ne les code pas en 1, 2, 3, sinon le modèle croirait à un ordre entre les catégories. Une station au bord d'une route a beaucoup plus de NO₂ qu'une station rurale, à météo égale.

### 4.4 La pollution de la veille (`veille`)

La valeur mesurée la veille, pour la même station et le même polluant. Elle donne au modèle un **point de départ** : le niveau habituel de la station, un épisode de pollution en cours, et l'effet de tout ce qu'on ne mesure pas (bouchons, travaux, pollution venue d'ailleurs). La météo sert ensuite à dire si ça monte ou si ça baisse.
- On décale la **date** d'un jour (et non « la ligne du dessus »), pour être sûr que c'est vraiment la veille même s'il manque des jours. Si la veille manque, la case reste vide et la ligne n'est utilisée par aucune version (toutes les versions sont comparées sur les mêmes lignes, voir 5.1).
- Ce n'est pas de la triche : pour prévoir demain, on connaît toujours la pollution mesurée aujourd'hui. Les organismes de prévision (Atmo en France) font pareil.
- Le modèle repart chaque jour de la **vraie** valeur mesurée la veille, pas de sa propre prédiction : ses erreurs ne s'accumulent pas.

### 4.5 La météo de la veille (5 variables `..._veille`)

`temp_max_c_veille`, `wind_ms_veille`, `pblh_m_veille`, `precip_mm_veille`, `solar_mj_m2_veille`. Comparées à la météo du jour, elles indiquent si le temps **change** : le vent se lève, la pluie arrive, la couche limite remonte. Ce sont ces changements qui font monter ou baisser la pollution par rapport à la veille.
- **O₃** : polluant « secondaire », fabriqué par le soleil et la chaleur. Il s'accumule sur plusieurs jours chauds et ensoleillés successifs.
- **NO₂** : polluant « primaire », émis directement (trafic, chauffage). Il s'accumule quand l'air stagne et se disperse vite avec le vent, la pluie ou une couche limite qui remonte.
- Comme pour la pollution, on décale la **date** d'un jour (et non « la ligne du dessus ») : si le jour d'avant manque pour une ville, la case reste vide au lieu de prendre la météo d'un autre jour. C'est aussi ce que fait l'API (« jour − 1 »). Vérifié le 02.12.2026 : aucun jour ne manque dans la météo de Neon.

---

## 5. Méthode

### 5.1 Quatre versions, une variable ajoutée à la fois

| Version | Variables | Question |
|---|---|---|
| v1 | météo du jour | La météo seule explique-t-elle la pollution ? |
| v2 | + calendrier + type de station | Le moment et le lieu aident-ils ? |
| v3 | + pollution de la veille | Partir du niveau d'hier aide-t-il ? |
| v4 | + météo de la veille | Savoir si le temps change aide-t-il ? |

On ajoute **un seul ingrédient à la fois** : si l'erreur baisse entre deux versions, on sait exactement ce qui a fait la différence. Les réglages des modèles restent **identiques** d'une version à l'autre, pour que le gain mesuré vienne des données ajoutées et non du réglage. Toutes les versions (et la référence naïve) sont aussi entraînées et testées **sur les mêmes lignes** : celles où la v4 a toutes ses colonnes. Sans cela, les versions avec la veille perdraient les jours sans mesure la veille, et une partie du gain viendrait du changement de lignes.

### 5.2 Trois « modèles » comparés

| Modèle | Rôle |
|---|---|
| **Référence naïve** | prédit toujours la moyenne d'entraînement, quelle que soit la météo. Tout vrai modèle doit faire mieux |
| **Régression linéaire** | modèle simple (une formule du type « a × température + b × vent + … »), sert de base de comparaison |
| **XGBoost** | modèle à base d'arbres de décision, capable de combiner des conditions (ex. « soleil fort ET vent faible ET été ») |

### 5.3 Séparation entraînement / test dans le temps

- **Entraînement** : 2013 à 2024 ; **test** : 2025, une année que le modèle n'a jamais vue.
- On ne mélange **pas** les jours au hasard : sinon, le modèle verrait la veille et le lendemain d'un jour testé, et son score serait trop optimiste. Séparer dans le temps reproduit l'usage réel (apprendre sur le passé, prédire le futur).
- C'est aussi ce qui permet de vérifier l'absence de **surapprentissage** : un modèle qui aurait appris par cœur s'effondrerait sur 2025. Vérifié : l'erreur sur 2025 est presque la même que sur les années d'entraînement (voir 8.1, « Pas de surapprentissage »).

### 5.4 Les deux mesures de qualité

- **MAE** (erreur absolue moyenne) : de combien le modèle se trompe en moyenne, en µg/m³. **Plus c'est petit, mieux c'est.**
- **R²** : la part des variations de pollution que le modèle explique, de 0 (pas mieux que la référence naïve) à 1 (parfait).

---

## 6. Réglages de XGBoost

Des **valeurs de départ classiques**, choisies pour un apprentissage lent et stable. Elles n'ont pas été cherchées par essais au départ, mais vérifiées ensuite (section 7).

| Réglage | Défaut XGBoost | Nous | Pourquoi |
|---|---|---|---|
| `learning_rate` (le pas) | 0,3 | **0,05** | chaque arbre corrige seulement 5 % de l'erreur : apprentissage prudent et stable |
| `n_estimators` (nombre d'arbres) | 100 | **500** | va avec le petit pas : si chaque arbre corrige peu, il en faut plus |
| `max_depth` (questions par arbre) | 6 | **6** | assez pour combiner plusieurs conditions, sans apprendre par cœur |
| `subsample` (lignes vues par arbre) | 100 % | **80 %** | chaque arbre voit des jours un peu différents : le modèle généralise mieux |
| `colsample_bytree` (colonnes vues par arbre) | 100 % | **80 %** | évite de tout miser sur une seule colonne (par exemple la veille) |
| `random_state` | – | **42** | fixe le hasard : mêmes résultats à chaque lancement |

---

## 7. Vérification des réglages (`reglage_xgboost`)

**Méthode** : on teste 7 réglages sur le modèle final (v4), en changeant **un seul réglage à la fois** : nos réglages, XGBoost par défaut, arbres de profondeur 4 ou 8, pas de 0,1, 1000 arbres, sans hasard (100 % des lignes et colonnes).

**Règle importante** : on apprend sur 2013-2023 et on vérifie sur **2024** (année de « validation »). L'année de test (2025) n'est **jamais** utilisée pour choisir les réglages, sinon on choisirait en « voyant » l'examen final.

**Lecture** : si nos réglages sont parmi les meilleurs, ou à moins de 0,1 µg/m³ du meilleur, ils sont validés. Sur notre test de mise au point (apprentissage 2013, vérification 2014), nos réglages étaient 1ᵉʳˢ pour le NO₂ et 2ᵉˢ pour l'O₃ (à 0,03 µg/m³ du meilleur), et XGBoost par défaut était le moins bon des deux côtés. **Les écarts entre réglages sont minimes : la précision vient surtout des données ajoutées, pas du réglage.**

*Résultat sur Neon (validation 2024) : à compléter après le lancement.*

---

## 8. Résultats

### 8.1 Résultats officiels (Neon, test 2025)

Source : `models/resultats.csv` (lancement du 02.12.2026 sur Neon : apprentissage 2013-2024, test 2025). Toutes les versions et la référence naïve sont testées sur **les mêmes lignes** (une ligne = une station un jour) : 56 624 pour l'O₃ et 80 880 pour le NO₂ (colonne `lignes_test`).

| MAE en µg/m³ (R²) | O₃ | NO₂ |
|---|---|---|
| Référence naïve | 21,06 (0,00) | 10,75 (−0,30) |
| v1 météo, XGBoost | 10,68 (0,74) | 9,38 (−0,05) |
| v2 + calendrier + station, XGBoost | 9,97 (0,77) | 8,22 (0,11) |
| v3 + pollution de la veille, XGBoost | 7,97 (0,85) | 4,19 (0,73) |
| v4 + météo de la veille, XGBoost | **7,69 (0,86)** | **3,47 (0,81)** |

- La régression linéaire fait moins bien que XGBoost à chaque version (v4 : 8,84 pour l'O₃, 4,18 pour le NO₂).
- R² négatif de la référence naïve pour le NO₂ : elle prédit la moyenne 2013-2024, plus haute que les valeurs de 2025 (le NO₂ baisse d'année en année). Elle fait donc moins bien qu'une simple moyenne de 2025.

**Pas de surapprentissage** : on compare l'erreur du modèle final (XGBoost v4) sur les années d'entraînement et sur 2025, une année qu'il n'a jamais vue (graphique `surapprentissage.png`).

| XGBoost v4 | Entraînement (2013-2024) | Test 2025 |
|---|---|---|
| O₃ | MAE 7,51 (R² 0,88) | MAE 7,69 (R² 0,86) |
| NO₂ | MAE 4,16 (R² 0,86) | MAE 3,47 (R² 0,81) |

Les erreurs sont presque identiques : le modèle n'a pas appris les données par cœur, il a appris des règles qui restent valables sur une nouvelle année. Pour le NO₂, l'erreur est même plus basse en 2025, car les valeurs y sont plus basses (baisse du NO₂ d'année en année).

Attention : le premier résultat O₃ obtenu avant (MAE 6,82 µg/m³, R² 0,85) portait sur la **moyenne du jour**, pas sur le max sur 8 h. Il n'est plus comparable.

### 8.2 Test de mise au point (apprentissage 2013, test 2014)

Pour vérifier le code, sur une seule année d'apprentissage. Les résultats officiels (12 ans d'apprentissage) sont meilleurs. Ces chiffres datent d'avant le passage au max sur 8 h : la colonne O₃ porte sur la moyenne du jour.

| MAE en µg/m³, XGBoost | O₃ | NO₂ |
|---|---|---|
| Référence naïve | 18,5 | 13,9 |
| v1 météo | 10,9 | 11,7 |
| v2 + calendrier + station | 10,0 | 8,6 |
| v3 + pollution de la veille | 7,8 | 5,7 |
| v4 + météo de la veille | 7,5 | 5,1 |

### 8.3 Ce qu'on en retient

- **L'erreur baisse à chaque version**, pour les deux polluants. XGBoost fait toujours un peu mieux que la régression linéaire.
- **Modèle final (v4)** : il se trompe en moyenne de 7,7 µg/m³ sur l'O₃ (max sur 8 h) et de 3,5 µg/m³ sur le NO₂, et explique 86 % et 81 % des variations de pollution en 2025.
- **O₃ : la météo seule explique déjà beaucoup** (de 21,1 à 10,7 µg/m³ dès v1, R² 0,74), car l'ozone est fabriqué par le soleil et la chaleur.
- **NO₂ : la météo seule aide peu** (de 10,7 à 9,4, R² proche de 0), car il dépend surtout des activités humaines. Le type de station et le calendrier (v2), puis la veille (v3), font la plus grosse différence.
- **La pollution de la veille est la variable la plus importante** pour les deux polluants (graphique d'importance). Pour le NO₂ suivent le type « trafic », le week-end et le jour de la semaine. Pour l'O₃ suivent le soleil et la couche limite.
- **Message pour le Demoday** : sans la veille, la météo explique déjà une bonne partie de la pollution (réponse à la question du projet). Avec la veille, on obtient un vrai outil de prévision, plus précis.

### 8.4 Graphiques produits (dans `models/`)

| Fichier | Contenu |
|---|---|
| `correlation_avant.png` | matrice de corrélation de la météo du jour avec la pollution |
| `correlation_apres.png` | la même, avec les colonnes calculées (calendrier, veille, météo de la veille) |
| `correlation_avec_pollution.png` | chaque colonne face à la pollution, colonnes de départ en bleu, ajoutées en orange |
| `evolution_precision.png` | l'erreur de v1 à v4, régression linéaire vs XGBoost vs référence naïve (slide « résultats ») |
| `importance.png` | les 10 variables les plus utilisées par XGBoost v4 |
| `reel_vs_predit.png` | pollution mesurée et prédite, jour par jour, sur une station en 2025 |
| `surapprentissage.png` | erreur de XGBoost v4 sur les années d'entraînement et sur 2025 (vérification du surapprentissage) |
| `reglage_xgboost.png` | comparaison des 7 réglages (notebook `reglage_xgboost.ipynb`) |

**Limite des corrélations** : elles ne voient que les liens « en ligne droite », une variable à la fois. Par exemple, `mois` paraît peu lié à l'ozone (qui monte jusqu'en juillet puis redescend), alors que XGBoost s'en sert. La vraie preuve qu'une variable aide, c'est la baisse de l'erreur entre deux versions.

---

## 9. Limites et pistes

| Limite | Explication | Piste |
|---|---|---|
| Météo « observée », pas « prévue » | Le modèle utilise la météo réelle du jour (réanalyse ERA5). Pour prévoir demain en conditions réelles, il faudrait la météo **prévue** | Brancher une API de prévision météo (ex. Open-Meteo Forecast) pour le dashboard |
| Rattachement station → ville | Distance à vol d'oiseau, sans tenir compte du relief | Tester un seuil plus strict (ex. 10 km) |
| Stations rurales peu représentées | Le filtre des 20 km écarte la plupart des stations rurales (19 gardées sur 88 pour l'O₃), là où l'ozone est le plus élevé. Le modèle décrit donc la pollution en ville et autour des villes | Extraire la météo ERA5 directement à la position de chaque station au lieu de la ville la plus proche, pour garder toutes les stations |
| O₃ peu mesuré au bord des routes | Les réseaux mesurent l'ozone surtout dans des stations de fond : près des routes, le NO des voitures le détruit (NO + O₃ → NO₂ + O₂) et la mesure serait artificiellement basse. Après le filtre des 20 km, le modèle O₃ n'a appris que sur 1 station trafic française et 12 suisses | Présenter le modèle O₃ comme un modèle de la pollution de fond ; ne pas l'utiliser pour des stations trafic |
| Stations sans métadonnées | 14 stations écartées faute de coordonnées (sur 18 sans métadonnées, voir `docs/stations.md`) | Autre source de métadonnées EEA |
| Direction du vent | Non disponible dans les données météo actuelles | Ajouter les composantes du vent (u, v) à l'extraction ERA5 |
| Confinements COVID dans l'entraînement | 2020 fait partie des années d'apprentissage. Pendant les confinements, le NO₂ a chuté sans que la météo l'explique, et le modèle n'a pas de variable « confinement ». Effet probablement faible (environ 2 mois sur 12 ans, et la pollution de la veille suit la baisse) ; l'année de test 2025 n'est pas concernée | Réentraîner sans les périodes de confinement et comparer l'erreur |
| NO₂ et O₃ modélisés séparément | Les deux polluants sont liés chimiquement (le NO₂ des villes se forme en partie en consommant de l'ozone), mais chaque modèle ignore l'autre polluant | Ajouter le NO₂ de la veille comme variable du modèle O₃ |
| Seuils santé | Le modèle O₃ prédit le max sur 8 h, le même indicateur que la valeur guide de l'OMS (100 µg/m³), mais on ne mesure pas encore s'il prévoit bien les **dépassements** | Compter les jours au-dessus de 100 µg/m³ bien prévus (ou ratés) en 2025 |
| 2026 non utilisé | Données non vérifiées par l'EEA | Tester le modèle sur 2026 comme « données de production » |
| Corse non couverte | aucune des 75 villes météo n'y est située | Ajouter Ajaccio et Bastia à la liste des villes de l'extraction météo |

---

## 10. Petit glossaire

| Terme | Sens |
|---|---|
| Entraînement / apprentissage | le modèle regarde les données passées (variables + vraie pollution) et apprend le lien entre les deux |
| Test | on donne au modèle des jours qu'il n'a jamais vus, sans la pollution, et on compare ses réponses à la réalité |
| Validation | une année mise de côté pour choisir les réglages, distincte de l'année de test |
| Surapprentissage | le modèle apprend par cœur les jours d'entraînement au lieu de comprendre la logique, et se trompe sur les nouveaux jours |
| One-hot | transformer une catégorie texte en colonnes 0/1 |
| MAE | erreur moyenne en µg/m³ |
| R² | part des variations expliquée, de 0 à 1 |
| Importance des variables | ce que XGBoost a le plus utilisé pour décider |
