# CAM WCS roadmap

What CAM WCS does today is in the [README](README.md). These are the next steps, most
wanted first.

## Done

- **Assign toolpaths to planes, as in Mastercam.** The Job editor's Workplan tab shows each
  operation's plane and work offset, puts several operations on a plane at once, sets a
  plane's work offset, makes a plane the WCS (B0, on the job's G54), and makes index planes
  turned about the WCS's X (A axis) or Y (B axis), each on a work offset of its own. The
  machine's rotation strategy decides the index: not declared, the work offset holds the
  rotary's position (`G0 G55 B0.000`); DWO, the post programs it (`G0 G55 B-90.000`).

## Simulate an indexed job in one run

FreeCAD's CAM Simulator cuts one way only, so an indexed job is shown one index position at a
time, each from the job's stock. Carry each position's result into the next (the In-process
Stock add-on can compute it) and play them one after the other, the stock turning between
them.

## Show the WCS on the part

Mastercam draws the WCS gnomon where program zero is. FreeCAD's Job draws its origin axes
at the document's origin, which in a job with a WCS is not program zero. Draw the WCS's
axes on the part instead, while the job is shown or edited.

## Catch set-up problems before posting

Today a job set up wrong (an operation tilted to the WCS on a 3-axis machine, a second
vise's plane with no Fixture) is refused when it is posted. Report the same in CAM's
Sanity Check, and offer the next free Fixture where one is missing (Mastercam's automatic
work offset numbering).

## Planes from the tree

Set the plane of operations selected in the model tree too, not only on the Workplan tab.

## The older CAM Simulator

FreeCAD's legacy simulator (CAM > Simulator, cutting in the document's 3D view) still cuts
straight down the document's Z, so a flipped job is simulated wrong in it. Show a job with
a WCS as it sits on the machine there too, or say that it can't.

## Upstream

FreeCAD's own CAM roadmap lists "Set Work Origin" and a "Multi-Setup Workflow" as missing.
Once FreeCAD 26.3 is released, propose this to FreeCAD itself, where it would not need
hooks into CAM's internals. FreeCAD 26.3's solver for a single rotary axis accepts a half turn
as the same position (see the README); that is worth a FreeCAD issue of its own. So is the
hidden work plane: CAM's createWorkplane never shows the coordinate system it makes, whose
view starts hidden (Part's own coordinate system command shows it), so every new work plane
is hidden until the user finds it in the tree.
