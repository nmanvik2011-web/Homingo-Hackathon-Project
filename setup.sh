#!/usr/bin/env bash
# One-command setup for macOS, Linux and GitHub Codespaces.
set -euo pipefail

BIN="$HOME/.local/bin"
mkdir -p "$BIN"
export PATH="$BIN:$PATH"

if ! command -v arduino-cli >/dev/null 2>&1; then
  echo "Installing arduino-cli..."
  curl -fsSL https://raw.githubusercontent.com/arduino/arduino-cli/master/install.sh | BINDIR="$BIN" sh
fi

# Keep arduino-cli on PATH in new terminals (bash and zsh).
LINE='export PATH="$HOME/.local/bin:$PATH"'
for rc in "$HOME/.bashrc" "$HOME/.zshrc"; do
  [ -f "$rc" ] || continue
  grep -qsF '.local/bin' "$rc" || echo "$LINE" >> "$rc"
done
[ -f "$HOME/.bashrc" ] || [ -f "$HOME/.zshrc" ] || echo "$LINE" >> "$HOME/.bashrc"

arduino-cli version
arduino-cli core update-index
arduino-cli core install arduino:avr
arduino-cli lib update-index

if command -v npm >/dev/null 2>&1; then
  (cd sketch_doctor/sim && npm install --no-audit --no-fund --silent) \
    || echo "WARNING: could not install the board simulator package; simulation will be unavailable."
else
  echo "Note: Node.js was not found, so the board simulator is unavailable (everything else works)."
fi

python3 -m pip install -r requirements-dev.txt \
  || python3 -m pip install --user --break-system-packages -r requirements-dev.txt

# A failing test should be loud, but it shouldn't undo the rest of the setup.
if ! python3 -m pytest -q; then
  echo "WARNING: some tests failed. The setup itself is complete; see the output above."
fi

echo
echo "Setup done. Next:"
echo "  export ANTHROPIC_API_KEY=your_key   (skip if it is set as a Codespaces secret)"
echo "  python3 -m sketch_doctor.check"
