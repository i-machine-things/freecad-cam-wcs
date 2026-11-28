#!/bin/sh
# Remake the README pictures (docs/images) in FreeCAD 26.3, with CAM WCS and the In-process
# Stock add-on (which carries each setup's stock into the next) installed in a throwaway
# profile. Usage: [SHOW=1] [INPROCESS_STOCK=dir] docs/make_screenshots.sh [FreeCAD]
# Runs under Xvfb, or on your own screen with SHOW=1. Qt runs on X11 (XWayland on a Wayland
# desktop) with its scale factor rounded to 1, so images are pixel for pixel. Needs ffmpeg.
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
FC=${1:-freecad}
IPS=${INPROCESS_STOCK:-$REPO/../freecad-inprocess-stock}
[ -f "$IPS/inprocess_stock/feature.py" ] || { echo "In-process Stock not found at $IPS: set INPROCESS_STOCK"; exit 1; }
H=$(mktemp -d)
mkdir -p "$H/.config/FreeCAD" "$H/.local/share/FreeCAD/v26-3/Mod" "$H/.cache" "$H/frames" "$REPO/docs/images"
ln -s "$REPO" "$H/.local/share/FreeCAD/v26-3/Mod/freecad-cam-wcs-dev"
ln -s "$(cd "$IPS" && pwd)" "$H/.local/share/FreeCAD/v26-3/Mod/freecad-inprocess-stock-dev"
export IMAGES="$REPO/docs/images" FRAMES="$H/frames" CAM_WCS_REPO="$REPO"
export QT_QPA_PLATFORM=xcb QT_SCALE_FACTOR_ROUNDING_POLICY=Round
run() {  # run [xvfb-run ...]: FreeCAD on the throwaway profile, under the given wrapper
    HOME=$H XDG_CONFIG_HOME=$H/.config XDG_DATA_HOME=$H/.local/share XDG_CACHE_HOME=$H/.cache \
        timeout 900 "$@" "$FC" "$REPO/docs/make_screenshots.py" >/dev/null 2>&1
}
status=0
if [ "$SHOW" = 1 ]; then run || status=$?; else run xvfb-run -a -s "-screen 0 1600x1000x24" || status=$?; fi
cat "$IMAGES/make_screenshots.log" 2>/dev/null || echo "no log: FreeCAD did not run the script"
rm -f "$IMAGES/make_screenshots.log"
if [ $status = 0 ]; then
    # a palette made for the whole animation, and only the changed parts of each frame
    ffmpeg -loglevel error -y -framerate 12 -i "$H/frames/gif-%04d.png" \
        -vf "split[a][b];[a]palettegen=max_colors=160:stats_mode=diff[p];[b][p]paletteuse=dither=bayer:bayer_scale=4:diff_mode=rectangle" \
        -loop 0 "$IMAGES/simulator.gif" || status=$?
fi
rm -rf "$H"
ls -l "$IMAGES"
exit $status
