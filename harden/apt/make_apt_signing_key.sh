#!/bin/sh
#
# Sets up the signed APT archive of the HardenSamba Samba builds once. Run by
# the owner of the archive, on a machine where gh is logged in with the
# repository's admin rights, before the first release is published:
#
#   sh harden/apt/make_apt_signing_key.sh
#
# In order, each step skipped when already done:
#   1. the "harden-release" environment: the owner's approval for every job,
#      and only vX.Y.Z-hardenN tags (a published release);
#   2. the gh-pages branch, started with the archive's index page;
#   3. GitHub Pages, serving that branch;
#   4. the signing key, made here and stored only in the environment's secret.
# So a run that stopped halfway is simply run again. Then publish the draft
# release: that starts .github/workflows/harden-apt-release.yml, from the
# workflow at the release's tag, and the run waits for the owner's approval.
#
# A writer of the repository can neither read the key from a workflow of their
# own nor sign a release alone. The private key exists only in a temporary
# directory and in that secret; it is never printed and never kept here.
# Clients trust the public half, which the workflow publishes beside the
# archive, so replacing the key means every client fetches it again: this
# never makes a second key, and stops when it cannot tell whether one exists.

set -eu

REPOSITORY=HardenSamba/Samba
BRANCH=v4-25-test-multi-domains
ENVIRONMENT=harden-release
IDENTITY='HardenSamba Samba archive'
HERE=$(cd "$(dirname "$0")" && pwd)

fail() {
    echo "make_apt_signing_key: $*" >&2
    exit 1
}

# Succeeds when gh answers that $1 does not exist, fails when it does, and stops
# the script on any other answer, so an error is never read as "absent".
absent() {
    if answer=$(gh api "$1" 2>&1); then
        return 1
    fi
    case $answer in
        *'(HTTP 404)'*) return 0 ;;
        *) fail "cannot tell whether $1 exists: $answer" ;;
    esac
}

gh api "repos/$REPOSITORY/contents/.github/workflows/harden-apt-release.yml?ref=$BRANCH" >/dev/null 2>&1 \
    || fail "harden-apt-release.yml is not on the $BRANCH branch of $REPOSITORY yet; push it first."
absent "repos/$REPOSITORY/actions/secrets/APT_SIGNING_KEY" \
    || fail "a repository secret APT_SIGNING_KEY exists, which every writer can read. Remove it first: gh secret delete APT_SIGNING_KEY --repo $REPOSITORY"
LOGIN=$(gh api user --jq .login)
USER_ID=$(gh api user --jq .id)

echo "1. The $ENVIRONMENT environment, approved by $LOGIN"
printf '{"reviewers":[{"type":"User","id":%s}],"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}' \
    "$USER_ID" \
    | gh api -X PUT "repos/$REPOSITORY/environments/$ENVIRONMENT" --input - >/dev/null
POLICIES=$(gh api "repos/$REPOSITORY/environments/$ENVIRONMENT/deployment-branch-policies" \
    --jq '.branch_policies[] | "\(.type):\(.name)"')
for policy in 'tag:v*-harden*'; do
    if ! printf '%s\n' "$POLICIES" | grep -qxF "$policy"; then
        gh api -X POST "repos/$REPOSITORY/environments/$ENVIRONMENT/deployment-branch-policies" \
            -f "name=${policy#*:}" -f "type=${policy%%:*}" >/dev/null
    fi
done
echo "   Untick 'Allow administrators to bypass configured protection rules' once, at"
echo "   https://github.com/$REPOSITORY/settings/environments, so that no admin deploys unapproved."

echo "2. The gh-pages branch"
if ! gh api "repos/$REPOSITORY/branches/gh-pages" >/dev/null 2>&1; then
    START=$(mktemp -d)
    git -C "$START" init -q
    git -C "$START" checkout -q --orphan gh-pages
    cp "$HERE/archive-index.html" "$START/index.html"
    : > "$START/.nojekyll"
    git -C "$START" add index.html .nojekyll
    git -C "$START" -c user.name="$LOGIN" -c user.email="$USER_ID+$LOGIN@users.noreply.github.com" \
        commit -q -m 'Start the APT archive'
    git -C "$START" -c credential.helper= -c 'credential.helper=!gh auth git-credential' \
        push -q "https://github.com/$REPOSITORY.git" gh-pages
    rm -rf "$START"
fi

echo "3. GitHub Pages, from gh-pages"
if ! gh api "repos/$REPOSITORY/pages" >/dev/null 2>&1; then
    gh api -X POST "repos/$REPOSITORY/pages" -f 'source[branch]=gh-pages' -f 'source[path]=/' >/dev/null
fi

echo "4. The signing key"
if absent "repos/$REPOSITORY/environments/$ENVIRONMENT/secrets/APT_SIGNING_KEY"; then
    GNUPGHOME=$(mktemp -d)
    export GNUPGHOME
    trap 'gpgconf --kill all 2>/dev/null || true; rm -rf "$GNUPGHOME"' EXIT
    # A fatal signal does not run the EXIT trap in every shell, and this directory is
    # about to hold an unencrypted private key.
    trap 'exit 1' HUP INT TERM
    chmod 700 "$GNUPGHOME"
    gpg --batch --quiet --passphrase '' --quick-generate-key "$IDENTITY" rsa4096 sign 5y
    gpg --batch --armor --export-secret-keys "$IDENTITY" \
        | gh secret set APT_SIGNING_KEY --repo "$REPOSITORY" --env "$ENVIRONMENT"
    echo "Signing key fingerprint, the one clients will trust:"
    gpg --batch --list-keys --with-colons "$IDENTITY" | awk -F: '/^fpr:/ { print $10; exit }'
else
    echo "   Already stored: kept, since replacing it means every client fetches the new public key."
fi

echo "Done. Now publish the draft release at https://github.com/$REPOSITORY/releases"
echo "and approve the harden-apt-release run that appears at"
echo "  https://github.com/$REPOSITORY/actions/workflows/harden-apt-release.yml"
