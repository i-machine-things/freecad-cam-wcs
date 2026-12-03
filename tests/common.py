# SPDX-License-Identifier: LGPL-2.1-or-later
"""The part and jobs the tests and the README pictures build: a block placed away from the
document's origin that needs three setups. Op1 from the top, Op2 from the bottom (the part
flipped) and Op3 on a 32 degree bevel (the part clamped at that angle)."""

import math
import os
from collections import namedtuple

import FreeCAD
import Part
from FreeCAD import Placement, Rotation, Vector

import Path.Main.Job as PathJob
import Path.Op.Drilling as PathDrilling
import Path.Op.MillFacing as PathMillFacing
import Path.Op.PocketShape as PathPocketShape
import Path.Tool.Controller as PathToolController
from Path.Tool.toolbit import ToolBit

BITS = os.path.join(os.path.dirname(PathJob.__file__), "..", "..", "Tools", "Bit")
AT = Vector(37, -12, 5)  # the part is not at the document's origin
Sel = namedtuple("Sel", "Object SubElementNames")

BEVEL_ANGLE = 32.0  # Op3's odd angle, from the top face
BEVEL_X = 72.0  # where the bevel leaves the top face
BEVEL_DROP = (100 - BEVEL_X) * math.tan(math.radians(BEVEL_ANGLE))
BEVEL_LENGTH = math.hypot(100 - BEVEL_X, BEVEL_DROP)
SLOPE = Vector(100 - BEVEL_X, 0, -BEVEL_DROP) * (1 / BEVEL_LENGTH)  # down the bevel
NORMAL = Vector(BEVEL_DROP, 0, 100 - BEVEL_X) * (1 / BEVEL_LENGTH)  # out of the bevel


def part_shape():
    """100 x 80 x 30 block, its top-right edge bevelled at 32 degrees.
    Top: a 40 x 40 x 10 pocket. Bottom: a 40 x 30 x 8 pocket and four 5 mm holes 12 deep.
    Bevel: a 14 x 40 x 4 pocket in its middle."""
    s = Part.makeBox(100, 80, 30)
    z101 = 30 - (101 - BEVEL_X) * math.tan(math.radians(BEVEL_ANGLE))
    outline = [Vector(BEVEL_X, -1, 30), Vector(101, -1, z101), Vector(101, -1, 31), Vector(BEVEL_X, -1, 31)]
    wedge = Part.Face(Part.makePolygon(outline + [outline[0]])).extrude(Vector(0, 82, 0))
    s = s.cut(wedge)
    s = s.cut(Part.makeBox(40, 40, 10, Vector(15, 20, 20)))
    s = s.cut(Part.makeBox(40, 30, 8, Vector(30, 25, 0)))
    for x, y in ((10, 10), (90, 10), (10, 70), (90, 70)):
        s = s.cut(Part.makeCylinder(2.5, 12, Vector(x, y, 0)))
    y = Vector(0, 1, 0)
    turn = Rotation(FreeCAD.Matrix(SLOPE.x, y.x, NORMAL.x, 0, SLOPE.y, y.y, NORMAL.y, 0, SLOPE.z, y.z, NORMAL.z, 0, 0, 0, 0, 1))
    middle = Vector(BEVEL_X, 40, 30) + SLOPE * (BEVEL_LENGTH / 2)
    corner = middle - SLOPE * 7 - y * 20 - NORMAL * 4
    recess = Part.makeBox(14, 40, 5)
    recess.Placement = Placement(corner, turn)
    s = s.cut(recess)
    return s.removeSplitter()


def add_part(doc):
    part = doc.addObject("Part::Feature", "Part")
    part.Shape = part_shape()
    part.Placement = Placement(AT, Rotation())
    doc.recompute()
    return part


def make_job(doc, part, label):
    if FreeCAD.GuiUp:
        import Path.Main.Gui.Job as PathJobGui

        job = PathJobGui.Create([part], openTaskPanel=False)
    else:
        job = PathJob.Create(label, [part], None)
    job.Label = label
    doc.recompute()
    return job, job.Model.Group[0]


def tc(doc, job, bit, nr):
    tool = ToolBit.from_file(os.path.join(BITS, bit + ".fctb")).attach_to_doc(doc)
    c = PathToolController.Create("TC: " + bit, tool=tool, toolNumber=nr)
    job.Proxy.addToolController(c)
    return c


def element(obj, test):
    return [
        "%s%d" % (kind, i + 1)
        for kind, items in (("Face", obj.Shape.Faces), ("Vertex", obj.Shape.Vertexes), ("Edge", obj.Shape.Edges))
        for i, e in enumerate(items)
        if test(e)
    ]


def face_at(obj, z, small=None):
    """The largest horizontal planar face at height z (smaller than small, if given)."""

    def test(f):
        if not isinstance(f, Part.Face) or not isinstance(f.Surface, Part.Plane):
            return False
        bb = f.BoundBox
        return abs(bb.ZMin - z) < 1e-6 and bb.ZLength < 1e-6 and (small is None or f.Area < small)

    return max(element(obj, test), key=lambda n: obj.Shape.getElement(n).Area)


def faces_facing(obj, normal):
    """Planar faces whose outward normal is normal, largest first."""

    def test(f):
        if not isinstance(f, Part.Face) or not isinstance(f.Surface, Part.Plane):
            return False
        u0, u1, v0, v1 = f.ParameterRange
        return f.normalAt((u0 + u1) / 2, (v0 + v1) / 2).isEqual(normal, 1e-6)

    return sorted(element(obj, test), key=lambda n: -obj.Shape.getElement(n).Area)


def vertex_at(obj, point):
    return element(obj, lambda v: isinstance(v, Part.Vertex) and (v.Point - point).Length < 1e-6)[0]


def edge_between(obj, a, b):
    ends = {tuple(round(c, 6) for c in p) for p in (a, b)}
    return element(
        obj,
        lambda e: isinstance(e, Part.Edge) and {tuple(round(c, 6) for c in v.Point) for v in e.Vertexes} == ends,
    )[0]


def holes(obj):
    return [
        "Face%d" % (i + 1)
        for i, f in enumerate(obj.Shape.Faces)
        if isinstance(f.Surface, Part.Cylinder) and abs(f.Surface.Radius - 2.5) < 1e-6
    ]


def _rim_at(edge, centre):
    """Whether edge is a circle or an ellipse centred on centre."""
    return (
        isinstance(edge, Part.Edge)
        and not edge.Degenerated
        and isinstance(edge.Curve, (Part.Circle, Part.Ellipse))
        and (edge.Curve.Center - centre).Length < 1e-6
    )


def rim(obj, centre):
    """The round edge (a circle, or an ellipse) centred on centre: a hole's or a boss's rim."""
    return element(obj, lambda e: _rim_at(e, centre))[0]


def wall(obj, centre):
    """The wall of the hole or boss (a cylinder, or a cone) with a rim centred on centre."""
    return element(
        obj,
        lambda f: isinstance(f, Part.Face)
        and isinstance(f.Surface, (Part.Cylinder, Part.Cone))
        and any(_rim_at(e, centre) for e in f.Edges),
    )[0]


# --- holes and bosses: a plate with one of each kind -----------------------------------------

PLATE_AT = Vector(150, -20, 0)  # away from the block


def plate_shape():
    """A 60 x 40 x 10 plate. On its top: a boss 10 across and 8 high at (15, 20), a dome 8
    across at (48, 20), a countersunk hole at (30, 10) (4 across, the countersink 8 across, 2
    deep) and a hole 4 across at (30, 30) drilled at a slant towards +Y (1 in 2), so that it
    meets the top in an ellipse. Through it along X: a cross hole 3 across at Y 35, Z 5."""
    s = Part.makeBox(60, 40, 10)
    s = s.fuse(Part.makeCylinder(5, 8, Vector(15, 20, 10)))
    s = s.fuse(Part.makeSphere(4, Vector(48, 20, 10)))
    s = s.cut(Part.makeCone(2, 4, 2, Vector(30, 10, 8)))
    s = s.cut(Part.makeCylinder(2, 12, Vector(30, 10, -1)))
    slant = Vector(0, 1, 2).normalize()
    s = s.cut(Part.makeCylinder(2, 30, Vector(30, 30, 10) - slant * 15, slant))
    s = s.cut(Part.makeCylinder(1.5, 62, Vector(-1, 35, 5), Vector(1, 0, 0)))
    return s.removeSplitter()


def add_plate(doc):
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = plate_shape()
    plate.Placement = Placement(PLATE_AT, Rotation())
    doc.recompute()
    return plate


def _with_tool(job, make, tool):
    """make() an operation and give it tool: a tool controller, or (bit, number) for a new
    one. A job made in the GUI starts with a default tool controller, and with two the GUI
    asks which one the first operation gets: so there the new one is added after the
    operation is made."""
    if not isinstance(tool, tuple):
        op = make()
        op.ToolController = tool
        return op
    if job.Tools.Group:
        op = make()
        op.ToolController = tc(job.Document, job, *tool)
        return op
    controller = tc(job.Document, job, *tool)
    op = make()
    op.ToolController = controller
    return op


def _viewed(op, gui_module):
    """In the GUI, the view CAM's own command gives a new operation (its toolpath is not
    drawn without it)."""
    if FreeCAD.GuiUp:
        import importlib

        import Path.Op.Gui.Base as PathOpGui

        res = importlib.import_module(gui_module).Command.res
        op.ViewObject.Proxy = PathOpGui.ViewProvider(op.ViewObject, res)
        op.ViewObject.Visibility = True
    return op


def pocket(job, model, label, face, tool):
    def make():
        op = PathPocketShape.Create(label, parentJob=job)
        op.Label = label
        op.Base = [(model, [face])]
        return _viewed(op, "Path.Op.Gui.PocketShape")

    return _with_tool(job, make, tool)


def drill(job, model, label, tool):
    def make():
        op = PathDrilling.Create(label, parentJob=job)
        op.Label = label
        op.Base = [(model, holes(model))]
        return _viewed(op, "Path.Op.Gui.Drilling")

    return _with_tool(job, make, tool)


def facing(job, label, tool):
    def make():
        op = PathMillFacing.Create(label, parentJob=job)
        op.Label = label
        return _viewed(op, "Path.Op.Gui.MillFacing")

    return _with_tool(job, make, tool)


def build_op1(doc, part):
    """Op1: the top, WCS parallel to the document's XY at the part's front-left top corner.
    Returns (job, model, wcs, pocket)."""
    from cam_wcs import model as wcs_model

    job, model = make_job(doc, part, "Op1")
    corner = AT + Vector(0, 0, 30)
    _, wcs, _ = wcs_model.wcs_from_selection(doc, [Sel(model, [vertex_at(model, corner)])], job=job)
    doc.recompute()
    p = pocket(job, model, "Op1 Pocket", face_at(model, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    doc.recompute()
    return job, model, wcs, p


def build_op2(doc, part):
    """Op2: the part flipped, its WCS on the bottom face at the flipped part's front-left
    corner, a pocket and the four holes. Returns (job, model, wcs, pocket, drill)."""
    from cam_wcs import model as wcs_model

    job, model = make_job(doc, part, "Op2")
    corner = AT + Vector(0, 80, 0)
    _, wcs, _ = wcs_model.wcs_from_selection(
        doc, [Sel(model, [face_at(model, AT.z), vertex_at(model, corner)])], job=job
    )
    doc.recompute()
    p = pocket(job, model, "Op2 Pocket", face_at(model, AT.z + 8, small=1300), ("5mm_Endmill", 1))
    d = drill(job, model, "Op2 Drill", ("5mm_Drill", 2))
    doc.recompute()
    return job, model, wcs, p, d


def build_op3(doc, part):
    """Op3: the part clamped at 32 degrees, its WCS on the bevel at the bevel's top front
    corner, X down the bevel. Faces the bevel, then pockets it.
    Returns (job, model, wcs, facing, pocket)."""
    from cam_wcs import model as wcs_model

    job, model = make_job(doc, part, "Op3")
    top = AT + Vector(BEVEL_X, 0, 30)
    low = AT + Vector(100, 0, 30 - BEVEL_DROP)
    bevel, floor = faces_facing(model, NORMAL)[:2]
    _, wcs, _ = wcs_model.wcs_from_selection(
        doc, [Sel(model, [bevel, vertex_at(model, top), edge_between(model, top, low)])], job=job
    )
    doc.recompute()
    f = facing(job, "Op3 Face", ("5mm_Endmill", 1))
    p = pocket(job, model, "Op3 Pocket", floor, f.ToolController)
    doc.recompute()
    p.setExpression("StartDepth", None)  # the facing has already brought the bevel to Z 0
    p.StartDepth = 0.0
    doc.recompute()
    return job, model, wcs, f, p


# --- 3.5D: one job on a 4th axis along X ----------------------------------------------------

BAR_AT = Vector(15, 30, 40)  # the bar's axis starts here: the WCS origin, on the A axis


def bar_shape():
    """A 120 x 40 x 40 bar along X, its axis through the local origin. Top (+Z): a 30 x 16 x 4
    pocket at X 10..40. Front (-Y): the same at X 50..80. Back (+Y): two 5 mm holes 10 deep
    at X 95 and 105."""
    s = Part.makeBox(120, 40, 40, Vector(0, -20, -20))
    s = s.cut(Part.makeBox(30, 16, 4, Vector(10, -8, 16)))
    s = s.cut(Part.makeBox(30, 4, 16, Vector(50, -20, -8)))
    for x in (95, 105):
        s = s.cut(Part.makeCylinder(2.5, 10, Vector(x, 20, 0), Vector(0, -1, 0)))
    return s.removeSplitter()


def fourth_axis(strategy, axis="A"):
    """A VMC with a 4th axis: A turns the table about X, B about Y."""
    from Machine.models.machine import AxisRole, Machine, RotaryAxis

    m = Machine(name="VMC with 4th axis")
    m.rotary_axes[axis] = RotaryAxis(
        name=axis,
        rotation_vector=Vector(1, 0, 0) if axis == "A" else Vector(0, 1, 0),
        min_limit=-360,
        max_limit=360,
        role=AxisRole.TABLE_ROTARY,
        parent=None,
        sequence=0,
    )
    m.kinematics.rotation_strategy = strategy
    m.output.output_header = False
    return m


def build_indexed(doc, axis="X"):
    """One job on the bar: WCS on its axis at its near end, the top pocket on the WCS, the
    side pocket on an index plane turned +90 degrees, the holes on one turned -90. axis "X":
    the bar along X for an A axis (front pocket, back holes); "Y": along Y for a B axis
    (right pocket, left holes). Each index plane gets the next work offset: G55, G56.
    Returns (job, model, wcs, top, side, holes)."""
    from cam_wcs import model as wcs_model

    bar = doc.addObject("Part::Feature", "Bar" if axis == "X" else "BarY")
    bar.Shape = bar_shape()
    bar.Placement = Placement(BAR_AT, Rotation() if axis == "X" else Rotation(Vector(0, 0, 1), 90))
    doc.recompute()
    job, model = make_job(doc, bar, "Indexed" if axis == "X" else "Indexed B")
    wcs = wcs_model.create_wcs(job, origin=Vector(BAR_AT))
    doc.recompute()
    out = Vector(0, -1, 0) if axis == "X" else Vector(1, 0, 0)
    top = pocket(job, model, "Top Pocket", face_at(model, BAR_AT.z + 16, small=600), ("5mm_Endmill", 1))
    side = pocket(job, model, "Side Pocket", faces_facing(model, out)[1], top.ToolController)
    holes = drill(job, model, "Side Drill", ("5mm_Drill", 2))
    wcs_model.set_plane([side], wcs_model.index_plane(job, 90, axis))
    wcs_model.set_plane([holes], wcs_model.index_plane(job, -90, axis))
    doc.recompute()
    return job, model, wcs, top, side, holes
