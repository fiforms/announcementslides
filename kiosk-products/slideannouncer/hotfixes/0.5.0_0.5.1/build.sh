#!/bin/bash
# Builds the 0.5.0_0.5.1 hotfix bundle (requires a device at 0.5.0_0.5.0). See
# ../README.md for the convention this directory follows.
#
# load the HDMI capture driver (tc358743) at boot, for LAN Video Sender
#
# No files: script.sh appends `dtoverlay=tc358743` to the boot partition's
# config.txt. Harmless on a device without the board (the driver finds nothing
# and logs it). Requires a reboot after install.
#
# Images are not covered by this: build 0.5.0_0.5.1 and later with the line in
# SLIDE_ANNOUNCER_BOOT_CONFIG_EXTRA (../../README.md, "LAN video sender").
#
# The sender itself is app code and ships through the app updater.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# PRODUCT_ROOT is set by ../build.sh; allow running this script directly too.
export PRODUCT_ROOT="${PRODUCT_ROOT:-$(cd "${HERE}/../.." && pwd)}"
PLATFORM="$(cd "${PRODUCT_ROOT}/../../slideannouncer/image-builder" && pwd)"

REQUIRED_VERSION="0.5.0_0.5.0"
NEW_VERSION="0.5.0_0.5.1"

# make-hotfix-bundle.sh needs the directory to exist even if it only holds
# files created here (git can't track an empty one).
mkdir -p "${HERE}/files"
SCRIPT_ARG=()
[ ! -f "${HERE}/script.sh" ] || SCRIPT_ARG=("${HERE}/script.sh")

"${PLATFORM}/make-hotfix-bundle.sh" "${HERE}/files" "$REQUIRED_VERSION" "$NEW_VERSION" "${SCRIPT_ARG[@]}"
