#!/bin/sh
#
# Builds the Debian 13 (trixie) packages of a HardenSamba release:
#
#   sh harden/apt/build_debs.sh <samba-git-dir> <base-ref> <debian-version> <harden-revision> <output-dir>
#
# for example, as root in a Debian trixie chroot or container:
#
#   sh harden/apt/build_debs.sh /src/Samba origin/v4-25-test 2:4.25.3+dfsg-1~bpo13+1 1 /out
#
# The packaging is Debian's own, the samba source package <debian-version> of
# trixie-backports (or trixie), fetched and verified by apt. The commits of
# HEAD in <samba-git-dir> that are not in <base-ref> become
# debian/patches/harden/, after Debian's patches, and the version becomes
# <debian-version>+harden<harden-revision>. <base-ref> must be the Samba
# release that <debian-version> packages, or a commit that only changes
# VERSION on top of it (as the vX-Y-test branches do right after a release):
# the script checks it against the tag samba-<X.Y.Z>, which must be in
# <samba-git-dir> (git fetch https://github.com/samba-team/samba.git tag samba-X.Y.Z).
#
# The built-in ngtcp2 is used (build profile pkg.samba.builtin-ngtcp2), so the
# packages depend on nothing from trixie-backports. The test suite is not run
# by the package build (Debian does not run it either); run Samba's selftest
# on the branch instead.
#
# <output-dir> receives the .deb files (no -dbgsym), the source package
# (.dsc, .debian.tar.xz, .orig.tar.xz), the .buildinfo and .changes, and
# SHA256SUMS over all of them.

set -eu

SRC=${1:?usage: build_debs.sh <samba-git-dir> <base-ref> <debian-version> <harden-revision> <output-dir>}
BASE=${2:?missing base-ref}
DEBVERSION=${3:?missing debian-version}
REVISION=${4:?missing harden-revision}
OUT=${5:?missing output-dir}
JOBS=${JOBS:-$(nproc)}

VERSION="$DEBVERSION+harden$REVISION"
UPSTREAM=$(printf '%s' "$DEBVERSION" | sed -E 's/^[0-9]+://; s/-[^-]+$//')    # 4.25.3+dfsg
SAMBA_TAG="samba-${UPSTREAM%%+*}"                                            # samba-4.25.3
SOURCES=/etc/apt/sources.list.d/harden-build-src.sources

git -C "$SRC" rev-parse -q --verify "refs/tags/$SAMBA_TAG" >/dev/null || {
    echo "build_debs: no tag $SAMBA_TAG in $SRC; fetch it from samba-team/samba" >&2
    exit 1
}
git -C "$SRC" diff --quiet "$SAMBA_TAG" "$BASE" -- . ':!VERSION' || {
    echo "build_debs: $BASE differs from $SAMBA_TAG in more than VERSION;" >&2
    echo "  its other commits would be neither in Debian's tarball nor in the patches" >&2
    exit 1
}

WORK=$(mktemp -d)
trap 'rm -rf "$WORK" "$SOURCES"' EXIT

echo "== Debian's samba $DEBVERSION, verified by apt"
cat > "$SOURCES" <<EOF
Types: deb deb-src
URIs: http://deb.debian.org/debian
Suites: trixie trixie-backports
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
apt-get update -qq
(cd "$WORK" && apt-get source --download-only "samba=$DEBVERSION")
dpkg-source -x "$WORK"/samba_*.dsc "$WORK/samba-$UPSTREAM" >/dev/null
TREE="$WORK/samba-$UPSTREAM"

echo "== The HardenSamba commits on top of $BASE"
mkdir -p "$TREE/debian/patches/harden"
git -C "$SRC" format-patch -q --no-signature -o "$TREE/debian/patches/harden" "$BASE..HEAD"
COUNT=$(ls "$TREE/debian/patches/harden" | wc -l)
[ "$COUNT" -gt 0 ] || { echo "build_debs: no commit on top of $BASE" >&2; exit 1; }
(cd "$TREE/debian/patches/harden" && ls) | sed 's#^#harden/#' >> "$TREE/debian/patches/series"
COMMIT=$(git -C "$SRC" rev-parse HEAD)

# Files the HardenSamba commits add, which Debian's packaging does not list
# (dh_missing stops the build on a file installed nowhere).
add_to_package() {
    grep -qxF "$2" "$TREE/debian/$1.install" || echo "$2" >> "$TREE/debian/$1.install"
}
add_to_package samba-dsdb-modules 'usr/lib/${DEB_HOST_MULTIARCH}/samba/ldb/onelevel_order.so'

echo "== Version $VERSION"
{
    printf 'samba (%s) trixie; urgency=medium\n\n' "$VERSION"
    printf '  * HardenSamba build of Samba for Debian 13 (trixie), from the Debian\n'
    printf '    packaging %s.\n' "$DEBVERSION"
    printf '  * debian/patches/harden/: the %s commits of https://github.com/HardenSamba/Samba\n' "$COUNT"
    printf '    on top of %s, up to %s.\n' "$BASE" "$COMMIT"
    printf '  * Built with the built-in ngtcp2 (pkg.samba.builtin-ngtcp2).\n\n'
    printf ' -- HardenSamba <hardensamba@users.noreply.github.com>  %s\n\n' "$(date -R)"
    cat "$TREE/debian/changelog"
} > "$TREE/debian/changelog.new"
mv "$TREE/debian/changelog.new" "$TREE/debian/changelog"

echo "== Build dependencies"
(cd "$TREE" && DEB_BUILD_PROFILES=pkg.samba.builtin-ngtcp2 apt-get build-dep -y -qq ./)

echo "== Build, $JOBS jobs"
(cd "$TREE" && DEB_BUILD_PROFILES=pkg.samba.builtin-ngtcp2 \
    DEB_BUILD_OPTIONS="nocheck parallel=$JOBS" dpkg-buildpackage -us -uc -F)

# Only this build's files: apt-get source also left Debian's own .dsc and
# .debian.tar.xz in $WORK, and an earlier build must not end up in SHA256SUMS.
case $OUT in
    /|/*/..|..|.) echo "build_debs: refusing to empty '$OUT'" >&2; exit 1 ;;
esac
rm -rf "$OUT"
mkdir -p "$OUT"
for f in "$WORK"/*; do
    case $f in
        *-dbgsym_*) ;;
        *.orig.tar.xz) cp "$f" "$OUT/" ;;
        *+harden"$REVISION"[_.]*)
            case $f in
                *.deb|*.dsc|*.debian.tar.xz|*.buildinfo|*.changes) cp "$f" "$OUT/" ;;
            esac ;;
    esac
done
(cd "$OUT" && rm -f SHA256SUMS && sha256sum -- *.deb *.dsc *.tar.xz *.buildinfo *.changes > SHA256SUMS)
echo "== $(ls "$OUT"/*.deb | wc -l) packages in $OUT"
