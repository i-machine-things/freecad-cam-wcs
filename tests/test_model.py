# SPDX-License-Identifier: LGPL-2.1-or-later
"""Headless tests for CAM WCS, against the G-code FreeCAD's own posts write. Run with
tests/run_tests.sh, which installs the add-on in a throwaway profile."""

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
    BAR_AT,
    BEVEL_LENGTH,
    BEVEL_X,
    NORMAL,
    SLOPE,
    Sel,
    add_part,
    build_op2,
    build_indexed,
    build_op3,
    fourth_axis,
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


def post(job, name="linuxcnc", on=None):
    """The job's G-code from FreeCAD's post name; on: the machine (a plain 3-axis one)."""
    p = Processor.PostProcessorFactory.get_post_processor(job, name)
    if not name.endswith("_legacy"):
        p.reinitialize()
        p._machine = on or machine()
        return "\n".join(g for _, g in p.export2())
    return "\n".join(g for _, g in p.export())


def indexed(gcode, labels):
    """{op label: (A positions while it cuts, its cut points)}: the A word is modal."""
    found, cur, a, op = {}, {}, 0.0, None
    named = {label.lower(): label for label in labels}
    for line in gcode.splitlines():
        t = line.strip()
        if t.startswith("(") and t[1:-1].lower() in named:
            op = named[t[1:-1].lower()]
            continue
        words = t.split()
        if not words or t.startswith("("):
            continue
        for w in words:
            if w[0] == "A":
                a = round(float(w[1:]), 3)
            elif w[0] in "XYZ":
                try:
                    cur[w[0]] = float(w[1:])
                except ValueError:
                    pass
        if op and words[0] in ("G1", "G2", "G3", "G81", "G82", "G83", "G73") and "Z" in cur:
            angles, pts = found.setdefault(op, (set(), []))
            angles.add(a)
            pts.append((cur.get("X", 0.0), cur.get("Y", 0.0), cur["Z"]))
    return found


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
    check("one Fixture on two plane origins is refused", "both on work offset G55" in message, message[:160])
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
    check(
        "an operation on a plane turned from the WCS, with no work offset of its own, is refused",
        "work offset of its own" in message,
        message[:160],
    )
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
    model.set_wcs(op2, other)
    model.set_wcs(op2, wcs2)
    check(
        "and so does picking the old WCS again: the plane not in use gives the operations back",
        model.wcs_of(op2) == wcs2 and pocket2.Workplane == wcs2 and drill2.Workplane == wcs2 and other.Fixture == "",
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

    # --- 3.5D: one job on a 4th axis, each toolpath on its own plane, each plane on a work
    # offset of its own. Rotation strategy None: the work offset holds the rotary's position and
    # the plane's zero (set at the machine); the program never positions the rotary: each index
    # is G0 G55 A0.000
    from Machine.models.machine import RotationStrategy

    def fourth(strategy=RotationStrategy.NONE, axis="A"):
        return fourth_axis(strategy, axis)

    def index_moves(gcode, axis="A"):
        return [line.strip() for line in gcode.splitlines() if re.match(r"G0 G5\S* .*%s-?\d" % axis, line.strip())]

    def refusal_of(job, *args):
        try:
            post(job, *args)
        except Exception as e:
            return str(e)
        return None

    job4, m4, wcs4, top4, side4, holes4 = build_indexed(doc)
    front_plane, back_plane = side4.Workplane, holes4.Workplane
    check(
        "the Workplan names each operation's plane, its turn and its work offset",
        [model.plane_summary(job4, op) for op in (top4, side4, holes4)]
        == ["Indexed WCS (WCS, G54)", "Indexed Front (X+90°, G55)", "Indexed Back (X-90°, G56)"],
        str([model.plane_summary(job4, op) for op in (top4, side4, holes4)]),
    )
    check("an index plane is made once", model.index_plane(job4, 450) == front_plane)
    labels4 = ["Top Pocket", "Side Pocket", "Side Drill"]
    haas = post(job4, "haas", fourth())
    open(os.path.join(OUT, "indexed-haas.ngc"), "w").write(haas)
    lines = [line.strip() for line in haas.splitlines()]
    moves = index_moves(haas)
    check(
        "each index is one line, its work offset and the rotary at 0",
        moves == ["G0 G54 A0.000", "G0 G55 A0.000", "G0 G56 A0.000"]
        and not any(re.search(r"\bA-?[1-9]", line) for line in lines if not line.startswith("(")),
        str(moves),
    )
    check(
        "after the machine's pre-rotary move, with nothing of the control's around it",
        all(lines[lines.index(move) - 1] == "G53 G0 Z0" for move in moves)
        and "G254" not in lines and "G255" not in lines
        and not any(line in ("G55", "G56") for line in lines),
        str([lines[lines.index(move) - 1] for move in moves]),
    )
    under = {k: set(fixtures_while(haas, k, [o for o in labels4 if o != k])) for k in labels4}
    check(
        "each face is cut under its own work offset",
        under == {"Top Pocket": {"G54"}, "Side Pocket": {"G55"}, "Side Drill": {"G56"}},
        str(under),
    )
    got = cuts(haas, labels4)
    b = bounds(got["Top Pocket"])
    check("top pocket: X 12.5..37.5 Y -5.5..5.5 down to Z16", near(b[:5], (12.5, 37.5, -5.5, 5.5, 16.0)), str(b))
    b = bounds(got["Side Pocket"])
    check(
        "front pocket, from its plane's zero: X 52.5..77.5 Y -5.5..5.5 down to Z16",
        near(b[:5], (52.5, 77.5, -5.5, 5.5, 16.0)),
        str(b),
    )
    drilled = sorted({(round(x, 3), round(y, 3) + 0.0, round(z, 3)) for x, y, z in got["Side Drill"]})
    check("back holes: X 95 and 105, Y0, Z10", drilled == [(95.0, 0.0, 10.0), (105.0, 0.0, 10.0)], str(drilled))

    plain = post(job4, "haas")
    check(
        "a machine without a rotary writes the same: the turn of the planes names it (A)",
        plain == haas,
        str(index_moves(plain)),
    )
    fanuc = post(job4, "fanuc", fourth())
    open(os.path.join(OUT, "indexed-fanuc.ngc"), "w").write(fanuc)
    got_f = cuts(fanuc, labels4)
    check(
        "Fanuc: the same index lines and cuts",
        index_moves(fanuc) == moves and all(near(bounds(got_f[k]), bounds(got[k])) for k in labels4),
        str(index_moves(fanuc)),
    )

    offset = front_plane.AttachmentOffset
    front_plane.AttachmentOffset = Placement(Vector(0, -20, 0), offset.Rotation)  # its zero on the face
    doc.recompute()
    b = bounds(cuts(post(job4, "haas", fourth()), labels4)["Side Pocket"])
    check(
        "a plane posts from its own zero: the front face is Z0, the pocket floor Z-4",
        near(b[:5], (52.5, 77.5, -5.5, 5.5, -4.0)),
        str(b),
    )
    front_plane.AttachmentOffset = Placement(offset.Base, offset.Rotation.multiply(Rotation(Vector(0, 0, 1), 90)))
    doc.recompute()
    b = bounds(cuts(post(job4, "haas", fourth()), labels4)["Side Pocket"])
    check(
        "a plane with its X turned is written in the machine's axes all the same",
        near(b[:5], (52.5, 77.5, -5.5, 5.5, 16.0)),
        str(b),
    )
    front_plane.AttachmentOffset = offset
    doc.recompute()

    back_plane.Fixture = "G55"
    message = refusal_of(job4, "haas", fourth()) or ""
    check("two planes on one work offset are refused", "both on work offset G55" in message, message[:140])
    back_plane.Fixture = "G54"
    message = refusal_of(job4, "haas", fourth()) or ""
    check("a plane on the WCS's work offset (B0) is refused", "home position" in message, message[:140])
    back_plane.Fixture = ""
    message = refusal_of(job4, "haas", fourth()) or ""
    check("a turned plane without a work offset of its own is refused", "work offset of its own" in message, message[:140])
    back_plane.Fixture = "G56"
    side_plane = PathWorkplane.createWorkplane(
        job4, label="About Y", placement=wcs4.Placement.multiply(Placement(Vector(), Rotation(Vector(0, 1, 0), 90)))
    )
    side_plane.Fixture = "G57"
    model.set_plane([side4], side_plane)
    doc.recompute()
    message = refusal_of(job4, "haas", fourth()) or ""
    check("a face the A axis cannot turn up is refused", "cannot turn" in message, message[:140])
    model.set_plane([side4], front_plane)
    doc.removeObject(side_plane.Name)
    doc.recompute()

    wcs4.AttachmentOffset = Placement(Vector(5, 0, 0), Rotation())
    doc.recompute()
    check(
        "an index plane follows the WCS",
        (front_plane.Placement.Base - wcs4.Placement.Base).Length < 1e-6
        and (wcs4.Placement.Base - (BAR_AT + Vector(5, 0, 0))).Length < 1e-6,
        str(front_plane.Placement),
    )
    wcs4.AttachmentOffset = Placement()
    doc.recompute()

    # --- rotation strategy DWO: the post programs the rotary from the WCS, the control applies
    # its center of rotation; every work offset set with the rotary at 0
    dwo = fourth(RotationStrategy.DWO)
    haas_dwo = post(job4, "haas", dwo)
    open(os.path.join(OUT, "indexed-haas-dwo.ngc"), "w").write(haas_dwo)
    got_d = indexed(haas_dwo, labels4)
    lines = [line.strip() for line in haas_dwo.splitlines()]
    a_front, a_back = got_d["Side Pocket"][0], got_d["Side Drill"][0]
    check(
        "DWO: the front and back a quarter turn either way (FreeCAD's solver alone gives A-90 twice)",
        got_d["Top Pocket"][0] == {0.0}
        and len(a_front) == 1 and len(a_back) == 1
        and abs(abs(min(a_front)) - 90) < 1e-3 and min(a_front) == -min(a_back),
        "front %s back %s" % (a_front, a_back),
    )
    moves = index_moves(haas_dwo)
    check(
        "DWO: each index one line with its work offset and its angle",
        moves == ["G0 G54 A0.000", "G0 G55 A%.3f" % min(a_front), "G0 G56 A%.3f" % min(a_back)],
        str(moves),
    )
    turned_up = lines.index(moves[1])
    check(
        "DWO on Haas: the dynamic work offset off for the move and on after it",
        lines[turned_up - 1] == "G255" and lines[turned_up + 1] == "G254" and lines[turned_up - 2] != "G55",
        str(lines[turned_up - 3 : turned_up + 2]),
    )
    check(
        "DWO: each face from its own zero, the same coordinates",
        all(near(bounds(got_d[k][1]), bounds(got[k])) for k in labels4),
    )
    fanuc_dwo = post(job4, "fanuc", dwo)
    check(
        "DWO on Fanuc: the same lines, nothing around them",
        index_moves(fanuc_dwo) == moves and "G254" not in fanuc_dwo,
        str(index_moves(fanuc_dwo)),
    )
    front_plane.Fixture = ""
    wcs4.Fixture = "G57"
    moves = index_moves(post(job4, "haas", dwo))
    check(
        "DWO: a plane without a work offset of its own is cut under the WCS's",
        moves == ["G0 G57 A0.000", "G0 G57 A%.3f" % min(a_front), "G0 G56 A%.3f" % min(a_back)],
        str(moves),
    )
    front_plane.Fixture = "G55"
    wcs4.Fixture = ""
    twp = post(job4, "haas", fourth(RotationStrategy.TWP))
    check("TWP posts as FreeCAD writes it: the plane declared to the control", "G268" in twp)
    message = refusal_of(job4, "haas", fourth(RotationStrategy.POST_TRANSFORM)) or ""
    check("post transform stays refused, as FreeCAD refuses it", "post-transform" in message, message[:120])

    # --- work offsets as the Planes Manager sets them -------------------------------------------
    def offset_refusal(plane, word):
        try:
            model.set_offset(job4, plane, word)
        except model.Refusal as e:
            return str(e)
        return None

    check("the WCS's work offset (B0) is refused for another plane", "home position" in (offset_refusal(back_plane, "G54") or ""))
    check("one taken by a plane with another zero is refused", "already the work offset of Indexed Front" in (offset_refusal(back_plane, "G55") or ""))
    check("a word that is not a work offset is refused", "not a work offset" in (offset_refusal(back_plane, "G60") or ""))
    check("a free one is set, written as a work offset", model.set_offset(job4, back_plane, "g54.1p2") == "G54.1 P2" and back_plane.Fixture == "G54.1 P2")
    model.set_offset(job4, back_plane, "G56")
    mk, mm = make_job(doc, part, "MakeWcs")
    model.wcs_from_selection(doc, [Sel(mm, [vertex_at(mm, corner)])], job=mk)
    turned_plane = model.index_plane(mk, 90, "Y")
    check("a new index plane takes the next work offset", turned_plane.Fixture == "G55", turned_plane.Fixture)
    model.make_wcs(mk, turned_plane)
    check(
        "Make WCS: that plane is the home position, on the job's work offset",
        model.wcs_of(mk) == turned_plane and turned_plane.Fixture == "" and model.wcs_offset(mk) == "G54",
    )

    # --- the same on a B axis: the bar along Y, index planes about the WCS's Y ---------------
    job5, _, _, top5, side5, holes5 = build_indexed(doc, axis="Y")  # labels made unique: ...001
    check(
        "about Y the planes are Right and Left",
        [model.plane_summary(job5, op) for op in job5.Operations.Group]
        == ["Indexed B WCS (WCS, G54)", "Indexed B Right (Y+90°, G55)", "Indexed B Left (Y-90°, G56)"],
        str([model.plane_summary(job5, op) for op in job5.Operations.Group]),
    )
    # a wrong pick for the WCS is put right by picking the old one again
    wcs5, right5, left5 = model.wcs_of(job5), side5.Workplane, holes5.Workplane

    def state5():
        return [op.Workplane.Name for op in (top5, side5, holes5)], [p.Fixture for p in (wcs5, right5, left5)]

    before5 = state5()
    model.make_wcs(job5, right5)
    check(
        "Make WCS on a plane in use: every operation keeps its plane, the old WCS takes its work offset",
        model.wcs_of(job5) == right5 and state5() == (before5[0], ["G55", "", "G56"]),
        str(state5()),
    )
    model.make_wcs(job5, wcs5)
    check(
        "and making the old one the WCS again puts it all back",
        model.wcs_of(job5) == wcs5 and state5() == before5,
        str(state5()),
    )
    check(
        "the planes read as before",
        [model.plane_summary(job5, op) for op in job5.Operations.Group]
        == ["Indexed B WCS (WCS, G54)", "Indexed B Right (Y+90°, G55)", "Indexed B Left (Y-90°, G56)"],
        str([model.plane_summary(job5, op) for op in job5.Operations.Group]),
    )
    gb = post(job5, "haas", fourth(axis="B"))  # rotation strategy None: B0
    open(os.path.join(OUT, "indexed-b-haas.ngc"), "w").write(gb)
    moves = index_moves(gb, "B")
    check(
        "B: G0 G54 B0, G0 G55 B0, G0 G56 B0: the offsets hold the turns",
        moves == ["G0 G54 B0.000", "G0 G55 B0.000", "G0 G56 B0.000"],
        str(moves),
    )
    got_b = cuts(gb, [top5.Label, side5.Label, holes5.Label])
    b = bounds(got_b[side5.Label])
    check("right pocket, turned up: X -5.5..5.5 Y 52.5..77.5 down to Z16", near(b[:5], (-5.5, 5.5, 52.5, 77.5, 16.0)), str(b))
    drilled = sorted({(round(x, 3) + 0.0, round(y, 3), round(z, 3)) for x, y, z in got_b[holes5.Label]})
    check("left holes, turned up: Y 95 and 105 on the axis, Z10", drilled == [(0.0, 95.0, 10.0), (0.0, 105.0, 10.0)], str(drilled))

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
