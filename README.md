# CAM WCS

Work coordinate systems for the FreeCAD 26.3 CAM workbench.

Make one of a job's work planes its **WCS** (work coordinate system). Program zero goes to the
WCS origin and the machine's Z to the WCS's +Z, while the part stays exactly where it is in your
document. Op1 from the top, Op2 from the bottom and Op3 at an odd angle become three jobs on
one model that never moves, each posted as plain 3-axis code from its own zero.

![The CAM Simulator cutting Op1 from the top, Op2 from the bottom and Op3 on a 32 degree bevel, the part never moving](docs/images/simulator.gif)

## What it adds to FreeCAD

CAM WCS builds on FreeCAD 26.3's own work planes (CAM > Work Plane), operations, machine
definitions and post-processors. This is what changes:

| | FreeCAD 26.3 on its own | With CAM WCS |
|---|---|---|
| Program zero | The document's origin and axes. To cut a part from the bottom, or clamped at an angle, you move and turn the job's model until that face is on top, at the origin (the model's placement, or Setup > Layout > Origin & Alignment). | One of the job's work planes, its WCS. The part never moves, and each job has its own. |
| An operation on a flipped or tilted work plane, on a 3-axis machine | Refused. | Posted as plain 3-axis code from the WCS, when the plane is the WCS or parallel to it. A plane tilted to the WCS still needs rotary axes, so a 3-axis machine refuses it. |
| An operation on a plane parallel to the table, with an origin of its own (a second vise) | Posted in the document's coordinates, under the plane's Fixture. | Posted from the plane's own origin, under its Fixture. |
| The CAM Simulator | Cuts down the document's Z. | Shows each job as it sits on the machine. |
| Posting a job without a machine | Writes each operation in its own plane's frame, without the plane's Fixture. | Posts from the WCS, or refuses what that posting cannot write. |

A job without a WCS is posted exactly as FreeCAD posts it.

## Using it

1. Create the job as usual. In the Job editor, go to **Setup > Layout > Work Coordinate
   System (WCS)**. Select a planar face of the part (for Op2, its bottom face), and if you like
   a vertex for the origin and an edge for the X direction. Then click **New from Selection**.
   You can also pick one of the job's existing work planes from the list.

   ![The WCS row in the Job editor](docs/images/wcs-row.png)

   The **WCS** button in the CAM toolbar, next to **Work Plane**, does the same from the
   selection: a work plane of the job, a planar face (plus a vertex and an edge), or a vertex
   alone for a WCS parallel to the document's XY at that point (handy for Op1's corner).
2. Add operations. A new one starts on the work plane of the operation before it, as FreeCAD
   does, and on the WCS when there is none.
3. Post. The G-code is written from the WCS. For Op2 that means "as if lying flat": Z0 on the
   bottom face, the pocket and holes where they are on the flipped part, and no rotary words.
4. For the next setup, create another job on the same model. With the
   [In-process Stock](https://github.com/i-machine-things/freecad-inprocess-stock) add-on, its
   stock can be what the previous job leaves.

![The three jobs' toolpaths and WCSs on the part, which never moved](docs/images/toolpaths.png)

## The rules

- A job's WCS is one of its own work planes, made with FreeCAD's **Work Plane** feature (here
  or with CAM > Work Plane). Its origin is program zero, its +Z the machine's Z and its X the
  machine's X.
- An operation's **Work Plane** is its tool plane. An operation on the WCS, or on a work plane
  parallel to it, is 3-axis work and posts from **its own plane's origin**. On the WCS that is
  the WCS origin. Another parallel plane, such as a second vise, needs a **Fixture** of its own
  (G55, G56 and so on) and posts from its origin under that work offset.
- A work plane tilted to the WCS needs rotary axes. On a rotary machine, FreeCAD 26.3's own
  rotary positioning works from the WCS's zero, or, for a plane with a **Fixture** of its own,
  from that plane's origin under that work offset, set with the rotaries at 0. For a 3-axis
  machine, posting stops with a message naming the operation and what to change.
- When you change a job's WCS, the operations that were on it move to the new one.
- A job without a WCS is posted exactly as FreeCAD posts it.

## The simulator

The CAM Simulator shows a job with a WCS as it sits on the machine. Its Top, Front and Iso
views are relative to the WCS, so Top looks down on the face being cut, as on the machine; for
operations on a plane tilted to the WCS, relative to the WCS turned to that index position.
The GIF above keeps the camera on the part instead, to show that the part never moves.

The simulator cuts straight down only, so it plays one index position at a time: the first
one among the operations checked in its list. The Report view names the operations left out;
uncheck operations to play another position.

## Limits

- Needs FreeCAD 26.3. CAM WCS hooks into the CAM workbench's post-processor, simulator and Job
  editor. If a later FreeCAD changes them so that a hook can't be applied, posting a job with a
  WCS is refused rather than posted from the wrong zero.
- In FreeCAD without CAM WCS, a document with WCS jobs is posted from the document's origin.
  Share such documents with the add-on.
- Legacy post-processors (the `_legacy` ones) can't select a plane's own Fixture, so they
  refuse operations on parallel planes with their own origin.
- A job without a machine (Job editor, Output tab) is posted the older way in FreeCAD 26.3,
  which selects no plane's own Fixture and positions no rotary either. Such a job posts its
  operations on the WCS, and on planes that share its origin, under the job's own work
  offset: a WCS with a Fixture of its own must name the job's one work offset (G55 on a job
  set to G54 is refused; set the two alike). For a plane with an origin of its own, or one
  tilted to the WCS, pick a machine for the job.
- The older CAM Simulator, which cuts in the 3D view, doesn't know about the WCS.

What's next is in the [roadmap](ROADMAP.md).

## Development

Each script runs the add-on from this checkout in a throwaway FreeCAD profile, so your own
settings and add-ons are left alone. Their arguments:

- `FreeCADCmd`: the FreeCAD 26.3 console program to test with, for example
  `~/freecad/bin/FreeCADCmd`. Without it, `freecad-cmd` on your PATH.
- `FreeCAD`: the FreeCAD 26.3 program itself. Without it, `freecad` on your PATH.

The scripts:

- `tests/run_tests.sh [FreeCADCmd]` runs the headless tests. They check the G-code FreeCAD's own
  posts write.
- `tests/run_post_tests.sh [FreeCADCmd]` runs every post-processor FreeCAD 26.3 ships, on jobs
  with and without a WCS: the current ones posted for a machine (`export2()`) and without one
  (`export()`), the legacy ones the one way they post, `export()`.
- `tests/run_gui_test.sh [FreeCAD]` tests the WCS button, the Job editor row and the simulator.
  FreeCAD's window opens on your screen; the test answers its own dialogs.
- `[SHOW=1] [INPROCESS_STOCK=dir] docs/make_screenshots.sh [FreeCAD]` remakes the pictures in
  `docs/images`. It needs ffmpeg, and the In-process Stock add-on, which carries each job's
  stock into the next:
  - `SHOW=1` runs FreeCAD on your screen; without it, on a hidden screen (Xvfb).
  - `INPROCESS_STOCK=dir` is a checkout of In-process Stock. Without it, the one next to this
    checkout, `../freecad-inprocess-stock`.

## Credits

The workflow is inspired by Mastercam's work coordinate systems.

## License

LGPL-2.1-or-later.
