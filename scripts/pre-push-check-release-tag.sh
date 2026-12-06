#!/bin/bash
# Native git pre-push hook: check every release tag (refs/tags/v*) being pushed
# with tools/release_guard.py --verify-tag, however the tag was made. A pushed
# tag can't be deleted (tag ruleset); a refused one is still local: git tag -d.
#
# Installed by `make install` as a config hook (hook.release-tag-guard.*), not
# through pre-commit: pre-commit's pre-push stage checks only the first ref of
# a push and skips refs whose commits the remote already has, which is every
# release tag (it sits on a merged commit), so it never sees them.
#
# Reads stdin lines: local_ref local_sha remote_ref remote_sha. Skipped:
# deletions, tags the remote already has at the same object (so
# `git push --tags` doesn't re-check old tags), and non-tag refs.

set -euo pipefail

Z40=0000000000000000000000000000000000000000
status=0

while read -r local_ref local_sha remote_ref remote_sha; do
  case "$remote_ref" in
    refs/tags/v*) ;;
    *) continue ;;
  esac
  if [ "$local_sha" = "$Z40" ] || [ "$local_sha" = "$remote_sha" ]; then
    continue
  fi
  if [ "$local_ref" != "$remote_ref" ]; then
    echo "ERROR: push release tags under their own name ($local_ref -> $remote_ref)." >&2
    status=1
    continue
  fi
  uv run --no-sync python tools/release_guard.py --verify-tag "${remote_ref#refs/tags/}" < /dev/null || status=1
done

exit "$status"
