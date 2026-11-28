# SPDX-License-Identifier: LGPL-2.1-or-later
# CAM WCS: hooks FreeCAD's CAM modules as they are imported, in the GUI and in FreeCADCmd
# alike, and makes operations follow a change of their Job's WCS.

import cam_wcs.hooks

cam_wcs.hooks.install()
