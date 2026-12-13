# Paquets Debian et dépôt APT de HardenSamba-Samba

Ce répertoire construit et publie les paquets Debian 13 (trixie, amd64) de
Samba avec les patches HardenSamba de cette branche. Les paquets portent les
mêmes noms que ceux de Debian (`samba`, `samba-ad-dc`, `python3-samba`,
`winbind`…) avec une version supérieure, `…+hardenN` : sur un contrôleur
Debian, `apt full-upgrade` remplace les paquets Samba de Debian par ceux-ci.

| Fichier | Rôle |
|---|---|
| [`build_debs.sh`](build_debs.sh) | construit les paquets à partir de l'empaquetage Debian |
| [`make_apt_signing_key.sh`](make_apt_signing_key.sh) | prépare le dépôt APT une fois (environnement, gh-pages, Pages, clé) |
| [`fetch_release_debs.sh`](fetch_release_debs.sh) | télécharge et contrôle les paquets d'une release publiée |
| [`apt_publish.sh`](apt_publish.sh) | régénère et signe les index du dépôt |
| [`archive-index.html`](archive-index.html) | page d'accueil du dépôt sur GitHub Pages |
| [`../../.github/workflows/harden-apt-release.yml`](../../.github/workflows/harden-apt-release.yml) | publie une release dans le dépôt |

## 1. Installer depuis le dépôt APT

```bash
sudo apt install ca-certificates curl
curl -fsSLo /tmp/hardensamba-samba.gpg https://hardensamba.github.io/Samba/hardensamba-samba.gpg \
  && sudo install -m 0644 /tmp/hardensamba-samba.gpg /usr/share/keyrings/hardensamba-samba.gpg
echo "deb [signed-by=/usr/share/keyrings/hardensamba-samba.gpg] https://hardensamba.github.io/Samba trixie main" \
  | sudo tee /etc/apt/sources.list.d/hardensamba-samba.list
printf 'Package: *\nPin: release o=HardenSamba-Samba\nPin-Priority: 990\n' \
  | sudo tee /etc/apt/preferences.d/hardensamba-samba
sudo apt update
sudo apt full-upgrade
```

- **Contrôleur déjà installé :** `apt full-upgrade` met à jour tous les paquets Samba.
- **Machine neuve :** `sudo apt install samba-ad-dc`.
- **Fichier de préférences :** il garde ces paquets même si `trixie-backports` est activé et propose un Samba plus récent. Les mises à jour de sécurité de trixie (4.22.x) ont une version inférieure et ne les remplacent pas.
- **Sauvegarde :** sauvegardez le contrôleur avant la mise à jour (`samba-tool domain backup offline`).

Les fonctions HardenSamba sont désactivées par défaut. Elles s'activent dans
`smb.conf` (`harden:*`, `adws:advertise`) : voir [README-fr.md](../../README-fr.md).

La clé qui signe le dépôt est « HardenSamba Samba archive » (RSA 4096, expire
le 12/12/2031), d'empreinte :

```
0C8166E9AB160BACFB3E5C631E38E9930D8CBCE5
```

`gpg --show-keys /usr/share/keyrings/hardensamba-samba.gpg` affiche l'empreinte
de la clé téléchargée : elle doit être celle-ci. `apt download <paquet>` récupère
un paquet dont la somme `sha256` se retrouve dans le fichier `SHA256SUMS` de la
release.

## 2. Construire les paquets

L'empaquetage est celui de Debian : le paquet source `samba` de
`trixie-backports`, téléchargé et vérifié par apt. Les commits de la branche
qui ne sont pas dans `v4-25-test` deviennent `debian/patches/harden/`. Ils
s'appliquent après les patches de Debian. La version devient
`<version Debian>+harden<N>`.

Il faut une racine Debian trixie (chroot ou conteneur), en root :

```bash
sh harden/apt/build_debs.sh /chemin/vers/Samba origin/v4-25-test 2:4.25.3+dfsg-1~bpo13+1 1 /sortie
```

- **ngtcp2 :** la bibliothèque est celle intégrée à Samba (profil `pkg.samba.builtin-ngtcp2`). Celle de trixie est trop ancienne, et les paquets ne dépendent ainsi de rien dans `trixie-backports`.
- **Tests :** la construction ne lance pas la suite de tests, pas plus que Debian. Lancez le selftest de Samba sur la branche (`make test TESTS=...`).
- **Contenu de `/sortie` :** les `.deb` (sans `-dbgsym`), le paquet source et un fichier `SHA256SUMS`.

## 3. Publier une release

1. **Le tag** `vX.Y.Z-hardenN` (par exemple `v4.25.3-harden1`) sur le commit construit, poussé.
2. **Une release brouillon** sur ce tag. Elle porte les fichiers de `/sortie` et des notes qui contiennent, sur une ligne à part, la ligne que `sha256sum` affiche pour `SHA256SUMS` :

   ```bash
   (cd /sortie && sha256sum SHA256SUMS)     # à recopier telle quelle dans les notes
   gh release create v4.25.3-harden1 --draft --verify-tag --notes-file notes.md /sortie/*
   ```

3. **La première fois seulement**, le propriétaire vérifie que GitHub Actions est activé sur le fork (il est désactivé par défaut sur un fork, onglet Actions), puis lance `sh harden/apt/make_apt_signing_key.sh`. Le script :
   - crée l'environnement `harden-release`, que seul le propriétaire approuve et qui n'accepte que les tags `v*-harden*` ;
   - crée la branche `gh-pages` ;
   - active GitHub Pages ;
   - crée la clé de signature. Elle n'est conservée que dans le secret de l'environnement.

   Il faut ensuite décocher une fois « Allow administrators to bypass » dans les réglages de l'environnement.
4. **Le propriétaire publie la release** et approuve l'exécution `harden-apt-release` qui apparaît dans l'onglet Actions.

Le workflow s'exécute depuis le tag de la release. La branche par défaut du fork, `master`, ne le contient pas, donc on ne peut pas le lancer à la main : une exécution en échec se relance depuis l'onglet Actions. Il :
- refuse la release si les `.deb` ne sont pas exactement ceux de `SHA256SUMS`, si cette somme n'est pas dans les notes, ou si les paquets ne viennent pas tous du même `samba 2:X.Y.Z+dfsg-…+hardenN` ;
- les ajoute à `pool/main/s/samba/` sur `gh-pages`, et refuse de remplacer un fichier déjà publié par d'autres octets ;
- signe les index de la suite `trixie`, vérifie la signature avec la seule clé publique, puis pousse la branche.
