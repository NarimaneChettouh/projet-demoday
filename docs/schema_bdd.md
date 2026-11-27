# Schéma de la base de données

Base PostgreSQL hébergée sur Neon. Elle contient les données **nettoyées et agrégées au jour**.
Les données brutes (horaires pour la pollution) restent dans le bucket S3 (`data/raw/`).

État au 27.11.2026. Noms des tables et des colonnes en français (décision d'équipe du 27.11.2026).

## Diagramme

```mermaid
erDiagram
    villes ||--o{ meteo_journaliere : "météo du jour"
    villes ||--o{ stations : "ville la plus proche"
    stations ||..o{ mesures_journalieres : "station_code (lien non contraint)"

    villes {
        smallint ville_id PK
        text nom_ville
        char code_pays "FR ou CH"
        double latitude
        double longitude
    }
    meteo_journaliere {
        smallint ville_id PK, FK
        date date_utc PK
        real temp_c
        real temp_max_c
        real rh_pct
        real wind_ms
        real gust_ms
        real mslp_hpa
        real pblh_m
        real cloud_fraction
        real precip_mm
        real solar_mj_m2
    }
    stations {
        text station_code PK "ex. FR01016"
        char code_pays
        text type_station "background, traffic, industrial"
        text zone "urban, suburban, rural..."
        double latitude
        double longitude
        smallint ville_id FK
        real distance_ville_km
    }
    mesures_journalieres {
        text station_code PK
        text polluant PK "NO2 ou O3"
        date date PK
        text code_pays
        double moyenne "µg/m³"
    }
```

Trait plein : clé étrangère vérifiée par la base. Trait pointillé : lien logique, non vérifié par la base (voir plus bas).

## Tables

| Table | Une ligne = | Clé primaire | Produite par | Volume |
|---|---|---|---|---|
| `villes` | une ville de la météo | `ville_id` | `src/load_meteo.py` | 75 |
| `meteo_journaliere` | une ville, un jour (UTC) | (`ville_id`, `date_utc`) | `src/load_meteo.py` | 380 250 (01.01.2013 → 18.11.2026) |
| `stations` | une station de mesure | `station_code` | `src/maj_stations.py` | 841 |
| `mesures_journalieres` | une station, un polluant, un jour (UTC) | (`station_code`, `polluant`, `date`) | `src/filtre_pollution.py` | à compléter |

Détails :
- **`villes`** : les 75 villes de France métropolitaine et de Suisse pour lesquelles la météo est extraite. Voir [Chargement de la météo](chargement_meteo.md).
- **`meteo_journaliere`** : les 10 variables météo journalières. Signification et unités dans le [dictionnaire des données ERA5](dictionnaire_donnees_era5.md).
- **`stations`** : caractéristiques des stations et rattachement à la ville la plus proche, avec la distance. Voir [Table des stations](stations.md).
- **`mesures_journalieres`** : moyenne journalière de chaque polluant par station, calculée à partir des mesures horaires valides (au moins 18 heures). Si une station a plusieurs capteurs pour un même polluant, leurs valeurs sont moyennées. Voir [Filtre de la pollution](filtre_pollution.md).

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
    m.station_code, m.code_pays, m.polluant, m.date, m.moyenne,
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

Toutes les tables se reconstruisent à partir de S3 avec les scripts du projet, dans cet ordre :

```bash
python src/load_meteo.py        # villes, meteo_journaliere
python src/maj_stations.py      # stations (a besoin de la table villes)
python src/filtre_pollution.py  # mesures_journalieres (en mode "complet" pour tout l'historique)
```

## Points ouverts

| Sujet | Remarque |
|---|---|
| Indicateur de l'ozone | `moyenne` est aujourd'hui une moyenne journalière pour les deux polluants. Pour l'O₃, l'indicateur de référence est le maximum journalier de la moyenne glissante sur 8 heures : modification en cours dans `filtre_pollution.py` |
| Distance maximale station → ville | 20 km proposés, à appliquer dans les requêtes |
| Types de station retenus pour le modèle | toutes, ou seulement les stations de fond |
| Décalage horaire des mesures suisses | `filtre_pollution.py` retire 1 h à toutes les mesures ; à vérifier sur une station suisse |
| Création de la vue `donnees_modele` | à faire une fois `mesures_journalieres` stabilisée |
| Table des prédictions | à définir avec le modèle (ce qu'on prédit : le jour même ou le lendemain) |
