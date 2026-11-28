# CAM WCS

Mastercam-style work coordinate systems for the FreeCAD 26.3 CAM workbench.

Make one of a job's work planes its **WCS** (work coordinate system). Program zero goes to the
WCS origin and the machine's Z to the WCS's +Z, while the part stays exactly where it is in your
document. Op1 from the top, Op2 from the bottom and Op3 at an odd angle become three jobs on
one model that never moves, each posted as plain 3-axis code from its own zero. On a 4th axis,
one job can machine several faces, each toolpath on its own plane.

![The CAM Simulator cutting Op1 from the top, Op2 from the bottom and Op3 on a 32 degree bevel, the part never moving](docs/images/simulator.gif)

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

They follow Mastercam's.

- A job's WCS is one of its own work planes, made with FreeCAD's **Work Plane** feature (here
  or with CAM > Work Plane). Its origin is program zero, its +Z the machine's Z and its X the
  machine's X.
- An operation's **Work Plane** is its tool plane. An operation on the WCS, or on a work plane
  parallel to it, is 3-axis work and posts from **its own plane's origin**. On the WCS that is
  the WCS origin. Another parallel plane, such as a second vise, needs a **Fixture** of its own
  (G55, G56 and so on) and posts from its origin under that work offset.
- A work plane turned from the WCS (another face, on a 4th axis) also needs a work offset of
  its own: that work offset holds the rotary's position as well as the plane's zero, both set
  at the machine. The program never positions the rotary; see below.
- When you change a job's WCS, the operations that were on it move to the new one.
- A job without a WCS is posted exactly as FreeCAD posts it.

## The simulator

The CAM Simulator shows a job with a WCS as it sits on the machine. Its Top, Front and Iso
views are relative to the WCS, so Top looks down on the face being cut. Mastercam's graphics
views work the same way. The GIF above keeps the camera on the part instead, to show that the
part never moves.

## Toolpaths on their own planes, and 4th-axis indexing (3+1)

As in Mastercam, each toolpath can be on its own plane, and each plane on its own work offset.
The Job editor's **Workplan** tab shows every operation's plane, how it lies to the WCS and its
work offset, and works like a small Planes Manager:

- **Plane** and **Set for Selected**: select operations in the list, pick a plane and put them
  all on it at once.
- **Work offset**: the picked plane's work offset. The WCS is the home position (B0), on the
  job's own work offset (G54). Every other plane needs one of its own: the WCS's is refused,
  and so is one already used by a plane with another zero.
- **Make WCS**: make the picked plane the home position (B0), on the job's work offset.
- **Add Index Plane**: a plane turned about the WCS by the angle you give, about X for an A
  axis or about Y for a B axis; the choice follows the job's machine. About Y, 90 makes
  *Right*, -90 *Left*, 180 *Bottom*; about X, 90 *Front*, -90 *Back*; any other angle *Y+30°*
  and so on. It gets the next work offset the job does not use (G55, G56...) and follows the
  WCS. Move its origin to wherever that face's zero is.

![The Workplan tab with the Plane column](docs/images/workplan.png)

How the rotary is posted is set in the machine definition, by its **Rotation strategy** in
FreeCAD 26.3's **Machine Editor**:

- **None**: each work offset holds the rotary's position as well as the face's zero, both set
  at the machine, so the program never positions the rotary and does no center-of-rotation
  math. Every index is one line, the face's work offset with the rotary at 0, and each face's
  toolpath is written from that face's zero, in the machine's axes once the rotary is there:

  ```
  G53 G0 Z0
  G0 G55 B0.000
  (SIDE POCKET)
  G0 Z26.000
  G0 X0.000 Y57.500
  ```

  The index line comes before the first operation and wherever the work offset changes. The
  rotary's letter is the machine's rotary axis (**B** turning about Y, or **A** about X), or,
  for a machine without one, the one the job's planes turn about.
- **DWO**: the post programs the rotary's angle (`G0 G55 B-90.000`) and the control moves the
  work offset's zero about its center of rotation; every work offset is set with the rotary at
  0. FreeCAD's Haas post writes `G255`/`G254` around each index. A plane without a work offset
  of its own is cut from the WCS's zero.
- **TWP** (Fanuc G68.2, Haas G268) posts as FreeCAD writes it. **Post transform** is refused,
  as FreeCAD refuses it.

Before each index comes the machine's **Pre-rotary move**, which should clear the tool before
the table turns: FreeCAD's Haas post writes `G53 G0 Z0`.

With None, a plane turned from the WCS without a work offset of its own is refused, and so is
one the rotary cannot turn to face the tool: a face tilted about Y on an A axis, say. With a
programmed rotary, CAM WCS checks every index position the same way: FreeCAD 26.3's own solver
for a single rotary axis can pick a half turn the wrong way, which would cut from inside the
table, so CAM WCS puts the right angle in its place, or refuses to post.

The CAM Simulator cuts straight down only, so it shows an indexed job one index position at a
time. Uncheck operations in its list to choose which. The Report view names the ones left out.

## Limits

- Needs FreeCAD 26.3. CAM WCS hooks into the CAM workbench's post-processor, simulator and Job
  editor. If a later FreeCAD changes them so that a hook can't be applied, posting a job with a
  WCS is refused rather than posted from the wrong zero.
- In FreeCAD without CAM WCS, a document with WCS jobs is posted from the document's origin.
  Share such documents with the add-on.
- Legacy post-processors (the `_legacy` ones) can't select a plane's own Fixture, so they
  refuse operations on parallel planes with their own origin.
- The older CAM Simulator, which cuts in the 3D view, doesn't know about the WCS.

What's next is in the [roadmap](ROADMAP.md).

## Development

- `tests/run_tests.sh [FreeCADCmd]` runs the headless tests. They check the G-code FreeCAD's own
  posts write.
- `tests/run_gui_test.sh [FreeCAD]` tests the WCS button, the Job editor row and the simulator.
- `[SHOW=1] docs/make_screenshots.sh [FreeCAD]` remakes the pictures. It needs ffmpeg and a
  checkout of the In-process Stock add-on, next to this one (`../freecad-inprocess-stock`) or
  wherever `INPROCESS_STOCK` points.

## License

LGPL-2.1-or-later.
