# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless tests for CAM WCS, against the G-code FreeCAD's own posts write. Run with
tests/run_tests.sh, which installs the add-on in a throwaway profile."""

import os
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


def cuts(gcode, labels):
    """{op label: [(x, y, z)]} of the feed moves and drill points under each op's comment."""
    points, cur, op = {}, {}, None
    for line in gcode.splitlines():
        t = line.strip()
        if t.startswith("(") and t[1:-1] in labels:
            op = t[1:-1]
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

    names = set(others) | {label}
    found, cur, fixture, active = {}, {}, None, False
    for line in gcode.splitlines():
        t = line.strip()
        if t.startswith("("):
            if t[1:-1] in names:
                active = t[1:-1] == label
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


def refusal(job, name="linuxcnc"):
    try:
        post(job, name)
    except Exception as e:
        return str(e)
    return None


def unhooked_post(job):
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
        return post(job)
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
    b = bounds(cuts(post(turned), ["Turned Pocket"])["Turned Pocket"])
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
        "each fixture's repetition is cut alike (turned once, not twice)",
        set(each) == {"G54", "G55"} and bounds(each["G54"]) == bounds(each["G55"]),
        str({k: bounds(v) for k, v in each.items()}),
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
