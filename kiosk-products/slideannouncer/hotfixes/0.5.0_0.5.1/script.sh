#!/bin/bash
# Runs on-device (see make-hotfix-bundle.sh and hotfixes/README.md). Adds the
# HDMI capture board's driver to the boot partition's config.txt, leaving every
# existing line as it is. Safe to run twice.
set -euo pipefail

LINE="dtoverlay=tc358743"
BOOTFW="/boot/firmware"

slide-announcer-bootfw-remount rw
trap 'slide-announcer-bootfw-remount ro' EXIT

# tryboot.txt too: after an OS update it is copied over config.txt, which would
# drop a line that only config.txt had.
for f in "$BOOTFW/config.txt" "$BOOTFW/tryboot.txt"; do
	if [ ! -f "$f" ]; then
		[ "$f" = "$BOOTFW/tryboot.txt" ] && continue
		echo "hotfix: $f is missing" >&2
		exit 1
	fi
	# The overlay itself, with or without parameters (not tc358743-audio).
	if grep -Eq "^${LINE}(,|[[:space:]]*\$)" "$f"; then
		continue
	fi
	# Build the new file beside the old one and rename it into place, so a
	# power cut can't leave a half-written config.txt. [all] ends any
	# model-specific section the file happens to finish in.
	{
		cat "$f"
		[ -z "$(tail -c1 "$f")" ] || echo
		printf '[all]\n%s\n' "$LINE"
	} > "$f.new"
	sync "$f.new"
	mv "$f.new" "$f"
done
sync
