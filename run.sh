#!/usr/bin/env bash
# Mac / Linux launcher:  ./run.sh   (add --offline to skip the internet)
cd "$(dirname "$0")"
exec python3 app.py "$@"
