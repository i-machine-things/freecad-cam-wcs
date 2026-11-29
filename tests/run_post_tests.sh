#!/bin/sh
# Run every post-processor FreeCAD 26.3 ships on jobs with and without a WCS, against FreeCAD 26.3, with the add-on installed in a throwaway
# profile (so its Init.py hooks CAM as it does for a user).
# Usage: tests/run_post_tests.sh [FreeCADCmd]   (default: freecad-cmd on PATH)
set -e
REPO=$(cd "$(dirname "$0")/.." && pwd)
FC=${1:-freecad-cmd}
H=$(mktemp -d)
mkdir -p "$H/.config/FreeCAD" "$H/.local/share/FreeCAD/v26-3/Mod" "$H/.cache"
ln -s "$REPO" "$H/.local/share/FreeCAD/v26-3/Mod/freecad-cam-wcs-dev"
export CAM_WCS_REPO="$REPO" OUT="$H"
echo "profile: $H"
status=0
# from the profile, where the posts that write a file of their own (the DXF one writes "-") write it;
# a FreeCADCmd given by a relative path is made absolute first
case $FC in */*) FC=$(cd "$(dirname "$FC")" && pwd)/$(basename "$FC") ;; esac
cd "$H"
HOME=$H XDG_CONFIG_HOME=$H/.config XDG_DATA_HOME=$H/.local/share XDG_CACHE_HOME=$H/.cache \
    timeout 1800 "$FC" "$REPO/tests/test_posts.py" </dev/null >"$H/test.log" 2>&1 || status=$?
grep -E '^(FAIL|NOTE)|pass, |Traceback' "$H/test.log" || cat "$H/test.log"
echo "output of every post: $H"
# a run that stops early prints no summary: that is a failure too
grep -qE '^[0-9]+ pass, 0 fail$' "$H/test.log" || { [ $status = 0 ] && status=1; }
exit $status
