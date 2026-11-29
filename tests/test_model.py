# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless tests for CAM WCS, against the G-code FreeCAD's own posts write. Run with
tests/run_tests.sh, which installs the add-on in a throwaway profile."""

import math
import os
import re
import sys
import traceback

import FreeCAD
from FreeCAD import Placement, Rotation, Vector

REPO = os.environ["CAM_WCS_REPO"]
OUT = os.environ["OUT"]
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "tests"))

import Path.Main.Workplane as PathWorkplane  # noqa: E402
import Path.Post.Processor as Processor  # noqa: E402

from cam_wcs import hooks, model  # noqa: E402
from common import (  # noqa: E402
    AT,
    BEVEL_ANGLE,
    BEVEL_LENGTH,
    BEVEL_X,
    NORMAL,
    SLOPE,
    Sel,
    add_part,
    build_op2,
    build_op3,
    edge_between,
    face_at,
    faces_facing,
    make_job,
    pocket,
    vertex_at,
)

RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


def machine():
    from Machine.models.machine import Machine

    m = Machine(name="Plain 3-axis")
    m.output.output_header = False
    return m


def post(job, name="linuxcnc"):
    p = Processor.PostProcessorFactory.get_post_processor(job, name)
    if name == "linuxcnc":
        p.reinitialize()
        p._machine = machine()
        return "\n".join(g for _, g in p.export2())
    return "\n".join(g for _, g in p.export())


def post2(job, name):
    """The job's G-code from the current post name, run for a machine (export2)."""
    p = Processor.PostProcessorFactory.get_post_processor(job, name)
    p.reinitialize()
    p._machine = machine()
    return "\n".join(g for _, g in p.export2())


def post_plain(job, name="linuxcnc"):
    """The job's G-code as FreeCAD's Post command writes it for a job without a machine: the
    current post's export(), not export2(). The time it was written is left out."""
    p = Processor.PostProcessorFactory.get_post_processor(job, name)
    text = "\n".join(g for _, g in p.export())
    return "\n".join(line for line in text.splitlines() if "Output Time" not in line)


def refusal_by(poster, job, *args):
    try:
        poster(job, *args)
    except Exception as e:
        return str(e)
    return None


def cuts(gcode, labels):
    """{op label: [(x, y, z)]} of the feed moves and drill points under each op's comment."""
    points, cur, op = {}, {}, None
    named = {label.lower(): label for label in labels}
    for line in gcode.splitlines():
        t = line.strip()
        if t.startswith("(") and t[1:-1].lower() in named:
            op = named[t[1:-1].lower()]
            continue
        words = t.split()
        if not words or t.startswith("("):
            continue
        for w in words[1:] if words[0][0] in "GMN" else words:
            if w[0] in "XYZ":
                try:
                    cur[w[0]] = float(w[1:])
                except ValueError:
                    pass
        if op and words[0] in ("G1", "G2", "G3", "G81", "G82", "G83", "G73") and "Z" in cur:
            points.setdefault(op, []).append((cur.get("X", 0.0), cur.get("Y", 0.0), cur["Z"]))
    return points


def fixtures_while(gcode, label, others=()):
    """{work offset: [cut points]} for the operation label, until the comment of one of the
    others (the job's other operations): the G54-G59 word is modal."""
    import re

    names = {name.lower() for name in others} | {label.lower()}
    found, cur, fixture, active = {}, {}, None, False
    for line in gcode.splitlines():
        t = line.strip()
        if t.startswith("("):  # some posts write comments in capitals
            if t[1:-1].lower() in names:
                active = t[1:-1].lower() == label.lower()
            continue
        words = t.split()
        for w in words:
            if re.fullmatch(r"G5[4-9](\.\d)?", w):
                fixture = w
            elif w[0] in "XYZ":
                try:
                    cur[w[0]] = float(w[1:])
                except ValueError:
                    pass
        if active and words and words[0] in ("G1", "G2", "G3", "G81", "G82", "G83", "G73") and "Z" in cur:
            found.setdefault(fixture, []).append((cur.get("X", 0.0), cur.get("Y", 0.0), cur["Z"]))
    return found


def bounds(pts):
    """(xmin, xmax, ymin, ymax, zmin, zmax)"""
    return tuple(round(f(p[i] for p in pts), 3) for i in range(3) for f in (min, max))


def near(a, b, tol=1e-3):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


def same_path(a, b, tol=1e-3):
    """Two lists of cut points: the same points, in the same order."""
    return len(a) == len(b) and all(near(p, q, tol) for p, q in zip(a, b))


def refusal(job, name="linuxcnc"):
    try:
        post(job, name)
    except Exception as e:
        return str(e)
    return None


def b_axis_machine():
    """A VMC with a B axis turning the table about Y, indexed by dynamic work offsets."""
    from Machine.models.machine import AxisRole, Machine, RotaryAxis, RotationStrategy

    m = Machine(name="VMC with B axis")
    m.rotary_axes["B"] = RotaryAxis(
        name="B",
        rotation_vector=Vector(0, 1, 0),
        min_limit=-360,
        max_limit=360,
        role=AxisRole.TABLE_ROTARY,
        parent=None,
        sequence=0,
    )
    m.kinematics.rotation_strategy = RotationStrategy.DWO
    m.output.output_header = False
    return m


def post_on(job, machine, retract=True):
    """The job's G-code from FreeCAD's Haas post on machine, with its Pre-Rotary Move
    (G53 G0 Z0), or with none."""
    p = Processor.PostProcessorFactory.get_post_processor(job, "haas")
    p.reinitialize()
    p._machine = machine
    properties = machine.postprocessor_properties
    saved = dict(properties)
    if not retract:
        properties["pre_rotary_move"] = ""  # export2 takes the post's values from the machine
    try:
        return "\n".join(g for _, g in p.export2())
    finally:
        properties.clear()
        properties.update(saved)


def refusal_on(job, machine, retract=True):
    try:
        post_on(job, machine, retract)
    except Exception as e:
        return str(e)
    return None


def unhooked_post(job, poster=None):
    """The post with CAM WCS's hooks taken out again."""
    saved = {}
    for cls, names in hooks.POST_NEEDS.items():
        owner = getattr(Processor, cls)
        for n in names:
            current = owner.__dict__.get(n)
            fn = current.__func__ if isinstance(current, staticmethod) else current
            original = getattr(fn, "_cam_wcs_original", None)
            if original is not None:
                saved[(owner, n)] = current
                setattr(owner, n, staticmethod(original) if isinstance(current, staticmethod) else original)
    try:
        return (poster or post)(job)
    finally:
        for (owner, n), current in saved.items():
            setattr(owner, n, current)


def main():
    check("hooks applied, none failed", not hooks.FAILED, str(hooks.FAILED))
    check(
        "the post is hooked",
        getattr(Processor.PostProcessor._expand_workplane_frames, "_cam_wcs_original", None) is not None,
    )

    doc = FreeCAD.newDocument("CamWcsTest")
    doc.UndoMode = 1
    part = add_part(doc)

    # --- Op1: the top, WCS parallel to the document's XY at the part's front-left top corner
    op1, m1 = make_job(doc, part, "Op1")
    pocket1 = pocket(op1, m1, "Op1 Pocket", face_at(m1, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    doc.recompute()
    check("a job without a WCS posts exactly as FreeCAD does", post(op1) == unhooked_post(op1))

    # another add-on that hooks CAM's modules with the same kind of import finder, without
    # this guard: the two must not ask each other for a module for ever
    import importlib.abc

    class Foreign(importlib.abc.MetaPathFinder):
        def find_spec(self, fullname, path, target=None):
            if fullname != "Path.Post.Processor":
                return None
            for finder in sys.meta_path:
                if isinstance(finder, Foreign) or getattr(finder, "find_spec", None) is None:
                    continue
                spec = finder.find_spec(fullname, path, target)
                if spec is not None:
                    return spec
            return None

    foreign = Foreign()
    sys.meta_path.insert(0, foreign)
    try:
        found = foreign.find_spec("Path.Post.Processor", sys.modules["Path.Post"].__path__) is not None
    except RecursionError:
        found = False
    finally:
        sys.meta_path.remove(foreign)
    check("another add-on's import finder of the same kind does not loop with CAM WCS's", found)
    check(
        "and so it does without a machine (FreeCAD's older posting)",
        post_plain(op1) == unhooked_post(op1, post_plain),
    )
    hooks.POST_STATE["ready"] = False
    check("with the post hooks not in place, a job without a WCS still posts", refusal(op1) is None)
    hooks.POST_STATE["ready"] = True

    corner = AT + Vector(0, 0, 30)
    job, plane, created = model.wcs_from_selection(doc, [Sel(m1, [vertex_at(m1, corner)])])
    doc.recompute()
    check("a vertex makes a new WCS on the right job", job == op1 and created, plane.Label)
    check("its origin is the vertex", (plane.Placement.Base - corner).Length < 1e-6, str(plane.Placement))
    check("the pocket follows the WCS", pocket1.Workplane == plane)
    hooks.POST_STATE["ready"] = False
    message = refusal(op1) or ""
    check("but a job with a WCS is refused", "CAM WCS cannot post" in message, message[:120])
    hooks.POST_STATE["ready"] = True
    planes = len(model.workplanes_of(op1))
    try:
        model.wcs_from_selection(
            doc,
            [Sel(m1, [face_at(m1, AT.z + 30), vertex_at(m1, corner), edge_between(m1, corner, corner - Vector(0, 0, 30))])],
            job=op1,
        )
        message = ""
    except model.Refusal as e:
        message = str(e)
    check(
        "an X edge across the face is refused, and leaves no work plane behind",
        "Z" in message and len(model.workplanes_of(op1)) == planes and model.wcs_of(op1) == plane,
        message,
    )
    g1 = post(op1)
    open(os.path.join(OUT, "op1.ngc"), "w").write(g1)
    b = bounds(cuts(g1, ["Op1 Pocket"])["Op1 Pocket"])
    check(
        "Op1 pocket posts from the corner: X 17.5..52.5 Y 22.5..57.5 Z down to -10",
        near(b, (17.5, 52.5, 22.5, 57.5, -10.0, b[5])) and b[5] <= 1e-6,
        str(b),
    )

    # --- Op2: flipped, WCS on the bottom face at the flipped part's front-left corner -------
    op2, m2, wcs2, pocket2, drill2 = build_op2(doc, part)
    r = wcs2.Placement.Rotation
    check(
        "the Op2 WCS faces down, X along the part, origin at the corner",
        r.multVec(Vector(0, 0, 1)).isEqual(Vector(0, 0, -1), 1e-6)
        and r.multVec(Vector(1, 0, 0)).isEqual(Vector(1, 0, 0), 1e-6)
        and (wcs2.Placement.Base - (AT + Vector(0, 80, 0))).Length < 1e-6,
        str(wcs2.Placement),
    )
    check("new operations start on the job's WCS", pocket2.Workplane == wcs2 and drill2.Workplane == wcs2)
    import Path.Op.Base as PathOp

    check(
        "an operation's defaults still return its job (CAM applies the setup sheet with it)",
        PathOp.ObjectOp.setDefaultValues(pocket2.Proxy, pocket2) == op2,
    )
    pocket2.ToolController = op2.Tools.Group[0]
    pocket2.Workplane = wcs2
    doc.recompute()
    check(
        "the part did not move",
        part.Placement.isSame(Placement(AT, Rotation()), 1e-9) and m2.Placement.isSame(m1.Placement, 1e-9),
    )

    g2 = post(op2)
    open(os.path.join(OUT, "op2.ngc"), "w").write(g2)
    c2 = cuts(g2, ["Op2 Pocket", "Op2 Drill"])
    b = bounds(c2["Op2 Pocket"])
    check(
        "Op2 pocket posts lying flat: X 32.5..67.5 Y 27.5..52.5 Z down to -8",
        near(b[:5], (32.5, 67.5, 27.5, 52.5, -8.0)),
        str(b),
    )
    drilled = sorted((round(x, 3), round(y, 3), round(z, 3)) for x, y, z in c2["Op2 Drill"])
    check(
        "Op2 holes at the flipped positions, 12 deep",
        drilled == sorted((x, y, -12.0) for x, y in ((10.0, 10.0), (10.0, 70.0), (90.0, 10.0), (90.0, 70.0))),
        str(drilled),
    )
    check(
        "no rotary words",
        not any(
            w[0] in "ABC" for line in g2.splitlines() if not line.strip().startswith("(") for w in line.split()[1:]
        ),
    )

    legacy = post(op2, "linuxcnc_legacy")
    open(os.path.join(OUT, "op2-legacy.ngc"), "w").write(legacy)
    cl = cuts(legacy, ["Op2 Pocket", "Op2 Drill"])
    check(
        "the legacy post agrees",
        "Op2 Pocket" in cl and near(bounds(cl["Op2 Pocket"])[:5], (32.5, 67.5, 27.5, 52.5, -8.0)),
        str(bounds(cl["Op2 Pocket"])) if "Op2 Pocket" in cl else legacy[:300],
    )
    plain = post_plain(op2)
    open(os.path.join(OUT, "op2-no-machine.ngc"), "w").write(plain)
    cp = cuts(plain, ["Op2 Pocket", "Op2 Drill"])
    check(
        "so does posting the job without a machine (FreeCAD's older posting)",
        set(cp) == set(c2) and all(near(bounds(cp[k]), bounds(c2[k])) for k in c2),
        str({k: bounds(v) for k, v in cp.items()}),
    )

    # --- a second vise: a plane parallel to the WCS with its own origin --------------------
    vise = PathWorkplane.createWorkplane(
        op2, label="Vise 2", placement=Placement(wcs2.Placement.Base + Vector(150, 0, 0), wcs2.Placement.Rotation)
    )
    pocket3 = pocket(op2, m2, "Vise2 Pocket", face_at(m2, AT.z + 8, small=1300), pocket2.ToolController)
    pocket3.Workplane = vise
    doc.recompute()
    message = refusal(op2) or ""
    check("a parallel plane with no Fixture is refused", "Fixture" in message and "Vise 2" in message, message[:160])
    vise.Fixture = "G54"
    message = refusal(op2) or ""
    check("a parallel plane sharing the WCS's work offset is refused", "of its own" in message, message[:160])
    wcs2.Fixture = "G54.1 P1"
    vise.Fixture = "g54.1  p01"
    message = refusal(op2) or ""
    check(
        "work offsets are compared as the control reads them: g54.1  p01 is the WCS's G54.1 P1",
        "of its own" in message and "G54.1 P1" in message,
        message[:200],
    )
    wcs2.Fixture = ""
    vise.Fixture = "G55"
    g3 = post(op2)
    open(os.path.join(OUT, "op2-vise.ngc"), "w").write(g3)
    lines = [line.strip() for line in g3.splitlines()]
    b = bounds(cuts(g3, ["Vise2 Pocket"]).get("Vise2 Pocket", [(0, 0, 0)]))
    check(
        "the vise op posts from its own origin under G55",
        set(fixtures_while(g3, "Vise2 Pocket", ["Op2 Pocket", "Op2 Drill"])) == {"G55"}
        and set(fixtures_while(g3, "Op2 Pocket", ["Op2 Drill", "Vise2 Pocket"])) == {"G54"}
        and near(b[:5], (32.5 - 150, 67.5 - 150, 27.5, 52.5, -8.0)),
        "%s %s" % (sorted(fixtures_while(g3, "Vise2 Pocket", ["Op2 Pocket", "Op2 Drill"])), b),
    )
    message = refusal(op2, "linuxcnc_legacy") or ""
    check("the legacy post refuses a plane's own origin", "legacy" in message, message[:160])
    message = refusal_by(post_plain, op2) or ""
    check(
        "so does posting without a machine, which selects no plane's work offset either",
        "without a machine" in message and "Vise 2" in message and "Output tab" in message,
        message[:220],
    )
    vise3 = PathWorkplane.createWorkplane(
        op2, label="Vise 3", placement=Placement(wcs2.Placement.Base + Vector(300, 0, 0), wcs2.Placement.Rotation)
    )
    vise3.Fixture = "G55"
    pocket5 = pocket(op2, m2, "Vise3 Pocket", face_at(m2, AT.z + 8, small=1300), pocket2.ToolController)
    pocket5.Workplane = vise3
    doc.recompute()
    message = refusal(op2) or ""
    check("one Fixture on two plane origins is refused", "both name Fixture G55" in message, message[:160])
    doc.removeObject(pocket5.Name)
    doc.removeObject(pocket3.Name)
    doc.recompute()
    wcs2.Fixture = "G55"
    message = refusal(op2, "linuxcnc_legacy") or ""
    check("a legacy post refuses the WCS's own Fixture", "legacy" in message and "G55" in message, message[:160])
    op2.Fixtures = ["G55"]
    message = refusal(op2, "linuxcnc_legacy")
    check("unless the job's work offset is that Fixture", message is None, message or "")
    op2.Fixtures = ["G54"]
    wcs2.Fixture = ""

    # --- refusals ---------------------------------------------------------------------------
    pocket2.Workplane = None
    doc.recompute()
    message = refusal(op2) or ""
    check("an operation with no work plane is refused in a flipped job", "no work plane" in message, message[:160])
    top = PathWorkplane.createWorkplane(op2, label="Top", placement=Placement(AT, Rotation()))
    pocket2.Workplane = top
    doc.recompute()
    message = refusal(op2) or ""
    check("an operation tilted to the WCS is refused on 3-axis", "tilted" in message, message[:160])
    pocket2.Workplane = wcs2
    doc.recompute()

    # --- changing the WCS: the operations on it follow ------------------------------------
    other = PathWorkplane.createWorkplane(
        op2, label="Other", placement=Placement(wcs2.Placement.Base + Vector(5, 5, 0), wcs2.Placement.Rotation)
    )
    doc.openTransaction("Set WCS")
    model.set_wcs(op2, other)
    doc.commitTransaction()
    doc.recompute()
    check("operations on the old WCS follow the new one", pocket2.Workplane == other and drill2.Workplane == other)
    doc.undo()
    doc.recompute()
    check(
        "undo puts the WCS and the operations back",
        model.wcs_of(op2) == wcs2 and pocket2.Workplane == wcs2 and drill2.Workplane == wcs2,
    )

    # --- turned X: WCS parallel to the document's XY with X along the part's left edge ----
    turned, mt = make_job(doc, part, "Turned")
    left_back = AT + Vector(0, 80, 30)
    model.wcs_from_selection(
        doc, [Sel(mt, [vertex_at(mt, corner), edge_between(mt, corner, left_back)])], job=turned
    )
    pocket(turned, mt, "Turned Pocket", face_at(mt, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    doc.recompute()
    single = cuts(post(turned), ["Turned Pocket"])["Turned Pocket"]
    b = bounds(single)
    check(
        "an edge turns the WCS's X: X along the part's left edge",
        near(b[:5], (22.5, 57.5, -52.5, -17.5, -10.0)),
        str(b),
    )
    order = turned.OrderOutputBy
    turned.Fixtures = ["G54", "G55"]
    turned.OrderOutputBy = "Tool"
    doc.recompute()
    g5 = post(turned)
    open(os.path.join(OUT, "turned-two-fixtures.ngc"), "w").write(g5)
    lines = [line.strip() for line in g5.splitlines()]
    after = lines[lines.index("G55") + 1] if "G55" in lines else ""
    clearance = 1.0 + turned.SetupSheet.ClearanceHeightOffset.Value  # the stock's top is Z1 in the WCS
    check(
        "a later fixture's clearance move is in the WCS's Z",
        after.startswith("G0 Z") and abs(float(after[4:]) - clearance) < 1e-3,
        after,
    )
    each = fixtures_while(g5, "Turned Pocket")
    check(
        "each fixture's repetition cuts the one-fixture path, point by point (turned once, not twice)",
        set(each) == {"G54", "G55"} and all(same_path(each[f], single) for f in ("G54", "G55")),
        str({k: (len(v), bounds(v)) for k, v in each.items()}) + " one fixture: %d" % len(single),
    )
    turned.Fixtures = ["G54"]
    turned.OrderOutputBy = order
    doc.recompute()

    # --- Op3: an odd angle, the part clamped with its 32 degree bevel level -----------------
    op3, m3, wcs3, face3, pocket3 = build_op3(doc, part)
    r = wcs3.Placement.Rotation
    check(
        "the Op3 WCS lies on the bevel, X down it, origin at its top front corner",
        r.multVec(Vector(0, 0, 1)).isEqual(NORMAL, 1e-6)
        and r.multVec(Vector(1, 0, 0)).isEqual(SLOPE, 1e-6)
        and (wcs3.Placement.Base - (AT + Vector(BEVEL_X, 0, 30))).Length < 1e-6,
        str(wcs3.Placement),
    )
    g4 = post(op3)
    open(os.path.join(OUT, "op3.ngc"), "w").write(g4)
    c4 = cuts(g4, ["Op3 Face", "Op3 Pocket"])
    check(
        "Op3 posts as 3-axis code: no rotary words",
        not any(
            w[0] in "ABC" for line in g4.splitlines() if not line.strip().startswith("(") for w in line.split()[1:]
        ),
    )
    b = bounds(c4.get("Op3 Face", [(0, 0, 0)]))
    check("the facing stops on the bevel: lowest Z 0", abs(b[4]) < 1e-3 and b[5] > 1, str(b))
    middle = BEVEL_LENGTH / 2
    b = bounds(c4.get("Op3 Pocket", [(0, 0, 0)]))
    check(
        "the bevel pocket posts lying flat: X across the bevel, Y 22.5..57.5, Z down to -4",
        near(b[:5], (middle - 4.5, middle + 4.5, 22.5, 57.5, -4.0)),
        str(b),
    )
    c5 = cuts(post_plain(op3), ["Op3 Face", "Op3 Pocket"])
    check(
        "Op3 posts the same without a machine",
        set(c5) == set(c4) and all(near(bounds(c5[k]), bounds(c4[k])) for k in c4),
        str({k: bounds(v) for k, v in c5.items()}),
    )
    message = refusal_by(post2, op3, "opensbp")
    check("OpenSBP takes its arcs: a work plane's zero K words are left out", message is None, (message or "")[:200])

    # --- indexed: the bevel pocket on a plane tilted to a top WCS, a B axis indexing --------
    ix, mx = make_job(doc, part, "Indexed")
    model.wcs_from_selection(doc, [Sel(mx, [vertex_at(mx, AT + Vector(0, 0, 30))])], job=ix)
    wcs_ix = model.wcs_of(ix)
    top_ix = pocket(ix, mx, "Top Pocket", face_at(mx, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    bevel = PathWorkplane.createWorkplane(ix, label="Bevel", placement=wcs3.Placement)
    side_ix = pocket(ix, mx, "Bevel Pocket", faces_facing(mx, NORMAL)[1], top_ix.ToolController)
    side_ix.Workplane = bevel
    doc.recompute()
    side_ix.setExpression("StartDepth", None)
    side_ix.StartDepth = 0.0
    doc.recompute()
    flat = (middle - 4.5, middle + 4.5, 22.5, 57.5, -4.0)  # the bevel pocket lying flat, as in Op3
    b_axis = b_axis_machine()

    gi = post_on(ix, b_axis)
    open(os.path.join(OUT, "indexed-wcs-zero.ngc"), "w").write(gi)
    # from the WCS's zero: the bevel's origin, turned with the table (B -32 degrees)
    angle = math.radians(BEVEL_ANGLE)
    shift = (BEVEL_X * math.cos(angle), 0.0, BEVEL_X * math.sin(angle))
    want = (flat[0] + shift[0], flat[1] + shift[0], flat[2], flat[3], flat[4] + shift[2])
    from_wcs = fixtures_while(gi, "Bevel Pocket", ["Top Pocket"])
    b = bounds(from_wcs.get("G54", [(0, 0, 0)]))
    message = refusal_by(post_plain, ix) or ""
    check(
        "posted without a machine, a tilted plane is refused: that posting indexes nothing",
        "without a machine" in message and "cannot index" in message and "Bevel" in message,
        message[:220],
    )
    check(
        "a tilted plane without a Fixture indexes from the WCS's zero, under the WCS's work offset",
        set(from_wcs) == {"G54"} and near(b[:5], want),
        "%s %s want %s" % (sorted(from_wcs), b, tuple(round(v, 3) for v in want)),
    )
    bevel.Fixture = "G55"
    doc.recompute()
    gi = post_on(ix, b_axis)
    open(os.path.join(OUT, "indexed-own-offset.ngc"), "w").write(gi)
    own = fixtures_while(gi, "Bevel Pocket", ["Top Pocket"])
    b = bounds(own.get("G55", [(0, 0, 0)]))
    check(
        "with a Fixture of its own it indexes from its own origin, under that work offset",
        set(own) == {"G55"}
        and near(b[:5], flat)
        and set(fixtures_while(gi, "Top Pocket", ["Bevel Pocket"])) == {"G54"},
        "%s %s" % (sorted(own), b),
    )
    bevel.Fixture = "G54"
    doc.recompute()
    message = refusal_on(ix, b_axis) or ""
    check(
        "a tilted plane away from the WCS origin on the WCS's work offset is refused",
        "Bevel" in message and "of its own" in message,
        message[:200],
    )
    bevel.Fixture = "G55"
    vise_ix = PathWorkplane.createWorkplane(
        ix, label="Vise B", placement=Placement(wcs_ix.Placement.Base + Vector(0, 100, 0), wcs_ix.Placement.Rotation)
    )
    vise_ix.Fixture = "G55"
    top_ix.Workplane = vise_ix
    doc.recompute()
    message = refusal_on(ix, b_axis) or ""
    check(
        "a tilted plane and a parallel one with two zeros on one Fixture are refused",
        "both name Fixture G55" in message,
        message[:200],
    )
    # the WCS names a work offset of its own; the job's still have the WCS origin as their zero
    bevel.Fixture = ""
    wcs_ix.Fixture = "G56"
    ix.Fixtures = ["G54", "G55"]
    doc.recompute()
    message = refusal_on(ix, b_axis) or ""
    check(
        "a plane with its own origin cannot take one of the job's work offsets, whatever the WCS names",
        "Vise B" in message and "G55" in message and "of its own" in message,
        message[:200],
    )
    wcs_ix.Fixture = ""
    top_ix.Workplane = wcs_ix
    doc.recompute()

    # a fixture change runs where the rotaries are: here, turned for the bevel
    order = ix.OrderOutputBy
    ix.OrderOutputBy = "Fixture"
    doc.recompute()
    g6 = post_on(ix, b_axis)
    open(os.path.join(OUT, "indexed-two-fixtures.ngc"), "w").write(g6)
    lines = [line.strip() for line in g6.splitlines()]
    at = lines.index("G55") if "G55" in lines else len(lines)
    upto = next((i for i in range(at + 1, len(lines)) if lines[i].startswith("(")), len(lines))
    between = lines[at + 1 : upto]
    retract = between.index("G53 G0 Z0") if "G53 G0 Z0" in between else None
    check(
        "a fixture change with the table turned moves to no height from the WCS; the Pre-Rotary "
        "Move brings the tool clear",
        retract is not None and not any(re.match(r"G0+ Z", line) for line in between[:retract]),
        str(between),
    )
    message = refusal_on(ix, b_axis, retract=False) or ""
    check(
        "without a Pre-Rotary Move such a fixture change is refused",
        "Pre-Rotary Move" in message and "G55" in message and "Bevel Pocket" in message,
        message[:200],
    )
    ix.Fixtures = ["G54"]
    ix.OrderOutputBy = order
    doc.recompute()

    # --- saved and opened again --------------------------------------------------------------
    path = os.path.join(OUT, "cam_wcs_test.FCStd")
    doc.saveAs(path)
    before = post(op2)
    label = wcs2.Label
    FreeCAD.closeDocument(doc.Name)
    doc = FreeCAD.openDocument(path)
    op2 = doc.getObjectsByLabel("Op2")[0]
    check("the WCS is kept in the file", model.wcs_of(op2) is not None and model.wcs_of(op2).Label == label)
    check("and posts the same after opening", post(op2) == before)


try:
    main()
except Exception:
    traceback.print_exc()
    RESULTS.append(("exception", False))
failed = [n for n, ok in RESULTS if not ok]
print("%d pass, %d fail" % (len(RESULTS) - len(failed), len(failed)), flush=True)
os._exit(1 if failed else 0)
