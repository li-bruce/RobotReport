#!/usr/bin/env bash
# Restore into a new directory, install pinned dependencies, optionally review.
set -euo pipefail
if [[ $# -lt 2 ]]; then
  echo "Usage: bash restore_system.sh BUNDLE.zip NEW_DIRECTORY [--start] [--max-gib N]" >&2
  exit 2
fi
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
bundle="$1"
destination="$2"
shift 2
mode=""
max_gib="100"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --start) mode="--start"; shift ;;
    --max-gib)
      if [[ $# -lt 2 ]]; then echo "--max-gib needs a value" >&2; exit 2; fi
      max_gib="$2"; shift 2 ;;
    *) echo "Unknown option: $1" >&2; exit 2 ;;
  esac
done
python_bin="${PYTHON:-python3}"
"$python_bin" -c 'import sys; assert sys.version_info >= (3,10), "Python 3.10+ is required"'
"$python_bin" "$script_dir/restore_system.py" "$bundle" "$destination" --max-gib "$max_gib"
destination="$(cd -- "$destination" && pwd)"
"$python_bin" -m venv "$destination/application/.venv"
"$destination/application/.venv/bin/python" -m pip install -r "$destination/application/requirements.lock"
if [[ "$mode" == "--start" ]]; then
  exec "$destination/application/.venv/bin/python" "$destination/application/scripts/run_restored.py"
fi
echo "Restored. Review with: $destination/application/.venv/bin/python $destination/application/scripts/run_restored.py"
