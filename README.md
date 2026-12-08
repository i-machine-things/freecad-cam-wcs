# CAM WCS

Work coordinate systems for the FreeCAD 26.3 CAM workbench.

Make one of a job's work planes its **WCS** (work coordinate system). Program zero goes to the
WCS origin and the machine's Z to the WCS's +Z, while the part stays exactly where it is in your
document. Op1 from the top, Op2 from the bottom and Op3 at an odd angle become three jobs on
one model that never moves, each posted as plain 3-axis code from its own zero. On a 4th axis,
one job can machine several faces, each toolpath on its own plane.

![The CAM Simulator cutting Op1 from the top, Op2 from the bottom and Op3 on a 32 degree bevel, the part never moving](docs/images/simulator.gif)

## What it adds to FreeCAD

CAM WCS builds on FreeCAD 26.3's own work planes (CAM > Work Plane), operations, machine
definitions and post-processors. This is what changes:

| | FreeCAD 26.3 on its own | With CAM WCS |
|---|---|---|
| Program zero | Each operation's work plane, with the model left where it is. Posted without a machine (the Post command), an operation runs from its plane's origin; on a machine that tilts the work plane itself (TWP), so does one on a tilted plane. Otherwise, on a machine, it runs from the document's origin, or is refused (see the rows below). | One of the job's work planes, its WCS, whichever way the job is posted. Each job has its own. |
| An operation on a flipped or tilted work plane, on a 3-axis machine | Refused. | Posted as plain 3-axis code from the WCS, when the plane is the WCS or parallel to it. A plane tilted to the WCS still needs rotary axes, so a 3-axis machine refuses it. |
| An operation on a plane parallel to the table, with an origin of its own (a second vise) | Posted in the document's coordinates, under the plane's Fixture. | Posted from the plane's own origin, under its Fixture. |
| The CAM Simulator | Cuts down the document's Z. | Shows each job as it sits on the machine. |
| Posting a job without a machine | Writes each operation in its own plane's frame, without the plane's Fixture. | Posts from the WCS, or refuses what that posting cannot write. |
| Putting operations on a work plane | One at a time, in each operation's editor (Heights) or with Set Work Plane from Face. | Several at once on the Job editor's Workplan tab, which lists each operation's plane and work offset. |
| A 4th-axis index with no rotation strategy declared, each work offset holding the rotary's position | Refused. | One line per index, `G0 G55 B0.000`, each face cut from its own zero. |
| The index angle of a single rotary axis (DWO) | FreeCAD's solver can pick the half turn that faces the plane away from the tool. A face pointing straight down, as for flipping the part, posts as `B0.000`: the table stays level and the tool cuts down through the part. | Checked: the angle that turns the face up to the tool is put in (a half turn for that face), or the post is refused. |
| A new work plane | Hidden when it is made. | Shown. |
| Centering the stock and the model | **Center XYZ in Stock** and **Center XY in Stock** move the selected model into the stock. With the stock picked, they are off. | With the **Selection Target** on **Stock**, they center the stock on the model instead. The model stays where it is. |

A job without a WCS is posted exactly as FreeCAD posts it.

## Using it

1. Create the job as usual. In the Job editor, go to **Setup > Layout > Work Coordinate
   System (WCS)**. Select a planar face of the part (for Op2, its bottom face), and if you like
   a point for the origin and an edge for the X direction. A point is a vertex, or a hole or a
   boss: its round edge (the circle's centre) or its wall (where its axis meets the face). Then
   click **New from Selection**. You can also pick one of the job's existing work planes from
   the list.

   For Z0 on top of the stock, set **Selection Target** to **Stock** and select the stock's top
   face instead, and a corner of it for the origin if you like. That WCS is attached to the
   face, so it stays on top when the stock gets taller or shorter.

   ![The WCS row in the Job editor](docs/images/wcs-row.png)

   To center the stock on the part first, use **Center Stock XYZ on Model** or **Center Stock
   XY on Model**: with the target on Stock, they replace FreeCAD's **Center in Stock** buttons.
   They move the stock and leave the part where it is. A stock made from the model's bounding
   box keeps its size: the extents on each side of the model become their average. A WCS on
   the stock moves with it, corner and all. An In-process Stock is not moved: it is where the
   job before left the material.

   ![Origin & Alignment with the Selection Target on Stock](docs/images/center-stock.png)

   The **WCS** button in the CAM toolbar, next to **Work Plane**, does the same from the
   selection: a work plane of the job, a planar face (plus a point and an edge), or a point
   alone for a WCS parallel to the document's XY there (handy for Op1's corner).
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
  machine's X. Made on a face of the model or of the job's stock, it is attached to that face.
- An operation's **Work Plane** is its tool plane. An operation on the WCS, or on a work plane
  parallel to it, is 3-axis work and posts from **its own plane's origin**. On the WCS that is
  the WCS origin. Another parallel plane, such as a second vise, needs a **Fixture** of its own
  (G55, G56 and so on) and posts from its origin under that work offset.
- A work plane turned from the WCS (another face, on a 4th axis) is reached with the rotary,
  posted as the machine definition says (see below). With no rotation strategy declared, the
  plane needs a work offset of its own, which holds the rotary's position as well as the
  plane's zero, both set at the machine, and the program never positions the rotary. With a
  programmed rotary (DWO, TWP), FreeCAD 26.3's own rotary positioning works from the WCS's
  zero, or, for a plane with a work offset of its own, from that plane's origin under that
  work offset, set with the rotary at 0.
- When you make another plane the WCS, it takes the old WCS's work offset, the home position
  (B0), and the old WCS takes the new one's. If no operation is on that plane yet, the
  operations on the old WCS move to it too: the setup moves to that face. If the plane is
  already in use, every operation keeps its plane. Either way, making the old one the WCS
  again puts everything back, so a wrong pick is easily put right.
- A job without a WCS is posted exactly as FreeCAD posts it.

## The simulator

The CAM Simulator shows a job with a WCS as it sits on the machine. Its Top, Front and Iso
views are relative to the WCS, so Top looks down on the face being cut, as on the machine; for
operations on a plane tilted to the WCS, relative to the WCS turned to that index position.
The GIF above keeps the camera on the part instead, to show that the part never moves.

The simulator cuts straight down only, so it plays one index position at a time: the first
one among the operations checked in its list. The Report view names the operations left out;
uncheck operations to play another position.

## Toolpaths on their own planes, and 4th-axis indexing (3+1)

Each toolpath can be on its own plane, and each plane on its own work offset. The Job
editor's **Workplan** tab shows every operation's plane, how it lies to the WCS and its work
offset, and manages the planes:

- **Plane** and **Set for Selected**: select operations in the list, pick a plane and put them
  all on it at once. Selecting an operation puts its plane in the box, with its work offset.
- **Work offset**: the picked plane's work offset. The WCS is the home position (B0), on the
  job's own work offset (G54). Every other plane needs one of its own: the WCS's is refused,
  and so is one already used by a plane with another zero.
- **Make WCS**: make the picked plane the home position (B0), on the job's work offset; the
  operations and work offsets go as the rules above say. If it was the wrong plane, pick the
  old WCS (or one of its operations) and click Make WCS again.
- **Add Index Plane**: a plane turned about the WCS by the angle you give, about X for an A
  axis or about Y for a B axis; the choice follows the job's machine. About Y, 90 makes
  *Right*, -90 *Left*, 180 *Bottom*; about X, 90 *Front*, -90 *Back*; any other angle *Y+30°*
  and so on. It gets the next work offset the job does not use (G55, G56...) and follows the
  WCS. Move its origin to wherever that face's zero is.
- **New from Selection**: a plane from the 3D selection, as **New from Selection** on the WCS
  row makes the WCS, but not made the WCS. Select a planar face, plus a point for the origin
  and an edge for the X direction if you like, or a point alone. The plane is built as an index
  plane is: attached to the WCS, with its origin and its turn from the WCS as its offset, so it
  follows the WCS and carries its tilt, and named by that turn (*Front*, *Y-32°*, or *Plane*
  for none):
  - a face gives a plane on it: Z the face's normal, X along the selected edge, or else the
    WCS's X turned the shortest way to that normal. Its origin is the selected point, else the
    face's centre, or, with **Origin at the WCS origin** ticked, the WCS's origin. For a face
    an index about X or Y brings up, that last one is the plane **Add Index Plane** makes;
  - a point alone gives a plane parallel to the WCS there (a second vise, say), its X turned
    to the edge if one is selected.

  A point is a vertex; a hole or a boss, by its round edge (the circle's centre) or its wall
  (the centre of the rim the tool comes to, or, with a face, where its axis meets the face); or
  a work plane picked in the tree, such as the WCS (its origin). The plane gets the next work
  offset the job does not use (G55, G56...), and the same selection again gives the same
  plane.

A new work plane is shown when it is made, by these buttons and by CAM's own **Work Plane**
button and **Set Work Plane from Face**: FreeCAD 26.3 makes them hidden.

![The Workplan tab with the Plane column](docs/images/workplan.png)

How the rotary is posted is set in the machine definition, by its **Rotation Strategy** in
FreeCAD 26.3's **Machine Editor**:

- **Not declared**: each work offset holds the rotary's position as well as the face's zero,
  both set at the machine, so the program never positions the rotary and does no
  center-of-rotation math. Every index is one line, the face's work offset with the rotary at
  0, and each face's toolpath is written from that face's zero, in the machine's axes once the
  rotary is there:

  ```
  G53 G0 Z0
  G0 G55 B0.000
  (SIDE POCKET)
  G0 Z26.000
  G0 X0.000 Y57.500
  ```

  The index line comes before the first operation, wherever the work offset changes and
  after a tool change. The rotary's letter is the machine's rotary axis (**B** turning about
  Y, or **A** about X), or, for a machine without one, the one the job's planes turn about. A
  post with words of its own writes the index in them: Heidenhain's selects the preset
  (`CYCL DEF 247`) and then moves the rotary (`L B+0.000 R0 FMAX`), Dynapath's selects `E02`
  for G55.
- **Dynamic work offset (DWO)**: the post programs the rotary's angle (`G0 G55 B-90.000`)
  and the control moves the work offset's zero about its center of rotation; every work
  offset is set with the rotary at 0. FreeCAD's Haas post writes `G255`/`G254` around each
  index. A plane without a work offset of its own is cut from the WCS's zero.
- **Tilted work plane (TWP)** (Fanuc G68.2, Haas G268) posts as FreeCAD writes it.
- **Post transform** posts as DWO does, without the control following the table: each work
  offset's zero has to lie on the rotary axis. Only posts that can write it accept it (in
  FreeCAD 26.3, LinuxCNC's); the others refuse it, as FreeCAD does.

Not declared or post transform, on a control without DWO or TWP: post transform needs every
work offset's zero on the rotary's center line, as on a 4th axis zeroed on its center. When the
part sits off the center line, as it often must on a large table, use Not declared: set G54 on
the part with the rotary at 0, and set each face's work offset at the machine, either by
touching off that face once it is indexed or by computing it from G54 and the machine's center
of rotation (a macro on the control can do it). The program then needs no center of rotation
at all.

Before each index comes the machine's **Pre-Rotary Move**, which should clear the tool before
the table turns: FreeCAD's Haas post writes `G53 G0 Z0`. After the index line comes the
machine's **Post-Rotary Move**, if it has one: clamping the table's brake, say. FreeCAD wraps
its own rotary moves the same way.

With no strategy declared, a plane turned from the WCS without a work offset of its own is
refused, and so is one the rotary cannot turn to face the tool: a face tilted about Y on an A
axis, say. A machine definition without a rotary axis indexes about the axis of the job's
first turned plane, so a plane turned about the other one is refused. With a programmed
rotary, CAM WCS checks every index position the same way: FreeCAD 26.3's own solver for a
single rotary axis can pick a half turn the wrong way, which would cut from inside the table,
so CAM WCS puts the right angle in its place, or refuses to post.

## Multi-axis workflow, step by step

From the machine definition to the setup sheet at the machine, for a part machined on several
faces. The examples are for a B axis; for an A axis read X for Y.

1. **Define the machine, once.** In the Job editor's **Output** tab, **New Machine** opens
   FreeCAD 26.3's Machine Editor (machines already made are edited from **Machines** on the
   **Assets** page of the CAM preferences). Give it:
   - a rotary axis **B**: Role **Table Rotary**, Rotation Axis **+Y**, and its Min and Max
     Limits;
   - a **Rotation Strategy**: **Not declared** when each work offset holds the rotary's
     position (the program writes `G0 G55 B0`), **Dynamic work offset (DWO)** when the post is
     to program the angle and the control applies its center of rotation;
   - a **Pre-Rotary Move** that clears the tool before the table turns (`G53 G0 Z0`, or
     `G28 G91 Z0` and `G90`), and a **Post-Rotary Move** for what follows the turn, if
     anything (clamping the table's brake, say);
   - its post-processor (Fanuc, Haas, ...).
2. **One job per clamping.** The faces the rotary reaches in one clamping are one job. A
   refixture (the part flipped, or set in an angle fixture) is a new job on the same model:
   the part never moves. For the new job's stock, make an In-process Stock of the job before
   and pick it in **Setup > Layout > Stock** with **Use existing solid**. In the **Output**
   tab, pick the machine and the job's work offset (**Work Coordinate Systems**, G54).
3. **Set the WCS: the home position, B0, on the job's work offset.** In **Setup > Layout >
   Work Coordinate System (WCS)**, select a face of the part (and a point for the origin, a
   vertex, a hole or a boss, and an edge for X, if you like) and click **New from Selection**,
   or pick a plane on the **Workplan** tab and click **Make WCS**. Its origin is G54's zero,
   its +Z the spindle at B0.
4. **Make a plane for each face.** On the **Workplan** tab, set **Index plane** to the angle
   and **about Y (B)**, and click **Add Index Plane**. The new plane follows the WCS, is named
   for its face (*Job Right*) and gets the next free work offset; the Plane column shows it as
   *Job Right (Y+90°, G55)*. Then move each plane's origin to that face's zero: in the tree,
   under the job's **Workplanes**, double-click the plane to open FreeCAD's attachment editor
   and change its offset. Or make the plane where it belongs: select the face and its zero (a
   vertex, a hole, a boss) and click **New from Selection** on the same tab. A plane made on a
   face with CAM's own **Work Plane** button works too; give it a **Work offset**. The plane's
   +Z must point out of the face, toward the tool.
5. **Add the operations.** Make them as usual; a new one starts on the plane of the one before
   it, or on the WCS. On the **Workplan** tab, select operations, pick a plane and click **Set
   for Selected**; the Plane column shows each one's plane, turn and work offset. Depths and
   heights are measured along the plane's Z from its origin: a Final Depth of -4 is 4 below
   that face's zero.
6. **Check.** The CAM Simulator shows one index position at a time, the tool from above:
   uncheck operations in its list to choose which. Posting stops, with a message naming the
   plane, when another plane is on the WCS's work offset, when one work offset has two zeros,
   when the rotary cannot turn a plane to face the tool, and, with no strategy declared, when
   a turned plane has no work offset of its own.
7. **Post.** With no rotation strategy declared, every index is one line after the
   Pre-Rotary Move, before the first operation, wherever the work offset changes and after a
   tool change:

   ```
   G53 G0 Z0
   G0 G54 B0.000
   (the top's operations, from G54's zero)
   G53 G0 Z0
   G0 G55 B0.000
   (the right face's, from G55's zero)
   ```

   With DWO the line carries the angle instead (`G0 G55 B-90.000`).
8. **Set up the machine.** G54 is B0 with the top's zero. For every other work offset, index
   B until that face is up, probe the face's zero, and store X, Y, Z and B in that offset; the
   Plane column's turn (*Y+90°*) tells which face, and the sign of B is the machine's. Running
   the program, `G0 G55 B0` indexes to G55's B and cuts from its zero. With DWO, set every work
   offset with the rotary at 0 instead, and have the control's center of rotation measured.

## Limits

- Needs FreeCAD 26.3. CAM WCS hooks into the CAM workbench's post-processor, simulator and Job
  editor. If a later FreeCAD changes them so that a hook can't be applied, posting a job with a
  WCS is refused rather than posted from the wrong zero.
- In FreeCAD without CAM WCS, a job's WCS is just one of its work planes, and the job posts as
  FreeCAD posts work planes (see the table above): for most machines, from the document's
  origin. Share such documents with the add-on.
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
- `tests/run_gui_test.sh [FreeCAD]` tests the WCS button, the Job editor's WCS row, Center buttons and Workplan
  tab, and the simulator. FreeCAD's window opens on your screen; the test answers its own
  dialogs.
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
