#!/bin/sh
# Install the HA test package with the dependency versions that HA ships.
# HA applies its package_constraints.txt to every install; without it, uv
# takes the newest release of each indirect dependency, a mix HA doesn't ship.
#
# Usage, from /app in the test container: install.sh [version]
# The version (betas included) defaults to the pin in requirements.txt.
set -eu

version=${1:-$(sed -n 's/^pytest-homeassistant==//p' ci/latest-ha/requirements.txt)}

# The constraints file is inside the homeassistant package, so install that
# alone first. pytest-homeassistant X requires homeassistant X.
uv pip install --no-deps "homeassistant==$version"
ha_dir=$(uv run --no-sync python -c 'from importlib.util import find_spec; print(find_spec("homeassistant").submodule_search_locations[0])')

# Naming homeassistant here too lets uv accept a beta of it.
uv pip install -c "$ha_dir/package_constraints.txt" \
	"homeassistant==$version" "pytest-homeassistant==$version"
