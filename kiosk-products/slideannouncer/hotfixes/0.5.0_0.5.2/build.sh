#!/bin/bash
# Builds the 0.5.0_0.5.2 hotfix bundle (requires a device at 0.5.0_0.5.1). See
# ../README.md for the convention this directory follows.
#
# interrupt a stream or background cast with the remote (Home, Back, Escape, Menu)
#
# File (under files/, copied onto the device's root):
#   usr/local/sbin/slide-announcer-airshow   the kiosk session wrapper: runs
#     AirShow with quit keys, and brings the slideshow back when one is pressed
#     (docs/AIRSHOW.md, "Interrupting with the remote")
#
# Requires a reboot after install (the wrapper is the running kiosk session).
# The Menu's "Return to Stream" ships in app 0.5.4 through the app updater; with
# an older app the stream only comes back by itself, after 5 minutes.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# PRODUCT_ROOT is set by ../build.sh; allow running this script directly too.
export PRODUCT_ROOT="${PRODUCT_ROOT:-$(cd "${HERE}/../.." && pwd)}"
PLATFORM="$(cd "${PRODUCT_ROOT}/../../slideannouncer/image-builder" && pwd)"

REQUIRED_VERSION="0.5.0_0.5.1"
NEW_VERSION="0.5.0_0.5.2"

# make-hotfix-bundle.sh needs the directory to exist even if it only holds
# files created here (git can't track an empty one).
mkdir -p "${HERE}/files"
SCRIPT_ARG=()
[ ! -f "${HERE}/script.sh" ] || SCRIPT_ARG=("${HERE}/script.sh")

"${PLATFORM}/make-hotfix-bundle.sh" "${HERE}/files" "$REQUIRED_VERSION" "$NEW_VERSION" "${SCRIPT_ARG[@]}"
