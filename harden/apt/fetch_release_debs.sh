#!/bin/sh
#
# Downloads the packages attached to a published release, and refuses them
# unless they are the ones the release names:
#
#   sh harden/apt/fetch_release_debs.sh <tag> <directory>
#
# The archive serves the bytes the owner tested and published, not a second
# build of the same version: a version with two binaries is a Hash Sum mismatch
# on every client that cached the other. So:
#
# - the tag is vX.Y.Z-hardenN, for Samba X.Y.Z and HardenSamba revision N;
# - the release is published and final (not a draft, not a prerelease);
# - it carries a SHA256SUMS file, whose own sha256 the release notes give on a
#   line of their own, as sha256sum prints it;
# - its .deb files are exactly the ones SHA256SUMS lists, with those sums
#   (matched by sum, since GitHub may rewrite characters of asset names);
# - every one comes from the source package samba, at one single version
#   2:X.Y.Z+dfsg-<debian revision>+hardenN.
#
# It needs gh, logged in or given GH_TOKEN; the repository is $GITHUB_REPOSITORY
# when set, as in the release workflow.

set -eu

REPOSITORY=${GITHUB_REPOSITORY:-HardenSamba/Samba}
TAG=${1:?usage: fetch_release_debs.sh <tag> <directory>}
DEST=${2:?usage: fetch_release_debs.sh <tag> <directory>}

fail() {
    echo "fetch_release_debs: $*" >&2
    exit 1
}

printf '%s\n' "$TAG" | grep -Eqx 'v[0-9]+\.[0-9]+\.[0-9]+-harden[0-9]+' \
    || fail "$TAG is not a release tag of the form vX.Y.Z-hardenN."
UPSTREAM=$(printf '%s' "$TAG" | sed -E 's/^v([0-9.]+)-harden[0-9]+$/\1/')
REVISION=$(printf '%s' "$TAG" | sed -E 's/^v[0-9.]+-harden([0-9]+)$/\1/')

STATE=$(gh release view "$TAG" --repo "$REPOSITORY" --json isDraft,isPrerelease \
    --jq '"draft=\(.isDraft) prerelease=\(.isPrerelease)"') \
    || fail "no release $TAG in $REPOSITORY."
[ "$STATE" = 'draft=false prerelease=false' ] \
    || fail "release $TAG is not a published final release ($STATE)."

ASSETS=$(gh release view "$TAG" --repo "$REPOSITORY" --json assets --jq '.assets[].name')
printf '%s\n' "$ASSETS" | grep -qxF SHA256SUMS || fail "release $TAG carries no SHA256SUMS."
DEBS=$(printf '%s\n' "$ASSETS" | grep '\.deb$' | sort) || true
[ -n "$DEBS" ] || fail "release $TAG carries no .deb."

rm -rf "$DEST"
mkdir -p "$DEST"
gh release download "$TAG" --repo "$REPOSITORY" --pattern '*.deb' --pattern SHA256SUMS --dir "$DEST"
cd "$DEST"

SUM=$(sha256sum SHA256SUMS | cut -d' ' -f1)
gh release view "$TAG" --repo "$REPOSITORY" --json body --jq .body | tr -d '\r' \
    | grep -qxF "$SUM  SHA256SUMS" \
    || fail "the notes of $TAG do not give '$SUM  SHA256SUMS'; the attached file is not the one they describe."

# GitHub may rewrite characters such as ~ in the names of release assets, so
# each package is known by its sum, and gets back its Debian name from its
# control file: <package>_<version without epoch>_<architecture>.deb.
LISTED=$(awk '$2 ~ /\.deb$/' SHA256SUMS | wc -l)
[ "$LISTED" -eq "$(printf '%s\n' "$DEBS" | wc -l)" ] \
    || fail "release $TAG carries $(printf '%s\n' "$DEBS" | wc -l) .deb, SHA256SUMS lists $LISTED."
NAMED=''
for asset in $DEBS; do
    package=$(dpkg-deb --field "$asset" Package)
    version=$(dpkg-deb --field "$asset" Version)
    architecture=$(dpkg-deb --field "$asset" Architecture)
    name="${package}_${version#*:}_${architecture}.deb"
    sum=$(sha256sum "$asset" | cut -d' ' -f1)
    grep -qxF "$sum  $name" SHA256SUMS \
        || fail "$asset ($name) is not in SHA256SUMS with its sum $sum."
    [ "$asset" = "$name" ] || mv -- "$asset" "$name"
    NAMED="$NAMED $name"
done
DEBS=$(printf '%s\n' $NAMED | sort)
[ "$(printf '%s\n' "$DEBS" | uniq -d)" = '' ] || fail "release $TAG carries the same package twice."

VERSIONS=''
for deb in $DEBS; do
    case $deb in
        *-dbgsym_*) fail "$deb: debug symbols are not served." ;;
    esac
    source=$(dpkg-deb --field "$deb" Source)
    # No Source field: the binary package has the source package's name.
    [ -n "$source" ] || source=$(dpkg-deb --field "$deb" Package)
    version=$(dpkg-deb --field "$deb" Version)
    # Source is "samba", or "samba (<version>)" when the binary has its own version.
    case $source in
        samba) ;;
        'samba ('*')') version=${source#samba (}; version=${version%)} ;;
        *) fail "$deb comes from the source package '${source:-?}', not samba." ;;
    esac
    VERSIONS=$(printf '%s\n%s\n' "$VERSIONS" "$version" | sed '/^$/d' | sort -u)
done
[ "$(printf '%s\n' "$VERSIONS" | wc -l)" -eq 1 ] \
    || fail "the packages of $TAG come from several samba versions: $(echo $VERSIONS)."
printf '%s\n' "$VERSIONS" | grep -Eqx "2:$(printf '%s' "$UPSTREAM" | sed 's/\./\\./g')\+dfsg-[0-9A-Za-z.~+]*\+harden$REVISION" \
    || fail "the packages of $TAG are samba $VERSIONS, which is not 2:$UPSTREAM+dfsg-...+harden$REVISION."

echo "$TAG: $(printf '%s\n' "$DEBS" | wc -l) package(s) of samba $VERSIONS, SHA256SUMS $SUM"
