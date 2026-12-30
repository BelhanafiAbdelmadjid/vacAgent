# VacAgent

VacAgent trie un répertoire local avec LangGraph et un modèle DeepSeek servi par LM Studio.
Un modèle de vision local peut lire les photos, captures et scans. DeepSeek combine ces
observations avec le texte extrait et le contexte du dossier. Il propose une action et un motif
court. L’engine vérifie les chemins, gère les validations
et effectue les opérations sur disque. **Aucune commande ne supprime définitivement de fichier.**

| Commande | Ce que VacAgent peut faire |
| --- | --- |
| `clean` | Conserver, laisser en place en cas de doute, classer dans un dossier connu ou mettre de côté pour vérification |
| `organize` | Créer des dossiers et classer des éléments à l’intérieur de la racine analysée |

Les deux commandes utilisent `--execution approve` par défaut. Avec `--execution auto`,
les actions valides sont exécutées sans interaction. Commence par un répertoire d’essai.

## Installation

Utilise Python 3.11 ou plus récent, Git et uv sur macOS ou Linux.

```bash
uv tool install git+https://github.com/BelhanafiAbdelmadjid/vacAgent.git
vacagent --version
```

Depuis une copie locale du dépôt, tu peux utiliser `uv tool install .`.
Pour modifier le code ou lancer les tests, suis [le guide de contribution](../CONTRIBUTING.md).

## Configurer les modèles locaux

1. Utilise le serveur local de LM Studio dans l’onglet Developer. VacAgent se connecte
   à son API compatible OpenAI. Il ne lance aucune commande de démarrage ou de chargement.
2. Consulte les identifiants avec `curl -fsS http://127.0.0.1:1234/v1/models`. Si l’authentification
   est activée, ajoute l’en-tête `Authorization: Bearer …` à ta requête.
3. Recopie directement les valeurs `id` lors de l’initialisation. Utilise DeepSeek pour
   les décisions et un modèle multimodal pour les images. Pour un modèle GGUF de vision, vérifie
   que le projecteur visuel correspondant est disponible. Les deux modèles doivent accepter les
   [réponses structurées](https://lmstudio.ai/docs/developer/openai-compat/structured-output).
   Si ton DeepSeek accepte aussi les images, tu peux utiliser le même identifiant pour les deux rôles.

Remplace les deux valeurs par les identifiants de ton serveur. Si tu n’utilises que du texte,
omets `--vision-model` et sa valeur.

```bash
vacagent init --model 'identifiant-texte' --vision-model 'identifiant-vision'
```

Cette commande crée `~/.vacagent/.env` et `~/.vacagent/conf.json` sans écraser un fichier existant.
Pour changer les modèles ensuite, modifie le fichier `.env`. Pour déplacer la configuration,
exporte `VACAGENT_HOME` dans le shell avant l’initialisation. Une ancienne installation éditable
ayant déjà un `.env` près du fichier `pyproject.toml` garde sa configuration locale sauf si cette
variable est définie.

| Variable | Valeur ou rôle |
| --- | --- |
| `LM_STUDIO_BASE_URL` | `http://127.0.0.1:1234/v1` par défaut. Serveur local uniquement, sur `localhost`, `127.0.0.1` ou `[::1]`. |
| `LM_STUDIO_MODEL` | Identifiant obligatoire du DeepSeek chargé. |
| `LM_STUDIO_VISION_MODEL` | Identifiant du modèle multimodal. Si la valeur est vide, la lecture visuelle est désactivée. |
| `LM_STUDIO_MAX_TOKENS` | Budget initial de réponse par appel, de 256 à 16 384 jetons. Par défaut, 2 048. |
| `LM_STUDIO_API_KEY` | Facultative. Vide par défaut. |
| `VACAGENT_REVIEW_DIR` | Nom simple du dossier réservé, par défaut `.vacagent-review`. Le point initial le masque dans Finder. |
| `VACAGENT_CONF` | Chemin absolu du fichier de descriptions. Par défaut, `~/.vacagent/conf.json`. |
| `VACAGENT_RUNS_DIR` | Chemin absolu des exécutions. Par défaut, `~/.vacagent/runs`. |

Les variables du shell priment sur le fichier de configuration. VacAgent ne charge jamais la configuration
depuis le dossier à trier. Il utilise HTTPX sur `POST /v1/chat/completions`, sans proxy,
redirection ni service distant de secours. Le serveur local gère lui-même les modèles en mémoire.

### Si LM Studio interrompt une analyse

- Une réponse signalée comme tronquée (`finish_reason=length`) est écartée. VacAgent peut
  réessayer la même étape une fois avec un budget doublé, soit 4 096 jetons par défaut.
  Certains modèles consomment une partie de ce budget avant de produire le JSON.
- Lors d’une panne temporaire ou d’une interruption de chargement reconnue, VacAgent attend
  2 puis 5 secondes avant une nouvelle tentative. Chaque appel est limité à trois essais au total.
  Une erreur d’accès, un identifiant introuvable ou un contexte insuffisant demandent une correction
  de la configuration. Les réponses invalides ne déclenchent aucun déplacement.
- Sur un même fichier, VacAgent regroupe les lectures visuelles avant les lectures de texte et la
  décision. Si les chargements s’interrompent encore, vérifie dans LM Studio que les modèles sont
  disponibles et qu’une autre application ne change pas de modèle pendant l’analyse.
- Le journal consigne les reprises. Le rapport précise l’étape en échec et le diagnostic disponible,
  sans recopier la réponse brute. En cas d’erreur de l’API, le fichier reste en place.

## Décrire les répertoires connus

Le fichier local `conf.json` est ignoré par Git pour garder tes chemins et descriptions privés.
Le modèle [conf.example.json](../conf.example.json) est vide (`{}`). Renseigne tes **vrais répertoires existants** avec des
chemins absolus ou commençant par `~/`. Par exemple, pour deux dossiers de documents, tu peux écrire

```json
{
  "~/Documents/Administratif": "Contrats, factures et attestations personnelles",
  "~/Documents/Cours": "Notes de cours et travaux pratiques"
}
```

Les descriptions aident à interpréter le contenu. Chaque proposition doit avoir son propre motif.
En `clean`, seules les destinations existantes de cette liste et le dossier réservé sont autorisés.
Les dossiers connus peuvent être externes à la racine sur le même système de fichiers.
Avec `{}`, seuls les déplacements vers le dossier réservé sont possibles en `clean`.
En `clean`, les destinations sont transmises au modèle sous forme d’identifiants temporaires.
En `organize`, seules les descriptions internes à la racine et les chemins relatifs sont transmis.
Les noms et contenus de fichiers, les visuels et les descriptions peuvent comporter des données
personnelles. Consulte [les précautions de confidentialité](../SECURITY.md).

## Lancer un premier essai

Pour vérifier la chaîne complète avec les deux modèles chargés, exécute ce test depuis le projet.

```bash
python -m pytest -q tests/live_lmstudio.py
```

Il fabrique une facture fictive en image nommée `img_042.png`, fournit un dossier de factures
comme destination connue et vérifie que VacAgent le propose. Il refuse ensuite le déplacement.
Il n’ouvre aucun fichier personnel. Un succès sur cet exemple ne garantit pas les autres classements.

Tu peux aussi essayer le tri de texte seul dans un répertoire temporaire.

```bash
essai="$(mktemp -d)"
printf 'Facture fictive de téléphone, janvier 2026.\n' > "$essai/facture.txt"
vacagent organize "$essai" --execution approve
```

Depuis le dossier à traiter, tu peux omettre le chemin. Quand le chemin est fourni,
il doit être absolu. Les quatre combinaisons sont possibles.

```bash
# Lire chaque fichier séparément à tous les niveaux sans déplacer de dossiers entiers
vacagent clean "$HOME/Downloads" --files-only --subdirs --no-root-memory --execution approve

# Dossier courant, validation par défaut
vacagent clean

# Dossier hétérogène, chaque élément de la racine est évalué indépendamment
vacagent clean "$HOME/Downloads" --execution approve --no-root-memory

# Nettoyage automatique limité aux trois premiers niveaux de dossiers
vacagent clean "$essai" --execution auto --subdirs --max-depth 2

# Organisation avec validation, sans limite de profondeur
vacagent organize "$HOME/Documents/À classer" --execution approve --subdirs

# Organisation automatique du premier niveau de contenu
vacagent organize "$essai" --execution auto
```

### Vider Téléchargements avec `clean --must-act`

```bash
vacagent clean "$HOME/Downloads" --must-act --no-root-memory --execution approve --ui
```

Cette commande traite les fichiers et les dossiers à la racine de Téléchargements. Chaque
dossier peut être déplacé en entier, avec tout son contenu. Pour classer les fichiers un par un
dans les sous-dossiers en conservant les dossiers eux-mêmes, ajoute `--files-only --subdirs`.

Avec `--must-act`, VacAgent cherche une destination fiable dans `conf.json`. À défaut,
il propose de déplacer l’élément vers le dossier de vérification `VACAGENT_REVIEW_DIR`
(par défaut `.vacagent-review`, masqué à la racine du dossier traité).
**Aucune suppression définitive.** La règle est réservée à `clean` et vaut à tous les niveaux
parcourus, avec ou sans mémoire.

- Un format inconnu, une image disque `.dmg`, un fichier sans extension, vide, trop volumineux,
  chiffré ou illisible peut être mis de côté sans analyse de contenu. Un format reconnu sous
  une extension inattendue reste analysé normalement. La CLI et le rapport précisent les limites
  de la lecture.
- Les fichiers sensibles et les métadonnées Finder sont aussi proposés à la mise de côté.
  Les protections de lecture restent actives. Les contenus exclus ne sont jamais envoyés au modèle.
- Si l’analyse est partielle ou le classement incertain, la mise de côté est également proposée.
  Si `conf.json` est vide, aucune destination de classement n’est disponible.
- En `approve`, chaque proposition est soumise à validation. Un refus laisse l’élément à sa place.
  En `auto`, les mises de côté s’appliquent sans question, y compris pour les fichiers sensibles.
- Si un nom est déjà pris dans le dossier de vérification, VacAgent propose un nom libre
  comme `outil (2).dmg` avant la validation. Le journal conserve les deux chemins.
- Les éléments déjà bien classés dans une destination configurée ainsi que ces destinations et
  leurs parents restent en place. Les liens symboliques, fichiers spéciaux et artefacts de VacAgent
  restent exclus. Une panne de LM Studio, un refus d’accès ou une modification de la source
  est signalé comme une erreur et bloque le déplacement concerné.

### Suivre l’avancement

Le terminal affiche automatiquement une barre colorée, le pourcentage de l’étape en cours,
le temps écoulé, le chemin relatif, le modèle et l’action précise (image, page, bloc ou décision).
Pour ouvrir aussi la page locale de suivi dans le navigateur, ajoute `--ui`.

```bash
vacagent clean "$essai" --files-only --execution approve --ui
```

La page `rapport.html` s’actualise toutes les deux secondes et devient le rapport définitif
à la fin du traitement. Elle fonctionne sans serveur web ni script. Son chemin est affiché dès
le départ, même sans `--ui`. Les questions d’approbation restent dans le terminal.
Si la sortie est redirigée, le suivi est écrit sous forme de lignes de texte.
La variable d’environnement `NO_COLOR` désactive les couleurs du terminal.

Le décompte initial parcourt les noms et les types dans la profondeur autorisée, sans lire les
fichiers. La barre d’analyse compte les éléments terminés, y compris les éléments ignorés et
les erreurs. Les appels au modèle déjà terminés comptent pour une fraction de l’élément en cours.
Si un dossier est proposé en bloc, ses descendants sont retirés du total. Les compteurs distinguent
les décisions, les éléments ignorés, les erreurs, les reprises et les déplacements effectués.
La validation et l’exécution ont chacune leur propre progression. **100 % indique que l’étape est
terminée.** Vérifie aussi le nombre d’erreurs.

### Parcours et mémoire

La profondeur désigne **le niveau du répertoire dont on examine le contenu**.
La racine est au niveau 0. Dans `racine/A/B/document.txt`, `A` est au niveau 1 et `B` au niveau 2.

| Options | Dossiers dont le contenu peut être examiné dans cet exemple |
| --- | --- |
| Aucune, ou `--subdirs --max-depth 0` | La racine. `A` est vu comme un seul élément. |
| `--subdirs --max-depth 1` | La racine et `A`. `B` est visible, son contenu reste fermé. |
| `--subdirs --max-depth 2` | La racine, `A` et `B`. Le fichier est examiné. |
| `--subdirs` | Tous les niveaux accessibles. |

`--max-depth` exige `--subdirs` et un entier positif ou nul. La profondeur limite la lecture.
Pour un tri **fichier par fichier**, utilise `--files-only`. Les dossiers existants restent en place.
Avec `--subdirs`, les fichiers des niveaux autorisés sont traités individuellement, y compris si
le dossier lui-même semble mal rangé. En `organize`, la création de dossiers reste possible.

Sans `--files-only`, un déplacement de dossier emporte **tout son contenu**, y compris les niveaux non examinés.
Quand la profondeur le permet, le modèle voit un aperçu de 12 noms au plus avant de se prononcer
sur le dossier. Une proposition de déplacement global retire les descendants du reste du plan
pour éviter un double traitement. Même en cas de refus, ils restent pour une exécution ultérieure.

Chaque dossier dispose en RAM d’un échantillon de 24 noms, des six dernières décisions locales et
d’un rôle configuré ou déduit des indices disponibles. Cette mémoire est vidée en fin de dossier.
`--no-root-memory` la désactive uniquement à la racine. En `clean`, le modèle cherche alors une
destination justifiée ou une mise à l’écart. Par défaut, faute d’indices, l’élément est ignoré et son motif reste visible.
Avec `--must-act`, un classement incertain après lecture entraîne une proposition de mise de côté.
Une description définie pour un sous-dossier continue de s’appliquer.

### Validation et protections

- En `clean`, le dossier réservé est créé au démarrage même en `approve`, ou réutilisé s’il existe.
  Sa préparation est journalisée. Pour récupérer un élément, replace-le à son chemin source indiqué
  dans le rapport. VacAgent ne vide jamais ce dossier.
- L’analyse précède les actions. En `approve`, réponds `o` ou `oui` pour accepter, `n` ou Entrée pour
  refuser. Une création de dossier d’organisation et chaque déplacement sont des propositions
  distinctes. Si la création est refusée ou échoue, les déplacements qui en dépendent sont ignorés.
- Les décisions sont appliquées après la dernière réponse. Une fin d’entrée ou Ctrl+C pendant la
  validation annule le plan complet, y compris les propositions déjà acceptées. Si l’exécution a commencé,
  les actions déjà réalisées sont conservées. Il n’y a pas de retour arrière automatique.
- En `auto`, le graphe saute la validation. Les contrôles de chemins s’appliquent dans les deux modes.
  Les liens symboliques et fichiers spéciaux sont ignorés. Les dossiers portant le nom réservé et
  le répertoire des rapports sont exclus du parcours. Garde le même nom réservé entre les exécutions.
- Une collision laisse la source sur place et signale une erreur, sauf si un nom libre a pu être
  proposé lors de la préparation d’une mise de côté avec `--must-act`. Si la destination est
  occupée après la proposition, le déplacement échoue sans changer le nom validé.
  VacAgent revérifie l’identité de la cible et les métadonnées de la source. Il utilise un renommage
  exclusif sur macOS ou Linux. Si le volume ne le permet pas, notamment entre deux systèmes de
  fichiers, le déplacement échoue sans copie ni effacement. Évite de modifier le dossier en parallèle.

## Comment VacAgent examine chaque fichier

| Contenu reconnu | Lecture locale |
| --- | --- |
| Texte UTF-8 ou UTF-16 avec BOM | Lecture intégrale dans la limite indiquée ci-dessous. Au-delà de 4 000 caractères, DeepSeek résume tous les blocs avant de les confronter au contexte. |
| JPEG, HEIC/HEIF, PNG, WebP, AVIF, BMP, GIF ou TIFF fixes | Le modèle de vision reçoit les pixels réorientés et redimensionnés, sans le nom du fichier ni les métadonnées EXIF. Il décrit la scène, le texte et les indices utiles au classement. |
| PDF | VacAgent extrait le texte de toutes les pages. Il rend en image les pages contenant des images ou du contenu sans texte extractible, y compris les scans. L’analyse peut ainsi combiner texte et visuels. |
| DOCX et OpenDocument | Extraction des paragraphes XML et lecture des images intégrées prises en charge. La mise en page complète n’est pas reproduite. |

Le modèle de vision traite un visuel par requête. Chaque résultat est associé à sa page ou à son
numéro d’image. DeepSeek reçoit les observations, le texte court ou les résumés des blocs, le
contexte du dossier et les destinations possibles. Il indique la nature du contenu et justifie son
choix. Pour une facture reçue sous le nom `IMG_042.png`, la proposition peut donc s’appuyer
sur le titre et les mentions de paiement visibles. Le rapport indique le contenu reconnu.
Les mots imprimés dans une image ou un document sont traités comme des données.

Une lecture incomplète ou un classement incertain laisse le fichier en place par défaut.
Avec `clean --must-act`, VacAgent propose alors une mise de côté pour vérification.
Aucun classement de secours par extension n’est appliqué. Un modèle peut toutefois se tromper en se déclarant sûr.
Utilise `approve` pour vérifier les premiers résultats et pour les fichiers sensibles.

### Limites

- Les clés potentielles (`.p8`, `.p12`, `.pfx`, `.pem`, `.key`, `.jks`), captures réseau `.har`,
  fichiers `.env` et certains identifiants SSH sont exclus de la lecture. Le texte extrait est
  également contrôlé pour repérer des clés privées ou des champs d’authentification courants.
  Ce filtrage est partiel, en particulier dans les images. Pour préserver ces fichiers sur place,
  utilise `--files-only` sans `--must-act`.
- Les métadonnées Finder `.DS_Store` et images disque `.dmg` sont signalées sans lecture.
- Au maximum 24 Mio par fichier, 96 000 caractères extraits, 60 pages PDF et 24 visuels par
  fichier. Les documents bureautiques sont limités à 4 Mio de XML et 24 Mio de médias décompressés.
  Un dépassement interrompt l’analyse du fichier. En `clean --must-act`, la mise de côté est proposée.
- Les images sources sont limitées à 52 mégapixels. Les aperçus JPEG ont un grand côté de
  1 800 pixels au plus. Les petits caractères manuscrits, les scènes ambiguës ou les tableaux
  complexes peuvent être mal interprétés. Il n’y a pas de garantie de transcription exacte.
- Les PDF chiffrés, les animations, les images multipages, l’audio, la vidéo et les archives
  génériques ne sont pas interprétés. Les formats illisibles sont signalés dans le rapport.
- Le rendu PDF utilise CoreGraphics sur macOS et PDFium sur Linux. Les aperçus sont calculés
  en RAM. Une exécution peut demander plusieurs inférences par fichier. Les limites de contexte,
  la mémoire disponible et la vitesse dépendent des modèles et des réglages de LM Studio.

## Journal et rapport

Pour chaque exécution, la CLI affiche les chemins de deux fichiers situés dans un dossier unique
sous `~/.vacagent/runs/` par défaut.

- `actions.jsonl` contient les événements horodatés en UTC, le mode, la source, la proposition,
  le motif, la destination, la validation et le résultat réel ou l’erreur.
- `rapport.html` s’ouvre localement dans un navigateur. Les dossiers de l’arborescence d’origine
  sont repliables. Chaque ligne affiche le résultat séparément de la décision proposée.

Le journal et le rapport ne stockent ni les images, ni les extraits, ni les observations intermédiaires,
ni la mémoire locale. Les chemins, les catégories de contenu et les motifs courts peuvent être sensibles. La conservation éventuelle des requêtes dans
LM Studio dépend de sa propre configuration. La CLI renvoie `0` sans erreur,
`1` en cas d’erreur d’exécution, `2` pour des arguments invalides et `130` en cas d’interruption.

## Architecture et tests

Le client `vacagent/cli.py` gère les paramètres et la saisie. `vacagent/terminal.py` utilise Rich pour
afficher les événements de progression fournis par `run(..., on_progress=...)`.
Dans `vacagent/engine/`, `progress.py` calcule l’avancement sans stocker d’extraits.
`graph.py` orchestre la préparation, l’analyse, la validation conditionnelle et l’exécution.
`state.py` définit le state et les propositions. `planner.py` réalise le parcours et le contrôle
des destinations. `model.py` contient les prompts, les schémas Pydantic et le client LM Studio.
Les outils de configuration, lecture et manipulation sont dans `config.py`, `extract.py` et `tools.py`.
`vision.py` prépare les images et `render.py` rend les pages des PDF. Le journal et le rendu
HTML sont séparés dans `journal.py` et `report.py`. Le graphe fonctionne sans checkpointer.

```bash
python -m pytest -q
ruff check vacagent tests scripts
ruff format --check vacagent tests scripts
```

Par défaut, la suite utilise des répertoires temporaires, le graphe réel, des fichiers d’essai et
des décisions ou réponses HTTP simulées. Seul l’essai séparé `tests/live_lmstudio.py` requiert
un serveur et des modèles actifs.
