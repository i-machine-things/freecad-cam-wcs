# CAM WCS roadmap

What CAM WCS does today is in the [README](README.md). These are the next steps, most
wanted first.

## Assign toolpaths to planes, as in Mastercam

Every operation already has FreeCAD's own **Work Plane** field: it is the operation's tool
plane. CAM WCS reads it, but it can only be set one operation at a time, in that
operation's editor. In Mastercam you pick toolpaths in the Toolpaths Manager and change
their planes together, and the manager shows each toolpath's WCS and tool plane beside it.

- Pick several operations (in the tree, or on the Job editor's Workplan tab) and set their
  work plane in one step: the job's WCS, or any of its work planes.
- Show each operation's work plane beside it on the Workplan tab, with the ones on the WCS
  marked, so a job's setups can be read at a glance.

## Show the WCS on the part

Mastercam draws the WCS gnomon where program zero is. FreeCAD's Job draws its origin axes
at the document's origin, which in a job with a WCS is not program zero. Draw the WCS's
axes on the part instead, while the job is shown or edited.

## Catch set-up problems before posting

Today a job set up wrong (an operation tilted to the WCS on a 3-axis machine, a second
vise's plane with no Fixture) is refused when it is posted. Report the same in CAM's
Sanity Check, and offer the next free Fixture where one is missing (Mastercam's automatic
work offset numbering).

## The older CAM Simulator

FreeCAD's legacy simulator (CAM > Simulator, cutting in the document's 3D view) still cuts
straight down the document's Z, so a flipped job is simulated wrong in it. Show a job with
a WCS as it sits on the machine there too, or say that it can't.

## Upstream

FreeCAD's own CAM roadmap lists "Set Work Origin" and a "Multi-Setup Workflow" as missing.
Once FreeCAD 26.3 is released, propose this to FreeCAD itself, where it would not need
hooks into CAM's internals.
