#!/usr/bin/env bash
# The built website lives on the "site" branch as ONE commit that is replaced on
# every publish, so old copies of the pages never pile up in the repository.
# GitHub Pages serves that branch. main keeps only sources and data.
#
#   bash scripts/site_branch.sh restore            # put the live site into docs/
#   bash scripts/site_branch.sh publish "message"  # prune old social images, replace the site branch
#
# Workflows that call this must share the concurrency group "site" so two
# publishes never overwrite each other.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
cmd="${1:-}"

case "$cmd" in
  restore)
    mkdir -p docs
    if git fetch -q --depth=1 origin site 2>/dev/null; then
      git archive FETCH_HEAD | tar -x -C docs
      echo "Restored docs/ from the site branch ($(git rev-parse --short FETCH_HEAD))"
    else
      echo "No site branch yet; starting from an empty docs/"
    fi
    ;;
  publish)
    msg="${2:-Site update $(date -u '+%F %H:%M')}"
    [ -f docs/index.html ] || { echo "docs/index.html missing; refusing to publish an empty site" >&2; exit 1; }
    [ -f docs/CNAME ] || echo "analystledger.com" > docs/CNAME
    touch docs/.nojekyll
    python3 scripts/prune_social.py
    tmp_index="$(mktemp -u)"
    gitdir="$(git rev-parse --absolute-git-dir)"
    tree="$(cd docs && GIT_DIR="$gitdir" GIT_WORK_TREE=. GIT_INDEX_FILE="$tmp_index" git add -A . && GIT_DIR="$gitdir" GIT_INDEX_FILE="$tmp_index" git write-tree)"
    rm -f "$tmp_index"
    if git fetch -q --depth=1 origin site 2>/dev/null && [ "$(git rev-parse FETCH_HEAD^{tree})" = "$tree" ]; then
      echo "Site unchanged; nothing to publish"
      exit 0
    fi
    commit="$(git -c user.name=analyst-ledger-bot -c user.email=actions@users.noreply.github.com commit-tree "$tree" -m "$msg")"
    git push -q -f origin "$commit:refs/heads/site"
    echo "Published site branch: $msg"
    ;;
  *)
    echo "usage: $0 restore | publish \"message\"" >&2; exit 2 ;;
esac
