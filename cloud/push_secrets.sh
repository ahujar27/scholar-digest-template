#!/usr/bin/env bash
# Upload the dedicated account's sign-ins to this repo's GitHub secrets.
# Values are piped straight into `gh secret set`, so they are never printed.
# Run from the project folder after:  python scholar_digest.py --setup
#                                     notebooklm login --master-token --account DIGEST_ACCOUNT@gmail.com
# (Windows: run it in Git Bash.)
set -euo pipefail
cd "$(dirname "$0")/.."

die() { echo "error: $*" >&2; exit 1; }
command -v gh >/dev/null || die "GitHub CLI not found. Install it from https://cli.github.com and run 'gh auth login'."
gh repo view >/dev/null 2>&1 || die "This folder isn't linked to a GitHub repo yet (see CLOUD.md step 0)."
[ "$(gh repo view --json visibility -q .visibility)" = "PRIVATE" ] || die "This repo isn't private. Make a private copy first (CLOUD.md step 0)."
[ "$(gh repo view --json isTemplate -q .isTemplate)" = "false" ] || die "This is the shared template. Make your own private copy first (CLOUD.md step 0)."

PROFILE_DIR="${NOTEBOOKLM_HOME:-$HOME/.notebooklm}/profiles/${NOTEBOOKLM_PROFILE:-default}"
[ -f token.json ] || die "token.json missing. Run: python scholar_digest.py --setup (sign in as the DIGEST account)"
[ -f "$PROFILE_DIR/master_token.json" ] || die "No NotebookLM master token in $PROFILE_DIR. Run: notebooklm login --master-token --account DIGEST_ACCOUNT@gmail.com"

files=()
for f in master_token.json storage_state.json context.json; do
  [ -f "$PROFILE_DIR/$f" ] && files+=("$f")
done

gh secret set GOOGLE_TOKEN_JSON < token.json
tar czf - -C "$PROFILE_DIR" "${files[@]}" | base64 | tr -d '\n' | gh secret set NOTEBOOKLM_PROFILE_B64

echo "Secrets uploaded to $(gh repo view --json nameWithOwner -q .nameWithOwner): GOOGLE_TOKEN_JSON, NOTEBOOKLM_PROFILE_B64 (${files[*]})"
