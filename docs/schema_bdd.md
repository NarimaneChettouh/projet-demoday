# Schéma de la base de données

Base PostgreSQL hébergée sur Neon. Elle contient les données **nettoyées et agrégées au jour**.
Les données brutes (horaires pour la pollution) restent dans le bucket S3 (`data/raw/`).

État au 27.11.2026. Noms des tables et des colonnes en français (décision d'équipe du 27.11.2026).

## Diagramme

![Schéma de la base de données](images/schema_bdd.svg)

Le diagramme est généré avec [dbdiagram.io](https://dbdiagram.io) à partir du fichier [`schema_bdd.dbml`](schema_bdd.dbml),
lui-même extrait de la base. Pour le mettre à jour après une modification de la base : modifier le fichier DBML
(ou le régénérer depuis la base), le coller dans dbdiagram, puis réexporter l'image dans `docs/images/`.

Les liens `villes` → `meteo_journaliere` et `villes` → `stations` sont des **clés étrangères** vérifiées par la base.
Le lien `mesures_journalieres` → `stations` est un **lien logique**, non vérifié par la base (voir plus bas).

## Tables

| Table | Une ligne = | Clé primaire | Produite par | Lignes | Taille |
|---|---|---|---|---|---|
| `villes` | une ville de la météo | `ville_id` | `src/load_meteo.py` | 75 | 32 ko |
| `meteo_journaliere` | une ville, un jour (UTC) | (`ville_id`, `date_utc`) | `src/load_meteo.py` | 380 250 (01.01.2013 → 18.11.2026) | 36 Mo |
| `stations` | une station de mesure | `station_code` | `src/maj_stations.py` | 841 | 144 ko |
| `mesures_journalieres` | une station, un polluant, un jour (UTC) | (`station_code`, `polluant`, `date`) | `src/filtre_pollution.py` | 3 809 256 | 352 Mo |

Volumes mesurés le 27.11.2026 (tailles index compris). Total : environ 390 Mo.
L'offre gratuite de Neon limite le stockage par projet (voir la console Neon) : à surveiller avant d'ajouter de grosses tables.
Le chargement quotidien des mesures ajoute de l'ordre de 25 Mo par an.

Détails :
- **`villes`** : les 75 villes de France métropolitaine et de Suisse pour lesquelles la météo est extraite. Voir [Chargement de la météo](chargement_meteo.md).
- **`meteo_journaliere`** : les 10 variables météo journalières. Signification et unités dans le [dictionnaire des données ERA5](dictionnaire_donnees_era5.md).
- **`stations`** : caractéristiques des stations et rattachement à la ville la plus proche, avec la distance. Voir [Table des stations](stations.md).
- **`mesures_journalieres`** : indicateurs journaliers de chaque polluant par station, calculés à partir des mesures horaires valides. Voir [Filtre de la pollution](filtre_pollution.md).
  - `moyenne` : moyenne journalière (au moins 18 heures valides), pour le NO₂ et l'O₃ ;
  - `max_moyenne_glissante_8h` : pour l'O₃ seulement, maximum journalier de la moyenne glissante sur 8 heures, l'indicateur de référence pour l'ozone (au moins 6 heures valides par fenêtre et 18 fenêtres valides par jour). Vide pour le NO₂ ;
  - si une station a plusieurs capteurs pour un même polluant, leurs valeurs sont moyennées.

Tous les jours sont des **jours UTC**, pour la pollution comme pour la météo : les deux se comparent donc sur les mêmes journées.

## Liens entre les tables

| Lien | Colonnes | Vérifié par la base ? |
|---|---|---|
| `meteo_journaliere` → `villes` | `ville_id` | Oui (clé étrangère) |
| `stations` → `villes` | `ville_id` | Oui (clé étrangère) |
| `mesures_journalieres` → `stations` | `station_code` | Non |

Le lien entre les mesures et les stations n'est **pas une clé étrangère**, volontairement : 18 stations ont des mesures
mais pas de métadonnées (absentes du fichier Zenodo, voir [Table des stations](stations.md)). Une clé étrangère obligerait
à écarter leurs mesures dès le chargement. Sans clé étrangère, elles sont conservées, et simplement exclues des jointures
avec les stations et la météo.

Pour mettre une mesure en face de la météo du même jour :

```
mesures_journalieres ──(station_code)──► stations ──(ville_id)──► villes
        │                                    │
        └──────── (date = date_utc) ─────────┴──(ville_id)──► meteo_journaliere
```

## Vue `donnees_modele` (proposition)

Une vue est une requête enregistrée : elle ne stocke rien et reste toujours à jour. Celle-ci réunit mesures, stations et météo,
pour le modèle et le dashboard. Elle n'est pas encore créée dans la base.

```sql
CREATE OR REPLACE VIEW donnees_modele AS
SELECT
    m.station_code, m.code_pays, m.polluant, m.date, m.moyenne, m.max_moyenne_glissante_8h,
    s.type_station, s.zone, s.ville_id, s.distance_ville_km,
    v.nom_ville,
    w.temp_c, w.temp_max_c, w.rh_pct, w.wind_ms, w.gust_ms, w.mslp_hpa,
    w.pblh_m, w.cloud_fraction, w.precip_mm, w.solar_mj_m2
FROM mesures_journalieres AS m
JOIN stations AS s           ON s.station_code = m.station_code
JOIN villes AS v             ON v.ville_id = s.ville_id
LEFT JOIN meteo_journaliere AS w
                             ON w.ville_id = s.ville_id
                            AND w.date_utc = m.date;
```

- Le `JOIN` sur `stations` écarte les mesures des stations sans métadonnées, qu'on ne peut pas localiser.
- Le `LEFT JOIN` sur la météo garde les mesures même quand la météo du jour n'est pas encore disponible (ERA5 a quelques jours de retard) : les colonnes météo sont alors vides.
- La vue garde `distance_ville_km` et `type_station`, pour filtrer à l'usage, par exemple :
  ```sql
  SELECT * FROM donnees_modele
  WHERE distance_ville_km <= 20 AND type_station = 'background';
  ```

## Vérifier la base

```sql
-- Nombre de lignes par table
SELECT 'villes' AS table_, COUNT(*) FROM villes
UNION ALL SELECT 'meteo_journaliere', COUNT(*) FROM meteo_journaliere
UNION ALL SELECT 'stations', COUNT(*) FROM stations
UNION ALL SELECT 'mesures_journalieres', COUNT(*) FROM mesures_journalieres;

-- Place occupée par chaque table (données + index)
SELECT relname AS table_, pg_size_pretty(pg_total_relation_size(relid)) AS taille
FROM pg_catalog.pg_statio_user_tables
ORDER BY pg_total_relation_size(relid) DESC;

-- Mesures dont la station est inconnue (attendu : les 18 stations sans métadonnées)
SELECT DISTINCT m.station_code
FROM mesures_journalieres m
LEFT JOIN stations s ON s.station_code = m.station_code
WHERE s.station_code IS NULL;
```

## Reconstruire la base

Toutes les tables se reconstruisent en deux temps :

1. créer les tables vides en exécutant `sql/schema.sql` (éditeur SQL de Neon, ou `psql "$DATABASE_URL" -f sql/schema.sql`) ;
2. les remplir à partir de S3 avec les scripts du projet, dans cet ordre :

```bash
python src/load_meteo.py        # villes, meteo_journaliere
python src/maj_stations.py      # stations (a besoin de la table villes)
python src/filtre_pollution.py  # mesures_journalieres (en mode "complet" pour tout l'historique)
```

Les scripts créent aussi leurs tables si elles n'existent pas : l'étape 1 est donc facultative, mais elle donne la structure complète d'un coup.

## Points ouverts

| Sujet | Remarque |
|---|---|
| Création de la vue `donnees_modele` | à faire une fois `mesures_journalieres` stabilisée |
| Table des prédictions | à définir avec le modèle (ce qu'on prédit : le jour même ou le lendemain) |

## Points vérifiés

- **Décalage horaire des mesures suisses** (vérifié le 01.12.2026) : le profil horaire moyen du NO₂ des stations de trafic, en hiver et en jours ouvrés, est le même en France et en Suisse dans les fichiers bruts de l'EEA (pic du matin à 8 h, pic du soir vers 17-18 h). Les deux pays suivent donc la même convention horaire, et le décalage d'une heure appliqué par `filtre_pollution.py` vaut pour les deux.

![Profil horaire du NO₂ en France et en Suisse](images/profil_no2_fr_ch.png)