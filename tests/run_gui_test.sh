#!/bin/sh
# GUI test with the add-on installed in a throwaway profile. FreeCAD's window opens on your
# screen (on a Wayland desktop Qt ignores Xvfb); the test answers everything itself.
# Usage: tests/run_gui_test.sh [FreeCAD]
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
FC=${1:-freecad}
H=$(mktemp -d)
mkdir -p "$H/.config/FreeCAD" "$H/.local/share/FreeCAD/v26-3/Mod" "$H/.cache"
ln -s "$REPO" "$H/.local/share/FreeCAD/v26-3/Mod/freecad-cam-wcs-dev"
export OUT="$H" CAM_WCS_REPO="$REPO"
status=0
HOME=$H XDG_CONFIG_HOME=$H/.config XDG_DATA_HOME=$H/.local/share XDG_CACHE_HOME=$H/.cache \
    timeout 300 xvfb-run -a -s "-screen 0 1600x1000x24" "$FC" "$REPO/tests/test_gui.py" >"$H/fc.log" 2>&1 || status=$?
cat "$H/gui.log" 2>/dev/null || { echo "no log: FreeCAD did not run the test"; tail -20 "$H/fc.log"; }
echo "screenshots: $H"
grep -q " 0 fail" "$H/gui.log" 2>/dev/null || exit 1
