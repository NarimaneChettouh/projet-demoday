# Pistes : stations, météo et données du modèle

> Document de travail du 27 novembre 2026 : ce sont des **propositions**, pas encore des décisions d'équipe.
> Il s'appuie sur la documentation de l'équipe (`docs/extraction.md`, `docs/dictionnaire_donnees_eea.md`, `docs/dictionnaire_donnees_era5.md`) et sur le travail fait pour `src/filtre_pollution.py` (`docs/filtre_pollution.md`).

---

## 1. Ce que dit la documentation de l'équipe

- **La météo est calculée par ville, pas par station.** `src/extract_meteo.py` produit la météo journalière ERA5 de **75 villes** de France métropolitaine et de Suisse, en **jours UTC**. Depuis le 27/11 (PR #9), `src/load_meteo.py` la charge dans Neon : tables `cities` et `weather_daily` (section 4). ERA5 a une résolution d'environ 25 km : toutes les stations d'une même ville partagent la même météo.
- **Le fichier des stations n'est pas rafraîchi.** `src/extract_metadata.py` dépose sur S3 un enregistrement Zenodo figé (17085064), qui couvre les stations actives entre 2015 et 2023. Une station ouverte depuis n'y figure pas. **18 stations mesurées en sont absentes**, toutes françaises (vérifié le 27/11 en croisant les noms des fichiers E1a et E2a avec le fichier des stations) :
  - **15 dans l'historique vérifié (E1a)** : FR03044, FR18058, FR21041, FR21042, FR23252, FR25500, FR31057, FR31067, FR31069, FR37041, FR37095, FR41073, FR47157, FR50227, FR50232. Ce sont elles que `docs/extraction.md` compte comme « 18 points de mesure sur 1 175 » : une station peut avoir deux points de mesure (NO2 et O3). Même nombre, mais ce ne sont pas les mêmes unités. FR25500 n'a aucun jour valide après nettoyage : elle n'aura aucune ligne dans Neon, et c'est pourquoi une première jointure sur la table journalière n'en trouvait que 14.
  - **3 nouvelles en 2026 (E2a seulement)** : FR35031, FR47131, FR50064, sans doute ouvertes après la période couverte par le fichier Zenodo.

  En pratique, **17 stations auront des lignes dans Neon sans coordonnées**, donc sans ville ni météo : 14 de l'historique et 3 de 2026. Tant que le fichier des stations reste figé, la liste s'allongera à chaque nouvelle station.
- **La météo récente arrive avec retard.** ERA5 est publié avec quelques jours de décalage, et le dernier jour peut être incomplet (`accum_hours` = 23) : `load_meteo.py` écarte déjà ces lignes.
- **Les jours doivent avoir la même définition.** La météo est en jours UTC ; depuis le 27/11, `filtre_pollution.py` calcule lui aussi ses moyennes sur des jours UTC (`docs/filtre_pollution.md`, section 11.1). La jointure `w.date_utc = m.date` compare donc bien les mêmes journées.

---

## 2. Organisation proposée dans Neon

```
mesures_journalieres        stations                         weather_daily + cities
(filtre_pollution.py)       (maj_stations.py, à écrire)      (load_meteo.py, fait)
station_code, polluant,     station_code, latitude,          city_id, date_utc,
date, moyenne, max 8 h…     longitude, city_id…              temp_c, temp_max_c…
        │                     │         │                           │
        └── station_code ─────┘         └── city_id + date ─────────┘
                                     ▼
                     vue SQL « donnees_modele » : tout réuni
```

Les jointures se font **dans Neon**, entre des tables séparées, et pas dans les scripts de traitement :
1. les mesures avec les stations, par `station_code` ;
2. les stations avec la météo, par **ville + date** : chaque station est rattachée une fois pour toutes à une ville de la table `cities` (colonne `city_id` dans la table `stations`), par exemple la plus proche d'après les coordonnées.

Pourquoi des tables séparées plutôt que d'ajouter latitude, longitude et météo à chaque ligne de mesure :
- **Place** : la table des stations ne compte que quelques centaines de lignes. Recopier latitude et longitude sur 3,8 millions de lignes coûterait environ 60 Mo, pour une information qui ne change pas.
- **Mises à jour** : une station corrigée se corrige à un seul endroit.
- **Une mission par script** : `filtre_pollution.py` nettoie la pollution, les autres scripts préparent leurs propres tables.
- **La vue SQL** ne stocke rien : c'est une requête enregistrée, toujours à jour, que le modèle et le dashboard interrogent comme une table.

Point à définir : une **distance maximale** au-delà de laquelle une station, trop loin de toute ville de la liste, n'est pas rattachée, car sa météo serait peu représentative.

---

## 3. Script `maj_stations.py` (à écrire)

- Lit `data/raw/metadata/EEA_stations_meta_table.parquet` sur S3 et garde les colonnes utiles : code de station, pays, coordonnées, type et zone de station (urbaine ou rurale, trafic ou fond), qui sont de bonnes variables pour le modèle.
- Calcule le rattachement de chaque station à la ville la plus proche de la table `cities` (`city_id`). Les coordonnées des 75 villes peuvent être lues directement dans Neon.
- Écrit dans la table `stations` de Neon par **mise à jour par clé** (`INSERT … ON CONFLICT (station_code) DO UPDATE`) : une station nouvelle est ajoutée, une station modifiée est mise à jour, et **aucune station n'est supprimée**. Une station fermée doit rester, car son historique de mesures y fait toujours référence.
- Lancé une fois, puis à chaque nouvelle version du fichier des stations : l'enregistrement Zenodo est figé, il ne change pas d'un jour à l'autre.
- Script séparé, et non ajouté à `filtre_pollution.py` : une mission par script, des tests indépendants, et une panne du fichier des stations n'empêche pas la pollution du jour d'arriver.
- Pour se connecter à Neon : `connecter_db()` de `src/db_utils.py`, comme `filtre_pollution.py` et `load_meteo.py`.

---

## 4. Chargement de la météo dans Neon (fait par Nicolas, PR #9)

`src/load_meteo.py` lit les CSV ERA5 de S3 (`data/raw/era5/`, un fichier par mois), les nettoie et les charge dans deux tables :
- **`cities`** : une ligne par ville (`city_id`, `city_name`, `country_code`, `latitude`, `longitude`), insérée ou mise à jour par clé ;
- **`weather_daily`** : une ligne par ville et par jour UTC, clé `(city_id, date_utc)`, valeurs en `REAL` (`temp_c`, `temp_max_c`, `rh_pct`, `wind_ms`, `gust_ms`, `mslp_hpa`, `pblh_m`, `cloud_fraction`, `precip_mm`, `solar_mj_m2`). La table est vidée puis rechargée en entier à chaque lancement.

Nettoyage : seuls les jours complets sont gardés (`hours_in_day` et `accum_hours` égaux à 24), les doublons et les lignes incomplètes sont écartés, les petits débordements de calcul sont ramenés dans les bornes physiques. Option `--dry-run` pour tout vérifier sans écrire dans la base. Le script renvoie à un fichier `sql/schema.sql` qui n'est pas dans le dépôt (signalé à l'équipe le 27/11).

---

## 5. Vue SQL `donnees_modele` (esquisse)

Une vue qui réunit mesures, stations et météo, que le modèle et le dashboard interrogent directement. Les noms de colonnes de `stations` sont encore à fixer :

```sql
CREATE VIEW donnees_modele AS
SELECT m.station_code, m.code_pays, m.polluant, m.date, m.moyenne,
       m.max_moyenne_glissante_8h,
       s.type_station, s.zone, s.city_id,
       w.temp_c, w.temp_max_c, w.rh_pct, w.wind_ms, w.pblh_m, w.precip_mm, w.solar_mj_m2
FROM mesures_journalieres AS m
JOIN stations AS s ON s.station_code = m.station_code
LEFT JOIN weather_daily AS w ON w.city_id = s.city_id AND w.date_utc = m.date;
```

Le `LEFT JOIN` garde les mesures même quand la météo du jour n'est pas encore arrivée (ERA5 a quelques jours de retard) : la colonne météo est alors vide.

---

## 6. Pistes pour le modèle : les jours précédents

**Ce qu'on compare aux seuils de santé** : les niveaux de l'OMS (2021), pas les normes européennes. Pour l'O3, le maximum journalier de la moyenne sur 8 heures (`max_moyenne_glissante_8h`, niveau OMS 100 µg/m³) ; pour le NO2, la moyenne journalière (25 µg/m³). Détail dans `docs/filtre_pollution.md`, section 4.4.

Il faut donner au modèle les mesures des jours précédents : c'est probablement l'information la plus utile.

- **La pollution a de l'inertie.** Une situation météo qui piège la pollution, comme un anticyclone sans vent, dure souvent plusieurs jours. Le niveau d'hier est donc un très bon indicateur de celui d'aujourd'hui.
- **Les épisodes se construisent sur plusieurs jours.** La pollution s'accumule jour après jour par temps stable. La tendance sur 3 jours (en hausse ou en baisse) dit si on entre dans un épisode ou si on en sort.
- **Le modèle à battre.** Le modèle le plus simple consiste à dire « demain sera comme aujourd'hui ». En soutenance, il faut montrer que notre modèle fait mieux que lui.

Variables à ajouter : la moyenne de la veille (J-1), de l'avant-veille (J-2), la moyenne des 3 ou 7 derniers jours, la météo des jours précédents en plus de celle du jour, et deux variables gratuites : le jour de la semaine (le NO2 baisse le week-end, avec moins de trafic) et la saison (l'O3 monte en été).

Trois pièges à éviter :
1. **N'utiliser que ce qui est connu au moment de la prévision.** Le matin du jour J, le dernier jour complet est J-1. Le modèle ne doit jamais voir la mesure du jour qu'il prédit, sinon il « triche » à l'entraînement et s'effondre en production. Il faut d'abord fixer clairement ce qu'on prédit : aujourd'hui ou demain.
2. **Prendre la vraie veille, pas la ligne précédente.** Si un jour manque (moins de 18 heures valides), la « ligne d'avant » n'est plus la veille. En SQL, on joint donc sur la date :
   ```sql
   LEFT JOIN mesures_journalieres AS veille
     ON veille.station_code = m.station_code
    AND veille.polluant = m.polluant
    AND veille.date = m.date - 1
   ```
   Quand la veille manque, la colonne est vide, et le modèle doit savoir gérer ces valeurs manquantes.
3. **Calculer station par station, polluant par polluant** : la veille du NO2 de Payerne, c'est le NO2 de Payerne du jour précédent, pas celui d'une autre station.

---

## 7. Points à régler en équipe

| Sujet | Remarque |
|---|---|
| Qui écrit `maj_stations.py` | à répartir (la météo est chargée depuis la PR #9) |
| Distance maximale entre une station et sa ville météo | à définir (section 2) |
| Source de métadonnées plus récente que Zenodo, pour les 18 stations sans coordonnées et les suivantes | piste : les métadonnées publiées par l'EEA (code de station, coordonnées, statut actif ou fermé), https://www.eea.europa.eu/data-and-maps/data/aqereporting/emetadata. À vérifier : le fichier est-il à jour et contient-il les stations de 2026 ? |
| `requirements.txt` | vide au 27/11, y compris dans `dev`. `docs/extraction.md` liste `boto3`, `python-dotenv`, `requests`, `pandas`, `earthengine-api`, `sqlalchemy`, `psycopg[binary]` ; `filtre_pollution.py` y ajoute `pyarrow`. Versions à bloquer (`==`) |
| Ce qu'on prédit : le jour même ou le lendemain ; pour l'O3, la moyenne ou le maximum sur 8 heures | à fixer avant de construire les variables des jours précédents (section 6) |
| Noms : la table pollution en anglais, comme `cities` et `weather_daily`, ou en français | question posée le 27/11 |
