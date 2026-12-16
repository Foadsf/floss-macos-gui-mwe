#!/bin/bash
# Mirror this commit to the public GitHub repo; on a v* tag also publish a GitHub release
# with the files of the macos-release artifact.
#   bash ci/publish_github.sh <release-dir>
# Needs GH_TOKEN (a GitHub token with contents:write on $GITHUB_REPO) and GITHUB_REPO.
set -euo pipefail
REL="$1"

if [ -z "${GH_TOKEN:-}" ] || [[ "$GH_TOKEN" == '$('* ]]; then
  echo "##[warning]GITHUB_MIRROR_TOKEN is not set on this pipeline: GitHub mirror and release skipped."
  exit 0
fi

remote="https://x-access-token:${GH_TOKEN}@github.com/${GITHUB_REPO}.git"
ref="${BUILD_SOURCEBRANCH}"

if [ "$ref" = refs/heads/main ]; then
  git push --quiet "$remote" "HEAD:refs/heads/main"
  echo "mirrored $(git rev-parse --short HEAD) to github.com/${GITHUB_REPO} main"
fi

if [[ "$ref" == refs/tags/v* ]]; then
  tag="${ref#refs/tags/}"
  git push --quiet "$remote" "refs/tags/${tag}"
  if gh release view "$tag" --repo "$GITHUB_REPO" >/dev/null 2>&1; then
    echo "##[warning]github.com/${GITHUB_REPO} already has release ${tag}: left untouched (a release is never replaced)."
    exit 0
  fi
  notes="Built by Azure Pipelines run ${BUILD_BUILDNUMBER} on Linux and Windows agents only; \
both hosts produced bit-identical files. No Mac, no Xcode, no Apple SDK.

Ad-hoc signed: on first open, use System Settings → Privacy & Security → Open Anyway. \
Verify downloads with \`shasum -a 256 -c SHA256SUMS\`."
  gh release create "$tag" "$REL"/* --repo "$GITHUB_REPO" --title "$tag" --notes "$notes" --verify-tag
  echo "released ${tag} on github.com/${GITHUB_REPO}"
fi
