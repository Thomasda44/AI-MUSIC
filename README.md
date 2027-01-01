# Navidrome AI Studio v4 (TrueNAS + Symfonium)

- **Synchro Navidrome corrigée (3 niveaux)** : correspondance par chemin exact, puis par nom de fichier, puis par Artiste + Titre (résout les playlists à 3–5 pistes et l'envoi AI DJ).
- **Téléchargement automatique des paroles manquantes (`.lrc`)** : tourne tout seul en arrière-plan (démarrage + toutes les 24h) avec double recherche LRCLIB (`/api/get` + `/api/search`) et permissions SMB `666`, plus un bouton manuel avec barre de progression.
- **Moteur d'apprentissage 24h/24** : détection de skips via `getNowPlaying`, anti-fatigue, contexte horaire, boule de neige artiste/genre, bannissement 1★ Symfonium, playlists auto (25 titres garantis) avec courbe d'énergie + roue de Camelot.
- **Bibliothécaire zéro-clic** : watchdog SMB, saut des fichiers déjà tagués, pochettes HD, ReplayGain, audit qualité/doublons et Wrapped.
