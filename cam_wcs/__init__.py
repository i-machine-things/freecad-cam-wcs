# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAM WCS: Mastercam-style work coordinate systems for FreeCAD 26.3 CAM.

A Job's WCS is one of its own work planes (CAM > Work Plane). The part never moves:

- the WCS's +Z is the machine's Z and its origin is program zero;
- an operation on the WCS, or on a work plane parallel to it, posts as plain 3-axis code
  from its own plane's origin (a plane other than the WCS needs its own Fixture);
- a work plane tilted relative to the WCS needs rotary axes, positioned from the WCS;
- the CAM Simulator shows the job as it sits on the machine.

A Job without a WCS is posted exactly as FreeCAD posts it.
"""

import os

ICON = os.path.join(os.path.dirname(__file__), "resources", "CamWcs.svg")
