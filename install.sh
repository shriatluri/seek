#!/bin/sh
# Install seek, or update it, and add its skills to the coding agents on this machine.
#
#   curl -fsSL https://raw.githubusercontent.com/shriatluri/seek/main/install.sh | sh
#   curl -fsSL .../install.sh | sh -s -- codex          only for one agent
#   curl -fsSL .../install.sh | sh -s -- --dir FOLDER   for an agent seek does not know
#
# It needs git and Python 3.9+, asks for no password, and writes to three places: ~/.seek (or
# SEEK_DIR), the agents' skills folders, and the link ~/.local/bin/seek. Running it again
# updates the code; your profile and data are not in git and are left alone.
set -eu

say() { printf '%s\n' "$*" >&2; }
die() { say "seek: $*"; exit 1; }

# The checkout behind a `seek` command that is already installed, if there is one.
existing() {
  for found in "$(command -v seek 2>/dev/null || true)" "$HOME/.local/bin/seek"; do
    [ -n "$found" ] && [ -e "$found" ] || continue
    root="$("$python" -c 'import os, sys; print(os.path.dirname(os.path.dirname(os.path.realpath(sys.argv[1]))))' "$found")"
    if [ -f "$root/seek/cli.py" ] && [ -x "$root/bin/seek" ]; then printf '%s\n' "$root"; return; fi
  done
}

update() {
  if [ "$(git -C "$1" symbolic-ref --short -q HEAD || true)" != "$branch" ] || [ -n "$(git -C "$1" status --porcelain)" ]; then
    say "seek: $1 has local work, so its code was left as it is"
  elif git -C "$1" pull --quiet --ff-only origin "$branch"; then
    say "seek: updated $1"
  else
    say "seek: could not update $1; carrying on with the version there"
  fi
}

main() {
  repo="${SEEK_REPO:-https://github.com/shriatluri/seek.git}"
  branch="${SEEK_BRANCH:-main}"
  python="${SEEK_PYTHON:-python3}"
  git --version >/dev/null 2>&1 || die "git is needed first: https://git-scm.com/downloads"
  "$python" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null ||
    die "Python 3.9 or newer is needed first: https://www.python.org/downloads/"

  dir="${SEEK_DIR:-$(existing)}"
  dir="${dir:-$HOME/.seek}"
  if [ -e "$dir/.git" ] && [ -f "$dir/seek/cli.py" ]; then
    update "$dir"
  elif [ -e "$dir" ] && [ -n "$(ls -A "$dir")" ]; then
    die "$dir exists and is not seek. Choose another folder: SEEK_DIR=/some/folder"
  else
    say "seek: downloading to $dir"
    git clone --quiet --branch "$branch" "$repo" "$dir"
    chmod 700 "$dir"      # your profile will live here
  fi
  "$dir/bin/seek" install "$@"
}

main "$@"      # last, so a download cut short runs nothing
