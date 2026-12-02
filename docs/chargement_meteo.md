# Chargement de la météo dans la base

Cette étape lit les données météo brutes déposées dans S3 par l'extraction
(voir [Extraction des données](extraction.md)), les nettoie, les contrôle,
puis les charge dans la base PostgreSQL du projet (Neon).
Elle est assurée par le script `src/load_meteo.py`.

## Vue d'ensemble

```mermaid
flowchart LR
    S3[("Bucket S3<br/>data/raw/era5/<br/>167 CSV mensuels")] -->|lecture| N["Nettoyage"]
    N --> C["Contrôles<br/>de qualité"]
    C -->|une seule transaction| DB[("PostgreSQL (Neon)<br/>villes<br/>meteo_journaliere")]
```

## Tables produites

| Table | Une ligne = | Clé primaire | Contenu |
|---|---|---|---|
| `villes` | une ville | `ville_id` | Nom, pays (FR ou CH), latitude et longitude du point où la météo est extraite |
| `meteo_journaliere` | une ville, un jour (UTC) | (`ville_id`, `date_utc`) | Les 10 variables météo journalières |

- `meteo_journaliere.ville_id` est une **clé étrangère** vers `villes` : la base refuse une ligne météo dont la ville n'existe pas.
- Les informations sur la ville (nom, pays, coordonnées) ne sont écrites qu'**une fois**, dans `villes`, au lieu d'être répétées sur chaque ligne météo.
- La signification et l'unité de chaque variable météo sont décrites dans le [dictionnaire des données ERA5](dictionnaire_donnees_era5.md).
- Les colonnes de contrôle `hours_in_day` et `accum_hours` servent au nettoyage, mais ne sont **pas chargées**.
- Noms des tables et des colonnes en français (décision d'équipe du 27.11.2026). La base vérifie elle-même certaines règles :
  humidité entre 0 et 100 %, nuages entre 0 et 1, vent, couche limite, pluie et rayonnement positifs ou nuls, pays FR ou CH.

## Règles de nettoyage

| Règle | Raison |
|---|---|
| On ne garde que les jours complets : `hours_in_day = 24` et `accum_hours = 24` | Le dernier jour disponible d'ERA5 est souvent incomplet : la pluie et le rayonnement y sont sous-estimés |
| On supprime les doublons (même ville, même jour) | Une ligne par ville et par jour, conformément à la clé primaire |
| On écarte les lignes dont une variable météo est manquante | Le modèle a besoin de toutes les variables |
| On ramène dans leurs bornes les petits débordements de calcul (ex. humidité à 100,02 %) | L'humidité est calculée à partir du point de rosée : un arrondi peut la faire dépasser légèrement 100 % |

Le script affiche, pour chaque règle, le nombre de lignes écartées ou corrigées.

## Contrôles avant chargement

Avant d'écrire quoi que ce soit dans la base, le script vérifie que :
- chaque ville a un identifiant unique, et le pays vaut FR ou CH ;
- il n'y a aucun doublon ville/jour, et chaque ligne météo correspond à une ville connue ;
- aucune variable météo n'est manquante ;
- les valeurs sont plausibles : humidité entre 0 et 100 %, nuages entre 0 et 1, variables physiques positives ou nulles, température moyenne entre −50 et +50 °C ;
- chaque ville a une ligne pour **chaque jour** de la période, et toutes les villes couvrent la même période ;
- la table ne **rétrécit** pas : si le nombre de lignes à charger est inférieur à celui déjà en base
  (fichiers manquants dans S3), le chargement est refusé.

Si un contrôle échoue, le script s'arrête avec un message qui indique lequel, **sans rien écrire** dans la base.

## Chargement

Tout le chargement se fait dans **une seule transaction** : soit tout réussit, soit rien n'est modifié.

1. Les tables sont créées si elles n'existent pas encore.
2. `villes` : chaque ville est insérée, ou mise à jour si elle existe déjà (« upsert »).
3. `meteo_journaliere` : la table est **vidée puis entièrement rechargée**.
4. Le script recompte les lignes en base. Si le nombre ne correspond pas, la transaction est annulée.

Grâce à ce fonctionnement, **le script peut être relancé sans risque** : il ne crée jamais de doublons,
et une interruption (coupure réseau, erreur) laisse la base dans son état précédent.

## Mode d'emploi

**Prérequis** : le fichier `.env` contient les accès S3 et l'adresse de la base (`DATABASE_URL`),
et l'environnement Python contient `sqlalchemy` et `psycopg[binary]`.
Le script `python src/check_connexions.py` permet de tout vérifier.

Depuis la racine du repo :

```bash
python src/load_meteo.py --dry-run   # lecture, nettoyage et contrôles, SANS écrire dans la base
python src/load_meteo.py             # nettoyage, contrôles et chargement
```

Il est conseillé de lancer d'abord `--dry-run`, pour vérifier les chiffres affichés.
Le chargement complet prend quelques minutes (envoi d'environ 380 000 lignes).

## Résultat du chargement du 01.12.2026

| Étape | Résultat |
|---|---|
| Lecture | 167 fichiers, 380 700 lignes |
| Jours incomplets écartés | 0 |
| Doublons, valeurs manquantes, corrections | 0 |
| Chargé dans `villes` | 75 villes |
| Chargé dans `meteo_journaliere` | 380 700 lignes, du 01.01.2013 au 24.11.2026 |

## Vérifier le contenu de la base

À lancer dans l'éditeur SQL de Neon :

```sql
-- Nombre de lignes
SELECT COUNT(*) FROM villes;              -- attendu : 75
SELECT COUNT(*) FROM meteo_journaliere;   -- attendu : environ 380 000

-- Période couverte
SELECT MIN(date_utc), MAX(date_utc) FROM meteo_journaliere;

-- Jours manquants par ville (attendu : nb_jours = jours_attendus pour les 75 villes)
SELECT
  ville_id,
  MIN(date_utc) AS debut,
  MAX(date_utc) AS fin,
  COUNT(*) AS nb_jours,
  MAX(date_utc) - MIN(date_utc) + 1 AS jours_attendus
FROM meteo_journaliere
GROUP BY ville_id
ORDER BY nb_jours;

-- Taille occupée par la table météo (données + index)
SELECT pg_size_pretty(pg_total_relation_size('meteo_journaliere'));

-- Exemple : les 5 derniers jours à Genève
SELECT v.nom_ville, w.date_utc, w.temp_c, w.temp_max_c, w.pblh_m, w.precip_mm
FROM meteo_journaliere w
JOIN villes v ON v.ville_id = w.ville_id
WHERE v.ville_id = 6
ORDER BY w.date_utc DESC
LIMIT 5;
```
Résultat de la vérification du 01.12.2026 : les 75 villes couvrent la même période,
du 01.01.2013 au 24.11.2026, sans aucun jour manquant (5 076 jours par ville).
C'est important pour le modèle, qui utilise la météo de la veille : un jour manquant
ferait perdre aussi le jour suivant.

## Mise à jour

Pour intégrer les nouveaux jours publiés par ERA5 :

```bash
python src/extract_meteo.py   # ajoute les nouveaux jours dans S3
python src/load_meteo.py      # recharge la table meteo_journaliere
```

## Limites connues

- **Rechargement complet** : `meteo_journaliere` est entièrement rechargée à chaque lancement, même si seuls quelques jours ont changé.
  C'est simple et sûr pour environ 380 000 lignes, mais deviendrait lent avec un volume beaucoup plus important.
- **Définition des tables** : le script crée `villes` et `meteo_journaliere` si elles n'existent pas (instructions `CREATE TABLE` en tête de `src/load_meteo.py`).
  Si le schéma de la base change, il faut mettre ces instructions à jour.

## Fichiers

| Fichier | Rôle |
|---|---|
| `src/load_meteo.py` | Nettoyage, contrôles et chargement de la météo |
| `src/db_utils.py` | Fonction `connecter_db()` : connexion à la base à partir de `DATABASE_URL`, réutilisable par les autres scripts |
| `src/s3_utils.py` | Fonctions communes pour lire dans S3 |
