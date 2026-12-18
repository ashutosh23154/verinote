#!/bin/sh
# Install the public-safety pre-commit hook for this clone.
set -e
cd "$(git rev-parse --show-toplevel)"
cp scripts/hooks/pre-commit .git/hooks/pre-commit
chmod +x .git/hooks/pre-commit
echo "pre-commit hook installed"
