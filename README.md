# Extracteur de production manuscrite

Application locale Streamlit pour lire une photo de fiche de production, vérifier les groupes reconnus et télécharger les corrections en JSON. Les données extraites doivent être comparées à la photo avant validation.

## Préparer et démarrer

Python 3.11 ou plus récent est requis. Dans PowerShell, depuis ce dossier :

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

Ces commandes ne sont nécessaires que si l'environnement et les dépendances ne sont pas déjà installés. Créer un fichier `.env` local à partir de `.env.example` et y renseigner `OPENAI_API_KEY` et, si nécessaire, `OPENAI_MODEL`. Ne pas partager la clé. `.gitignore` prévoit l'exclusion de `.env` et de `.venv` ; vérifier également l'état de votre dépôt avant tout partage.

```powershell
.\.venv\Scripts\python.exe -m streamlit run app.py
```

Ouvrir l'adresse locale affichée dans le terminal. Arrêter le serveur avec `Ctrl+C`.

## Utiliser l'application

1. Importer une photo JPEG ou PNG, ou un PDF d'une seule page, de 20 Mo maximum et contrôler son aperçu. La page PDF est convertie localement en image avant l'extraction ; un PDF protégé, invalide, à plusieurs pages ou dont les dimensions sont trop grandes est refusé.
2. Cliquer sur **Extraire les données**. L'image est alors envoyée à l'API OpenAI ; cette opération peut être facturée.
3. Comparer chaque groupe et chaque quantité avec la photo. Corriger les noms, libellés et quantités dans les tableaux ; ajouter ou supprimer des groupes, catégories ou lignes PERTE si nécessaire.
4. Une quantité illisible non modifiée reste `unreadable`. Pour indiquer une case vide, effacer explicitement la quantité ou sélectionner l'état **Vide**. Le point et la virgule sont des séparateurs décimaux : `3.674` et `3,674` valent tous deux 3,674. Saisir les milliers sans séparateur, par exemple `3674`.
5. Pour chaque produit à calculer, cliquer sur **Calculer** après avoir vérifié les données. Le NET est TOTAL moins PERTE et le résultat d'une catégorie est sa quantité divisée par le NET. Le pourcentage est le résultat affiché multiplié par 100. Après le NET, le total additionne les pourcentages affichés ; il est marqué partiel si une catégorie est inconnue. Une PERTE négative ou un NET nul ou négatif bloque le calcul ; une catégorie illisible reste sans résultat.
6. Vérifier les avertissements, puis cliquer sur **Valider les corrections**. Télécharger ensuite le JSON ou le CSV validé. Toute modification ultérieure nécessite une nouvelle validation ; modifier un produit invalide aussi son calcul, qui doit être relancé.

Le résultat et les corrections restent en mémoire de session ; une fermeture ou un redémarrage peut les faire perdre. Un changement de photo efface le brouillon précédent. La section JSON technique montre l'extraction avant corrections, tandis que le téléchargement contient le brouillon validé.

À la création du brouillon, les groupes dont les deux cellules de quantité TOTAL et PERTE portent chacune un tiret isolé sont masqués et exclus des exports. Les cases vides, les valeurs illisibles sans tiret et les pertes absentes ne sont pas considérées comme des tirets. Le bouton **Restaurer les groupes masqués** permet de les vérifier et de les réintégrer. La règle dépend de la reconnaissance des tirets par l'IA. Les groupes ajoutés ou modifiés manuellement restent accessibles pour correction.

## Préparer une photo inclinée et masquer LOCAL

Cette préparation est facultative, locale et sans OCR. Elle ne sépare pas les tableaux et ne réécrit pas les nombres. OpenCV analyse les contours et les lignes ; les couleurs originales de la photo sont conservées hors des masques. Installer les dépendances mises à jour puis redémarrer Streamlit si le module OpenCV vient d'être ajouté.

1. Importer la feuille entière et ouvrir **Préparer la photo : redressement et colonnes LOCAL**.
2. Cocher **Activer la préparation avant extraction**. Le redressement propose les coins de la feuille ou de l'enveloppe des grilles détectées. Par défaut, seul l'intérieur du cadre orange est conservé et redressé en rectangle. Inclure l'en-tête et toutes les lignes du tableau souhaité, notamment la dernière ligne.
3. Dans **Vérifier ou ajuster les quatre coins**, déplacer les poignées orange à la souris. L'ordre est haut gauche, haut droit, bas droit, bas gauche. Sélectionner uniquement le tableau droit prépare uniquement ce tableau : les zones LOCAL sont ensuite proposées sur cette image recadrée. L'option **Conserver aussi l'extérieur du cadre orange** rétablit explicitement la photo complète redressée, dont les bords peuvent rester inclinés. Le redressement peut aussi être désactivé.
4. Vérifier les zones LOCAL proposées. La détection utilise la géométrie d'une grille libellé/U.M/LOCAL/QUANTITÉ : elle ne lit pas les titres des colonnes et peut se tromper sur une autre disposition. Cliquer dans une zone rouge pour la sélectionner et glisser son intérieur pour la déplacer. Tirer ses poignées pour la redimensionner. **Ajouter une zone** permet d'en tracer une nouvelle ; **Supprimer la zone sélectionnée** retire celle qui est active. Les boutons de zoom permettent un réglage plus précis. Une absence de proposition n'est pas interprétée comme une colonne trouvée : tracer la zone ou désactiver le masquage. Régler d'abord les coins et le recadrage, car une modification de géométrie remet les propositions LOCAL à jour.
5. Contrôler les zones rouges et l'image préparée. Seuls les pixels des zones choisies sont blanchis, en conservant autant que possible les longues lignes de grille. Vérifier qu'aucune quantité n'a été recouverte et qu'aucune inscription LOCAL utile à exclure ne reste visible.
6. Cocher **J'ai vérifié l'image préparée : toutes les quantités sont visibles**, puis cliquer sur **Extraire les données**. Seul ce clic lance l'appel API, avec exactement l'image finale affichée, recadrée et masquée, en PNG. Les guides colorés ne sont pas envoyés.

Modifier les coins, les masques ou le mode de préparation invalide les résultats précédents et exige une nouvelle vérification de l'aperçu. Décocher la préparation rétablit l'envoi du document original préparé selon le parcours habituel. Le modèle et le prompt restent les mêmes pour permettre une comparaison contrôlée.

La préparation géométrique a été vérifiée sur une photo réelle, sans appel à l'IA. Cela ne valide pas la qualité d'extraction : comparer un nouvel essai avec les sept valeurs FILET DE BOEUF confirmées par l'utilisateur. L'agrandissement ou le redressement ne recrée pas les détails perdus au moment de la prise de vue.

L'éditeur à la souris utilise les composants natifs de Streamlit 1.67 ou plus récent et les fichiers locaux [image_editor.py](./image_editor.py), [image_editor.js](./ui/image_editor.js) et [image_editor.css](./ui/image_editor.css). Aucun service externe ni installation npm n'est nécessaire. Ces fichiers et le dossier `ui` doivent accompagner l'application lors d'une future mise à jour du déploiement.

Le CSV utilise le séparateur point-virgule et l'encodage UTF-8 avec signature pour faciliter son ouverture dans Excel. Il contient les colonnes **Type**, **Libellé**, **Quantité**, **Résultat** et **Pourcentage**. Les catégories inconnues n'ont pas de résultat ; le CSV ne conserve pas les statuts ni les avertissements. Si aucun produit n'est présent, il ne contient que ses en-têtes. Le JSON conserve les données détaillées et ajoute à chaque produit `calculation` : `null` si aucun calcul n'est disponible, sinon un objet contenant `brut`, `ratios_categories` et `pourcentages_categories` dans l'ordre des catégories. Dans le JSON, les nombres ne conservent pas forcément les zéros finaux de l'affichage.

## Tests locaux

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Ces tests utilisent des données fictives et des réponses API simulées : ils ne mesurent pas la qualité de reconnaissance visuelle.

## Limites connues

- Une photo réelle à deux tableaux a été essayée pendant le développement. Un essai a lu « POULE » au lieu de « POULPE » ; les résultats peuvent varier d'un appel à l'autre. Une vérification humaine est nécessaire.
- Le contrôle local écarte les groupes dont le libellé de début reconnu ne contient pas `TOTAL` suivi d'un texte, et ajoute un avertissement. Si le modèle lit mal `TOTAL`, un groupe valable peut être écarté. Seul son libellé est conservé dans l'avertissement ; il faut alors le reconstituer manuellement.
- L'unité est enregistrée au niveau du groupe, pas de chaque ligne. Les unités distinctes des catégories ne sont donc pas représentées individuellement dans le contrat actuel.
- Les avertissements initiaux sont conservés jusqu'à ce que l'utilisateur les marque comme résolus. Une valeur encore illisible est signalée lors de la validation.
- La reconnaissance de groupes incomplets, d'un nouveau TOTAL avant une PERTE et les performances sur 3 à 5 photos représentatives restent à vérifier sur un corpus réel. Aucun taux de précision n'est garanti.
- Les téléchargements ont été vérifiés automatiquement en mémoire ; leur enregistrement et leur relecture dans le navigateur restent à confirmer par un essai utilisateur. La lecture d'un scan PDF réel reste à évaluer.
- Les calculs ne tiennent pas compte des unités, selon la règle demandée. Les résultats dépendent des données corrigées par l'utilisateur.
