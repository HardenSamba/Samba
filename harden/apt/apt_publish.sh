#!/bin/sh
#
# Regenerates the indexes of the HardenSamba Samba APT archive from its pool,
# and signs them:
#
#   sh harden/apt/apt_publish.sh <archive-root> [key-id]
#
# The pool, pool/main/s/samba/*.deb, is the whole state. The packages are built
# for Debian 13 (trixie) only, so trixie is the only suite. Packages of
# Architecture: all are indexed in binary-amd64 too, as Debian's own archive
# does. Without a key the indexes are left unsigned, which apt refuses to use.
#
# Origin and Label are "HardenSamba-Samba", so that an APT pin can select this
# archive alone; samba-adws and samba-powershell are served from the same host.

set -eu

ROOT=${1:?usage: apt_publish.sh <archive-root> [key-id]}
KEY=${2:-}

SUITES='trixie'
COMPONENT=main
ARCHITECTURES='amd64'
ORIGIN=HardenSamba-Samba

cd "$ROOT"
[ -d "pool/$COMPONENT" ] || {
    echo "apt_publish: $ROOT/pool/$COMPONENT does not exist" >&2
    exit 2
}

# Writes one index and its compressed copy; -n keeps the compressed bytes stable.
write_index() {
    mkdir -p "$(dirname "$1")"
    cat > "$1"
    gzip -9nkf "$1"
}

for suite in $SUITES; do
    rm -rf "dists/$suite"
    for architecture in $ARCHITECTURES; do
        apt-ftparchive --arch "$architecture" packages "pool/$COMPONENT" \
            | write_index "dists/$suite/$COMPONENT/binary-$architecture/Packages"
    done
    # Written outside the directory it scans, or it would checksum itself.
    apt-ftparchive \
        -o "APT::FTPArchive::Release::Origin=$ORIGIN" \
        -o "APT::FTPArchive::Release::Label=$ORIGIN" \
        -o "APT::FTPArchive::Release::Suite=$suite" \
        -o "APT::FTPArchive::Release::Codename=$suite" \
        -o "APT::FTPArchive::Release::Architectures=$ARCHITECTURES" \
        -o "APT::FTPArchive::Release::Components=$COMPONENT" \
        -o "APT::FTPArchive::Release::Description=Samba AD with the HardenSamba patches, for Debian 13" \
        release "dists/$suite" > ".release.$suite"
    mv ".release.$suite" "dists/$suite/Release"
    if [ -n "$KEY" ]; then
        gpg --batch --yes --local-user "$KEY" --digest-algo SHA256 --armor --clearsign \
            --output "dists/$suite/InRelease" "dists/$suite/Release"
        gpg --batch --yes --local-user "$KEY" --digest-algo SHA256 --armor --detach-sign \
            --output "dists/$suite/Release.gpg" "dists/$suite/Release"
    fi
    for architecture in $ARCHITECTURES; do
        echo "published $suite/$architecture: $(grep -c '^Package: ' "dists/$suite/$COMPONENT/binary-$architecture/Packages") package(s)"
    done
done
