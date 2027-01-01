# Navidrome AI Studio (TrueNAS)

Web app autonome qui :
1. **Remplace Beets** : identifie tes fichiers (AcoustID + MusicBrainz), nettoie les tags, télécharge les paroles synchronisées `.lrc` (LRCLIB), range en `Artiste/Album/01 - Titre.ext` et déclenche le scan Navidrome.
2. **Analyse ta bibliothèque** : calcule le BPM et l'énergie de tes 1 000 musiques en local.
3. **Génère des playlists AI DJ** : depuis ton téléphone (PWA), tu tapes une ambiance (*conduite dynamique*, *boîte de nuit*, *fond sonore*) et la playlist apparaît dans **Navidrome / Symfonium** en 3 secondes.

## Installation rapide sur TrueNAS (sans VS Code)

1. Dézippe l'archive sur ton TrueNAS (ex. `/mnt/tank/apps/navidrome-ai-studio`).
2. Copie `.env.example` en `.env` et remplis tes identifiants Navidrome + les chemins de tes dossiers `/inbox` et `/music`.
3. Lance la stack :
   ```bash
   docker compose up -d --build
   ```
4. Ouvre `http://IP_DE_TON_TRUENAS:8085` sur ton PC ou ton téléphone (tu peux faire *« Ajouter à l'écran d'accueil »*).
5. Va dans l'onglet **Bibliothécaire** et clique sur **Scanner & Analyser** une première fois pour indexer tes musiques existantes.
