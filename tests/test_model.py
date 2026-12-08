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
    BAR_AT,
    BEVEL_ANGLE,
    BEVEL_DROP,
    BEVEL_LENGTH,
    BEVEL_X,
    NORMAL,
    PLATE_AT,
    SLOPE,
    Sel,
    add_part,
    add_plate,
    build_op2,
    build_indexed,
    build_op3,
    fourth_axis,
    edge_between,
    element,
    face_at,
    faces_facing,
    holes,
    make_job,
    pocket,
    rim,
    vertex_at,
    wall,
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

    # --- a plane from selection, for the Workplan tab's "New from Selection": as Setup's makes
    # the WCS, but not made the WCS, on a work offset of its own, its axes the WCS's ----------
    import Part

    X, Z = Vector(1, 0, 0), Vector(0, 0, 1)
    before_planes = len(model.workplanes_of(op1))
    front_sub = faces_facing(m1, Vector(0, -1, 0))[0]
    front_face = m1.Shape.getElement(front_sub)
    pj, front_plane = model.plane_from_selection(doc, [Sel(m1, [front_sub])], job=op1)
    doc.recompute()
    check(
        "a face makes a new plane on it, not the WCS, on the next work offset",
        pj == op1 and front_plane != plane and model.wcs_of(op1) == plane
        and len(model.workplanes_of(op1)) == before_planes + 1 and front_plane.Fixture == "G55",
        "%s, %s" % (front_plane.Label, front_plane.Fixture),
    )
    check(
        "its Z is the face's normal, its origin the face's centre",
        front_plane.Placement.Rotation.multVec(Z).isEqual(Vector(0, -1, 0), 1e-6)
        and (front_plane.Placement.Base - front_face.CenterOfMass).Length < 1e-6,
        str(front_plane.Placement),
    )
    check(
        "its axes are the WCS's turned the way Add Index Plane turns them for that face (a quarter about X)",
        model.relative(plane, front_plane.Placement).Rotation.isSame(Rotation(X, 90), 1e-6),
        str(model.relative(plane, front_plane.Placement)),
    )
    delta = front_plane.AttachmentOffset
    check(
        "like an index plane, it is attached to the base WCS with the delta from it as its offset: the quarter "
        "about X, the face's centre in the WCS's axes",
        front_plane.MapMode == "ObjectXY" and front_plane.AttachmentSupport[0][0] == plane
        and delta.Rotation.isSame(Rotation(X, 90), 1e-9)
        and (delta.Base - plane.Placement.inverse().multVec(front_face.CenterOfMass)).Length < 1e-6,
        "%s on %s" % (delta, front_plane.AttachmentSupport),
    )
    check(
        "and it is named by that turn, as Add Index Plane names its planes: Front",
        front_plane.Label.endswith(" Front") and model.delta_label(Rotation(X, 90)) == "Front",
        front_plane.Label,
    )
    kept = model.relative(plane, front_plane.Placement)
    wcs_offset = plane.AttachmentOffset
    plane.AttachmentOffset = Placement(wcs_offset.Base + Vector(5, 3, 0), wcs_offset.Rotation)
    doc.recompute()
    check(
        "it follows the WCS: moving the WCS moves it, and the delta from the WCS stays",
        (front_plane.Placement.Base - front_face.CenterOfMass - Vector(5, 3, 0)).Length < 1e-6
        and model.relative(plane, front_plane.Placement).isSame(kept, 1e-9),
        str(front_plane.Placement),
    )
    plane.AttachmentOffset = wcs_offset
    doc.recompute()
    objects = len(doc.Objects)
    _, again = model.plane_from_selection(doc, [Sel(m1, [front_sub])], job=op1)
    check(
        "the same selection again gives the same plane, and leaves nothing behind",
        again == front_plane and len(model.workplanes_of(op1)) == before_planes + 1 and len(doc.Objects) == objects,
        "%d objects, was %d" % (len(doc.Objects), objects),
    )
    right_sub = faces_facing(m1, Vector(1, 0, 0))[0]
    right_face = m1.Shape.getElement(right_sub)
    edge = next(e for e in right_face.Edges if isinstance(e.Curve, (Part.Line, Part.LineSegment)))
    a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    _, right_plane = model.plane_from_selection(
        doc, [Sel(m1, [right_sub, vertex_at(m1, a), edge_between(m1, a, b)])], job=op1
    )
    doc.recompute()
    rr = right_plane.Placement.Rotation
    check(
        "a face with a vertex and an edge: the origin is the vertex, X runs along the edge away from it",
        right_plane.Fixture == "G56" and (right_plane.Placement.Base - a).Length < 1e-6
        and rr.multVec(X).isEqual((b - a).normalize(), 1e-6) and rr.multVec(Z).isEqual(X, 1e-6)
        and right_plane.Label.endswith(" Right"),
        str(right_plane.Placement),
    )

    far = max(m1.Shape.Vertexes, key=lambda v: (v.Point - corner).Length).Point
    _, parallel = model.plane_from_selection(doc, [Sel(m1, [vertex_at(m1, far)])], job=op1)
    doc.recompute()
    check(
        "a vertex alone makes a plane parallel to the WCS there, on the next work offset",
        parallel.Fixture == "G57" and (parallel.Placement.Base - far).Length < 1e-6
        and model.is_parallel(model.relative(plane, parallel.Placement))
        and parallel.Placement.Rotation.isSame(plane.Placement.Rotation, 1e-9)
        and model.wcs_of(op1) == plane,
        "%s %s" % (parallel.Fixture, parallel.Placement),
    )
    check(
        "it is attached to the WCS, as an index plane is, so that it follows it; no turn from it, so it is a Plane",
        parallel.MapMode == "ObjectXY" and parallel.AttachmentSupport[0][0] == plane
        and parallel.AttachmentOffset.Rotation.isSame(Rotation(), 1e-9) and parallel.Label.endswith(" Plane"),
        "%s %s %s" % (parallel.MapMode, parallel.AttachmentSupport, parallel.Label),
    )
    _, same_vertex = model.plane_from_selection(doc, [Sel(m1, [vertex_at(m1, far)])], job=op1)
    check("the same vertex again gives the same plane", same_vertex == parallel)
    _, at_wcs = model.plane_from_selection(doc, [Sel(m1, [vertex_at(m1, corner)])], job=op1)
    check("the WCS's own vertex, with no edge, is the WCS itself: no new plane", at_wcs == plane)
    along_y = next(
        e for e in m1.Shape.Edges
        if isinstance(e.Curve, (Part.Line, Part.LineSegment))
        and any((v.Point - corner).Length < 1e-6 for v in e.Vertexes)
        and abs((e.Vertexes[-1].Point - e.Vertexes[0].Point).normalize().y) > 1 - 1e-9
    )
    ends = (along_y.Vertexes[0].Point, along_y.Vertexes[-1].Point)
    other_end = ends[0] if (ends[1] - corner).Length < 1e-6 else ends[1]  # the end that is not the WCS's
    _, turned = model.plane_from_selection(
        doc, [Sel(m1, [vertex_at(m1, corner), edge_between(m1, *ends)])], job=op1
    )
    doc.recompute()
    check(
        "a vertex and an edge: parallel to the WCS, its X turned about Z to the edge",
        model.is_parallel(model.relative(plane, turned.Placement))
        and turned.Placement.Rotation.multVec(X).isEqual(
            ((ends[1] - ends[0]) if (ends[0] - corner).Length < 1e-6 else (ends[0] - ends[1])).normalize(), 1e-6
        )
        and (turned.Placement.Base - corner).Length < 1e-6
        and turned.Label.endswith(" Z+90°") and abs(turned.AttachmentOffset.Rotation.Angle - math.pi / 2) < 1e-9,
        "%s %s" % (turned.Label, turned.Placement),
    )
    planes_now, objects_now = len(model.workplanes_of(op1)), len(doc.Objects)
    vertical = edge_between(m1, corner, corner - Vector(0, 0, 30))
    try:
        model.plane_from_selection(doc, [Sel(m1, [vertex_at(m1, far), vertical])], job=op1)
        message = ""
    except model.Refusal as e:
        message = str(e)
    check(
        "an X edge along the plane's Z is refused, and leaves no plane behind",
        "Z" in message and len(model.workplanes_of(op1)) == planes_now and len(doc.Objects) == objects_now,
        message,
    )
    for what, selection in (
        ("two faces", [Sel(m1, [front_sub, right_sub])]),
        ("nothing", []),
        ("an edge alone", [Sel(m1, [edge_between(m1, *ends)])]),
    ):
        message = ""
        try:
            model.plane_from_selection(doc, selection, job=op1)
        except model.Refusal as e:
            message = str(e)
        check("%s is refused with the how-to" % what, message == model.PLANE_HOWTO, message)
    real_next = model.next_fixture
    model.next_fixture = lambda job: None
    try:
        for what, selection in (("a face", [Sel(m1, [faces_facing(m1, Vector(-1, 0, 0))[0]])]), ("a vertex", [Sel(m1, [vertex_at(m1, other_end)])])):
            message = ""
            try:
                model.plane_from_selection(doc, selection, job=op1)
            except model.Refusal as e:
                message = str(e)
            check(
                "with every work offset in use, %s is refused and leaves no plane behind" % what,
                "work offset" in message and len(model.workplanes_of(op1)) == planes_now and len(doc.Objects) == objects_now,
                message,
            )
    finally:
        model.next_fixture = real_next

    # a work plane picked in the tree with the face, or Origin at the WCS origin ticked: the
    # plane on the WCS's origin turned to the face, as Add Index Plane makes it
    _, on_origin = model.plane_from_selection(doc, [Sel(m1, [front_sub]), Sel(plane, [])], job=op1)
    doc.recompute()
    check(
        "a face with the WCS picked in the tree: a plane on the WCS's origin turned to the face, on the next work "
        "offset; Add Index Plane's plane for a quarter about X",
        on_origin not in (plane, front_plane) and on_origin.Fixture == "G59"
        and on_origin.AttachmentOffset.isSame(Placement(Vector(), Rotation(X, 90)), 1e-9)
        and (on_origin.Placement.Base - corner).Length < 1e-6
        and model.index_plane(op1, 90, "X") == on_origin,
        "%s %s %s" % (on_origin.Label, on_origin.Fixture, on_origin.AttachmentOffset),
    )
    _, ticked = model.plane_from_selection(doc, [Sel(m1, [front_sub])], job=op1, at_wcs=True)
    check("the face alone, with Origin at the WCS origin: the same plane", ticked == on_origin, ticked.Label)
    _, top_ticked = model.plane_from_selection(doc, [Sel(m1, [face_at(m1, AT.z + 30)])], job=op1, at_wcs=True)
    check("the top face with it: the WCS itself, no new plane", top_ticked == plane, top_ticked.Label)
    _, still_vertex = model.plane_from_selection(doc, [Sel(m1, [vertex_at(m1, far)])], job=op1, at_wcs=True)
    check("a picked vertex still sets the origin with it", still_vertex == parallel, still_vertex.Label)
    message = ""
    try:
        model.plane_from_selection(doc, [Sel(m1, [vertex_at(m1, far)]), Sel(plane, [])], job=op1)
    except model.Refusal as e:
        message = str(e)
    check("a vertex and a work plane, two origins, are refused with the how-to", message == model.PLANE_HOWTO, message)
    # an edge for X with the WCS's origin: the same plane whichever way the origin is picked,
    # its X pointing away from the origin, for edges either way round
    at_corner = [  # (face, edge) for the faces meeting at the WCS's origin, and their edges there
        (sub, e)
        for sub in (front_sub, face_at(m1, AT.z + 30), faces_facing(m1, Vector(-1, 0, 0))[0])
        for e in m1.Shape.getElement(sub).Edges
        if isinstance(e.Curve, (Part.Line, Part.LineSegment)) and any((v.Point - corner).Length < 1e-6 for v in e.Vertexes)
    ]
    check(
        "(an edge there ends at the WCS's origin, so the pick of the origin decides X's direction)",
        any((e.Vertexes[-1].Point - corner).Length < 1e-6 for _, e in at_corner),
        str([(sub, e.Vertexes[0].Point, e.Vertexes[-1].Point) for sub, e in at_corner]),
    )
    for sub, e in at_corner:
        ends = (e.Vertexes[0].Point, e.Vertexes[-1].Point)
        away = ((ends[1] - ends[0]) if (ends[0] - corner).Length < 1e-6 else (ends[0] - ends[1])).normalize()
        pick = Sel(m1, [sub, edge_between(m1, *ends)])
        _, by_tick = model.plane_from_selection(doc, [pick], job=op1, at_wcs=True)
        _, by_tree = model.plane_from_selection(doc, [pick, Sel(plane, [])], job=op1)
        check(
            "a face and an edge on the WCS's origin, ticked or with the WCS picked: one plane, X away from the origin",
            by_tick == by_tree and by_tick.Placement.Rotation.multVec(X).isEqual(away, 1e-6)
            and (by_tick.Placement.Base - corner).Length < 1e-6,
            "%s %s / %s %s" % (by_tick.Label, by_tick.Placement, by_tree.Label, by_tree.Placement),
        )

    # Add Index Plane and New from Selection hand back an existing plane only if it follows the
    # WCS, and never without a work offset of its own
    own_back = PathWorkplane.createWorkplane(
        op1, label="Op1 Own Back", placement=plane.Placement.multiply(Placement(Vector(), Rotation(X, -90)))
    )
    doc.recompute()
    back = model.index_plane(op1, -90, "X")
    check(
        "a plane at the pose asked for that does not follow the WCS (CAM's own Work Plane) is not handed back: a new "
        "one is made, attached to the WCS",
        back != own_back and back.AttachmentSupport[0][0] == plane and own_back.AttachmentSupport[0][0] != plane
        and model._fixture(back) is not None,
        "%s on %s, %s" % (back.Label, back.AttachmentSupport, back.Fixture),
    )
    on_origin.Fixture = ""
    real_next = model.next_fixture
    model.next_fixture = lambda job: None
    message = ""
    try:
        model.index_plane(op1, 90, "X")
    except model.Refusal as e:
        message = str(e)
    model.next_fixture = real_next
    check(
        "a plane found again without a work offset, with none free, is refused and left as it was",
        "work offset" in message and on_origin.Fixture == "",
        message,
    )
    expected = model.next_fixture(op1)
    again_origin = model.index_plane(op1, 90, "X")
    check(
        "with one free, it is handed back on the next work offset",
        again_origin == on_origin and expected is not None and on_origin.Fixture == expected,
        "%s %r, expected %r" % (again_origin.Label, on_origin.Fixture, expected),
    )

    # a face all but opposite the WCS's Z: the half turn about the index axis only within
    # FreeCAD's own tolerance for a tilted plane; beyond it, the face's own normal
    for degrees in (1e-3, 1e-5):
        a = math.radians(degrees)
        local = Vector(math.sin(a), 0, -math.cos(a))
        turned_z = model._shortest_turn(op1, local).multVec(Vector(0, 0, 1))
        check(
            "a face %g° from opposite the WCS's Z gets a plane whose Z is its normal, within FreeCAD's tolerance"
            % degrees,
            turned_z.isEqual(local, model.TILT_TOLERANCE),
            "%s for %s" % (turned_z, local),
        )
    flip = model._shortest_turn(op1, Vector(0, 0, -1))
    check(
        "exactly opposite: half a turn about the job's index axis",
        flip.isSame(Rotation(model.AXES[model.index_axis(op1)], 180), 1e-9),
        str(flip),
    )

    plain, mp = make_job(doc, part, "Plain")
    _, p_vertex = model.plane_from_selection(doc, [Sel(mp, [vertex_at(mp, far)])], job=plain)
    _, p_face = model.plane_from_selection(doc, [Sel(mp, [front_sub])], job=plain)
    doc.recompute()
    check(
        "without a WCS the document's axes stand in for it: a vertex gives a plane parallel to the document's XY",
        model.wcs_of(plain) is None and (p_vertex.Placement.Base - far).Length < 1e-6
        and p_vertex.Placement.Rotation.isSame(Rotation(), 1e-9) and p_vertex.Fixture == "G55"
        and p_vertex.Label.endswith(" Plane"),
        "%s %s" % (p_vertex.Label, p_vertex.Placement),
    )
    check(
        "and a face a plane turned from them: Z the normal, X the document's X turned the shortest way",
        p_face.Placement.Rotation.isSame(Rotation(X, 90), 1e-6) and p_face.Fixture == "G56"
        and p_face.Label.endswith(" Front"),
        "%s %s" % (p_face.Label, p_face.Placement),
    )
    message = ""
    try:
        model.plane_from_selection(doc, [Sel(m1, [front_sub]), Sel(p_vertex, [])], job=op1)
    except model.Refusal as e:
        message = str(e)
    check("another job's work plane is refused", "a work plane of Plain, not of Op1" in message, message)

    # --- holes and bosses stand for points: a round face or edge, for the origin -----------
    plate = add_plate(doc)
    pj, mpl = make_job(doc, plate, "Plate")
    P = PLATE_AT
    top_p = face_at(mpl, P.z + 10)
    boss = wall(mpl, P + Vector(15, 20, 18))
    front_edge = edge_between(mpl, P + Vector(0, 0, 10), P + Vector(60, 0, 10))
    _, pw, made = model.wcs_from_selection(doc, [Sel(mpl, [top_p, boss, front_edge])], job=pj)
    doc.recompute()
    check(
        "Setup's New from Selection takes a boss for the origin: with the face it stands on, its centre on the face",
        made and model.wcs_of(pj) == pw and (pw.Placement.Base - (P + Vector(15, 20, 10))).Length < 1e-6
        and pw.Placement.Rotation.isSame(Rotation(), 1e-9),
        str(pw.Placement),
    )
    _, boss_top = model.plane_from_selection(doc, [Sel(mpl, [boss])], job=pj)
    doc.recompute()
    check(
        "a boss alone: a plane parallel to the WCS at the centre of its top, the rim the tool comes to",
        (boss_top.Placement.Base - (P + Vector(15, 20, 18))).Length < 1e-6
        and boss_top.Placement.Rotation.isSame(Rotation(), 1e-9) and boss_top.Fixture == "G55"
        and boss_top.Label.endswith(" Plane") and boss_top.AttachmentSupport[0][0] == pw,
        "%s %s %s" % (boss_top.Label, boss_top.Fixture, boss_top.Placement),
    )
    _, by_rim = model.plane_from_selection(doc, [Sel(mpl, [rim(mpl, P + Vector(15, 20, 18))])], job=pj)
    check("its top edge, a circle, is the same point: the same plane", by_rim == boss_top, by_rim.Label)
    _, on_top = model.plane_from_selection(doc, [Sel(mpl, [top_p, boss])], job=pj)
    check("with the face it stands on: its centre on the face, here the WCS itself", on_top == pw, on_top.Label)
    _, sunk = model.plane_from_selection(doc, [Sel(mpl, [wall(mpl, P + Vector(30, 10, 10))])], job=pj)
    doc.recompute()
    check(
        "a countersink, a cone, is a hole too: the centre of its mouth",
        (sunk.Placement.Base - (P + Vector(30, 10, 10))).Length < 1e-6 and sunk.Fixture == "G56",
        "%s %s" % (sunk.Fixture, sunk.Placement),
    )
    mouth = P + Vector(30, 30, 10)
    _, slanted = model.plane_from_selection(doc, [Sel(mpl, [rim(mpl, mouth)])], job=pj)
    doc.recompute()
    check(
        "a hole drilled at a slant meets the top in an ellipse: its centre, the hole's on the top",
        (slanted.Placement.Base - mouth).Length < 1e-6 and slanted.Fixture == "G57",
        "%s %s" % (slanted.Fixture, slanted.Placement),
    )
    _, slanted_wall = model.plane_from_selection(doc, [Sel(mpl, [wall(mpl, mouth)])], job=pj)
    check(
        "its wall alone: the same, the centre of its mouth (not the end of the wall along its axis)",
        slanted_wall == slanted,
        "%s %s" % (slanted_wall.Label, slanted_wall.Placement),
    )
    cross = wall(mpl, P + Vector(0, 35, 5))
    dome = element(mpl, lambda f: isinstance(f, Part.Face) and isinstance(f.Surface, Part.Sphere))[0]
    planes_p, objects_p = len(model.workplanes_of(pj)), len(doc.Objects)
    for what, make, selection, words in (
        ("a cross hole's wall alone, along the plane", model.plane_from_selection, [Sel(mpl, [cross])], "round edges"),
        ("so in Setup", model.wcs_from_selection, [Sel(mpl, [cross])], "round edges"),
        ("a face neither planar nor round, a dome", model.plane_from_selection, [Sel(mpl, [dome])], "neither planar nor round"),
        ("so in Setup", model.wcs_from_selection, [Sel(mpl, [dome])], "neither planar nor round"),
    ):
        message = ""
        try:
            make(doc, selection, job=pj)
        except model.Refusal as e:
            message = str(e)
        check(
            "%s is refused, and leaves nothing behind" % what,
            words in message and len(model.workplanes_of(pj)) == planes_p and len(doc.Objects) == objects_p
            and model.wcs_of(pj) == pw,
            message,
        )
    _, cross_end = model.plane_from_selection(doc, [Sel(mpl, [rim(mpl, P + Vector(0, 35, 5))])], job=pj)
    left = faces_facing(mpl, Vector(-1, 0, 0))[0]
    _, on_left = model.plane_from_selection(doc, [Sel(mpl, [left, cross])], job=pj)
    doc.recompute()
    check(
        "but its edge alone is a point: a plane parallel to the WCS at its centre",
        (cross_end.Placement.Base - (P + Vector(0, 35, 5))).Length < 1e-6
        and cross_end.Placement.Rotation.isSame(Rotation(), 1e-9),
        str(cross_end.Placement),
    )
    check(
        "and with the face it is drilled in, its wall gives its centre on the face, the plane turned to the face: Left",
        (on_left.Placement.Base - (P + Vector(0, 35, 5))).Length < 1e-6
        and on_left.Placement.Rotation.multVec(Z).isEqual(Vector(-1, 0, 0), 1e-6)
        and on_left.Label.endswith(" Left") and on_left.AttachmentSupport[0][0] == pw,
        "%s %s" % (on_left.Label, on_left.Placement),
    )
    _, by_ellipse, _ = model.wcs_from_selection(doc, [Sel(mpl, [rim(mpl, mouth)])], job=pj)
    doc.recompute()
    check(
        "Setup's New from Selection takes a hole's edge alone: a WCS parallel to the document's XY at its centre",
        model.wcs_of(pj) == by_ellipse and (by_ellipse.Placement.Base - mouth).Length < 1e-6
        and by_ellipse.Placement.Rotation.isSame(Rotation(), 1e-9),
        str(by_ellipse.Placement),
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
    hole = holes(m2)[0]
    hole_axis = m2.Shape.getElement(hole).Surface
    mouth2 = hole_axis.Center + Vector(0, 0, AT.z - hole_axis.Center.z)  # the holes are drilled from the bottom
    planes2 = len(model.workplanes_of(op2))
    _, at_hole = model.plane_from_selection(doc, [Sel(m2, [hole])], job=op2)
    doc.recompute()
    check(
        "a hole alone, the part flipped: a plane parallel to the WCS at the centre of its mouth, the rim the tool "
        "comes to, not its floor",
        (at_hole.Placement.Base - mouth2).Length < 1e-6
        and at_hole.Placement.Rotation.isSame(wcs2.Placement.Rotation, 1e-9)
        and at_hole.Label.endswith(" Plane") and len(model.workplanes_of(op2)) == planes2 + 1,
        str(at_hole.Placement),
    )
    _, with_face = model.plane_from_selection(doc, [Sel(m2, [face_at(m2, AT.z), hole])], job=op2)
    _, by_mouth = model.plane_from_selection(doc, [Sel(m2, [rim(m2, mouth2)])], job=op2)
    check(
        "with the face it is drilled in, or by the edge of its mouth: the same point, the same plane",
        with_face == at_hole and by_mouth == at_hole,
        "%s %s" % (with_face.Label, by_mouth.Label),
    )
    doc.removeObject(at_hole.Name)  # not one of the job's setups
    doc.recompute()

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
    wcs2.Fixture = "G57"
    model.set_wcs(op2, other)
    went = (pocket2.Workplane, other.Fixture, wcs2.Fixture)
    model.set_wcs(op2, wcs2)
    check(
        "a WCS's own work offset goes with the setup to a plane not in use, and comes back with it",
        went == (other, "G57", "")
        and pocket2.Workplane == wcs2 and drill2.Workplane == wcs2
        and wcs2.Fixture == "G57" and other.Fixture == "",
        "went %s, back %s %s" % (went[1:], wcs2.Fixture, other.Fixture),
    )
    wcs2.Fixture = ""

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

    # --- a plane from selection on a tilted WCS carries the WCS's tilt, as an index plane does
    low = AT + Vector(100, 0, 30 - BEVEL_DROP)  # the bevel's low front corner
    wcs3_planes = len(model.workplanes_of(op3))
    _, second = model.plane_from_selection(doc, [Sel(m3, [vertex_at(m3, low)])], job=op3)
    doc.recompute()
    rel3 = model.relative(wcs3, second.Placement)
    check(
        "a vertex alone, on a WCS tilted 32 degrees, makes a plane with the WCS's tilt: its axes the WCS's, "
        "not the document's",
        second.Placement.Rotation.isSame(wcs3.Placement.Rotation, 1e-9)
        and not second.Placement.Rotation.isSame(Rotation(), 1e-3)
        and model.is_parallel(rel3)
        and (second.Placement.Base - low).Length < 1e-6,
        str(second.Placement),
    )
    check(
        "it is a plane of its own on the next work offset, attached to the WCS with no delta from it; the WCS is "
        "unchanged",
        second != wcs3 and second.Fixture == "G55" and second.AttachmentSupport[0][0] == wcs3
        and second.AttachmentOffset.Rotation.isSame(Rotation(), 1e-9)
        and model.wcs_of(op3) == wcs3 and len(model.workplanes_of(op3)) == wcs3_planes + 1,
        "%s %s" % (second.Fixture, second.AttachmentSupport),
    )
    pocket3.Workplane = second
    doc.recompute()
    g5 = post(op3)
    c6 = cuts(g5, ["Op3 Face", "Op3 Pocket"])
    b2 = bounds(c6.get("Op3 Pocket", [(0, 0, 0)]))
    d = rel3.Base
    check(
        "an operation on it posts from the new origin, as 3-axis code, under its work offset: its X, Y and Z "
        "less the origin's, in the WCS's axes",
        near(b2, (b[0] - d.x, b[1] - d.x, b[2] - d.y, b[3] - d.y, b[4] - d.z, b[5] - d.z))
        and "G55" in fixtures_while(g5, "Op3 Pocket", ["Op3 Face"])
        and not any(w[0] in "ABC" for line in g5.splitlines() if not line.strip().startswith("(") for w in line.split()[1:]),
        "%s vs %s, offsets %s" % (b2, b, list(fixtures_while(g5, "Op3 Pocket", ["Op3 Face"]))),
    )
    pocket3.Workplane = wcs3
    doc.recompute()
    edge_y = next(
        e for e in m3.Shape.Edges
        if isinstance(e.Curve, (Part.Line, Part.LineSegment))
        and any((v.Point - low).Length < 1e-6 for v in e.Vertexes)
        and abs((e.Vertexes[-1].Point - e.Vertexes[0].Point).normalize().y) > 1 - 1e-9
    )
    ey = (edge_y.Vertexes[0].Point, edge_y.Vertexes[-1].Point)
    away = (ey[1] - ey[0]) if (ey[0] - low).Length < 1e-6 else (ey[0] - ey[1])
    _, spun = model.plane_from_selection(
        doc, [Sel(m3, [vertex_at(m3, low), edge_between(m3, *ey)])], job=op3
    )
    doc.recompute()
    check(
        "with an edge as well, its Z stays the WCS's (the bevel's normal) and its X turns to the edge",
        spun.Placement.Rotation.multVec(Z).isEqual(NORMAL, 1e-6)
        and spun.Placement.Rotation.multVec(X).isEqual(away.normalize(), 1e-6)
        and model.is_parallel(model.relative(wcs3, spun.Placement)),
        str(spun.Placement),
    )
    bevel_face = faces_facing(m3, NORMAL)[0]
    _, on_bevel = model.plane_from_selection(doc, [Sel(m3, [bevel_face])], job=op3)
    doc.recompute()
    check(
        "a face already facing the tool, as the WCS's does, makes a plane with the WCS's axes there",
        on_bevel.Placement.Rotation.isSame(wcs3.Placement.Rotation, 1e-6) and on_bevel.Fixture != "",
        str(on_bevel.Placement),
    )
    top3 = faces_facing(m3, Vector(0, 0, 1))[0]
    _, from_top = model.plane_from_selection(doc, [Sel(m3, [top3])], job=op3)
    doc.recompute()
    check(
        "a face turned from the WCS: Z the face's normal, X the WCS's X turned the shortest way to it "
        "(the top face lies 32 degrees the other way about the WCS's Y)",
        from_top.Placement.Rotation.multVec(Z).isEqual(Vector(0, 0, 1), 1e-6)
        and model.relative(wcs3, from_top.Placement).Rotation.isSame(Rotation(Vector(0, 1, 0), -BEVEL_ANGLE), 1e-6),
        str(model.relative(wcs3, from_top.Placement)),
    )
    check(
        "the delta angle from the tilted WCS is its attachment offset (32 degrees about Y) and its name: Y-32°",
        from_top.MapMode == "ObjectXY" and from_top.AttachmentSupport[0][0] == wcs3
        and from_top.AttachmentOffset.Rotation.isSame(Rotation(Vector(0, 1, 0), -BEVEL_ANGLE), 1e-9)
        and from_top.Label.endswith(" Y-32°"),
        "%s %s" % (from_top.Label, from_top.AttachmentOffset),
    )
    model_turns = (
        (Rotation(Vector(0, 1, 0), 90), "Right"),
        (Rotation(X, -90), "Back"),
        (Rotation(X, 180), "Bottom"),
        (Rotation(X, 45), "X+45°"),
        (Rotation(Vector(0, 1, 0), -30), "Y-30°"),
        (Rotation(Vector(1, 1, 0), 40), "Tilt 40°"),
        (Rotation(), "Plane"),
    )
    check(
        "a turn is named as Add Index Plane names its planes; any other tilt by its angle; none, Plane",
        all(model.delta_label(r) == name for r, name in model_turns)
        and model.delta_label(Rotation(), 90) == "Z+90°" and model.delta_label(Rotation(), 0) == "Plane",
        [(name, model.delta_label(r)) for r, name in model_turns],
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
    clamp = fourth()
    clamp.postprocessor_properties["post_rotary_move"] = "M10"
    after = [line.strip() for line in post(job4, "haas", clamp).splitlines()]
    check(
        "and before its post-rotary move, as FreeCAD wraps a rotary move",
        all(after[after.index(move) + 1] == "M10" for move in moves),
        str([after[after.index(move) + 1] for move in moves]),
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
    front_plane.Fixture, back_plane.Fixture = "G54.1 P2", "G54.1 P02"
    message = refusal_of(job4, "haas", fourth()) or ""
    check("G54.1 P02 is G54.1 P2, as the control reads it", "both on work offset G54.1 P2" in message, message[:140])
    front_plane.Fixture = "G55"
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
    message = refusal_of(job4, "haas") or ""
    check(
        "with no rotary in the machine, the job indexes about its first turned plane's axis "
        "(here Y, B): the face turned about X is refused, not written as B0",
        "Side Drill" in message and "B axis cannot turn" in message and "names no rotary axis" in message,
        message[:240],
    )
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
    check(
        "post transform: a post that cannot write it refuses, as FreeCAD's does",
        "POST_TRANSFORM" in message,
        message[:120],
    )
    transform = post(job4, "linuxcnc", fourth(RotationStrategy.POST_TRANSFORM))
    open(os.path.join(OUT, "indexed-post-transform.ngc"), "w").write(transform)
    got_t = indexed(transform, labels4)
    check(
        "post transform on a post that writes it (LinuxCNC): each index one line, the angles DWO posts",
        index_moves(transform) == index_moves(haas_dwo),
        str(index_moves(transform)),
    )
    check(
        "and each face from its own zero, as DWO",
        all(near(bounds(got_t[k][1]), bounds(got[k])) for k in labels4),
        str({k: bounds(got_t[k][1]) for k in got_t}),
    )
    unhooked_t = unhooked_post(job4, lambda j: post(j, "linuxcnc", fourth(RotationStrategy.POST_TRANSFORM)))
    turns = [line for line in unhooked_t.splitlines() if line.startswith("G0 A")]
    check(
        "(FreeCAD alone gives the back face the front's turn there, A-90: the half turn CAM WCS checks)",
        turns[-1:] == ["G0 A-90.000"] and index_moves(transform)[-1].endswith("A%.3f" % min(a_back)),
        "%s / %s" % (turns, index_moves(transform)),
    )

    # --- work offsets as the Workplan tab sets them -------------------------------------------
    def offset_refusal(plane, word):
        try:
            model.set_offset(job4, plane, word)
        except model.Refusal as e:
            return str(e)
        return None

    check("the WCS's work offset (B0) is refused for another plane", "home position" in (offset_refusal(back_plane, "G54") or ""))
    check("one taken by a plane with another zero is refused", "already the work offset of Indexed Front" in (offset_refusal(back_plane, "G55") or ""))
    check("a word that is not a work offset is refused", "not a work offset" in (offset_refusal(back_plane, "G60") or ""))
    message = offset_refusal(wcs4, "G55") or ""
    check(
        "the WCS cannot take a work offset another plane's zero is on",
        "Indexed Front" in message and "another zero" in message and wcs4.Fixture == "",
        message[:160],
    )
    check("one not in use it can", model.set_offset(job4, wcs4, "G58") == "G58" and model.wcs_offset(job4) == "G58")
    model.set_offset(job4, wcs4, "")
    back_plane.Fixture = "G54.1 P48"
    check("after the last work offset, the first one free", model.next_fixture(job4) == "G56", str(model.next_fixture(job4)))
    back_plane.Fixture = "G56"
    planes_before = len(model.workplanes_of(job4))
    saved = model.FIXTURES
    model.FIXTURES = ["G54", "G55", "G56"]
    try:
        model.index_plane(job4, 33)
        message = ""
    except model.Refusal as e:
        message = str(e)
    finally:
        model.FIXTURES = saved
    check(
        "with every work offset in use, no index plane is made",
        "in use" in message and len(model.workplanes_of(job4)) == planes_before,
        message[:140],
    )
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
    # a WCS with no operation on it: picking a plane in use moves nothing, so picking the WCS
    # again must move nothing either, though the WCS is now a plane not in use
    sw, msw = make_job(doc, part, "Swap")
    model.wcs_from_selection(doc, [Sel(msw, [vertex_at(msw, AT + Vector(0, 0, 30))])], job=sw)
    wa = model.wcs_of(sw)
    wb = PathWorkplane.createWorkplane(sw, label="Swap B", placement=wa.Placement)
    on_b = pocket(sw, msw, "Swap Pocket", face_at(msw, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    on_b.Workplane = wb
    unplaced = pocket(sw, msw, "Unplaced Pocket", face_at(msw, AT.z + 20, small=2500), on_b.ToolController)
    unplaced.Workplane = None
    doc.recompute()
    model.make_wcs(sw, wb)
    kept = on_b.Workplane == wb
    took = unplaced.Workplane == wb
    model.make_wcs(sw, wa)
    check(
        "a WCS with no operation of its own: picking a plane in use, then the WCS again, keeps "
        "the operation on its plane",
        kept and model.wcs_of(sw) == wa and on_b.Workplane == wb,
        "after the pick %s, after picking back %s" % (kept, on_b.Workplane.Label),
    )
    check(
        "an operation with no plane goes to the picked WCS, and back to no plane when the pick is undone",
        took and unplaced.Workplane is None,
        "took %s, after picking back %s" % (took, unplaced.Workplane),
    )
    check(
        "the planes read as before",
        [model.plane_summary(job5, op) for op in job5.Operations.Group]
        == ["Indexed B WCS (WCS, G54)", "Indexed B Right (Y+90°, G55)", "Indexed B Left (Y-90°, G56)"],
        str([model.plane_summary(job5, op) for op in job5.Operations.Group]),
    )
    # a face pointing straight down, as for a part to be flipped, on a B axis with DWO: FreeCAD
    # 26.3's solver for one rotary axis answers B0, leaving the table level, so the tool would
    # cut down through the part; CAM WCS turns the table over
    from Path.Base.Generator import rotation

    flip = Placement(Vector(), Rotation(Vector(0, 1, 0), 180))
    solver = Processor.PostProcessorFactory.get_post_processor(job5, "haas")
    solver.reinitialize()
    solver._machine = fourth(RotationStrategy.DWO, axis="B")
    chain = rotation.build_kinematic_chain(solver._machine)
    alone, _ = Processor.PostProcessor._solve_pose._cam_wcs_original(solver, flip, chain)
    checked, _ = solver._solve_pose(flip, chain)
    check(
        "FreeCAD's solver alone leaves a face pointing down at B0; CAM WCS turns it over, B a half turn",
        alone is not None and abs(alone["B"]) < 1e-6 and checked is not None and abs(abs(checked["B"]) - 180.0) < 1e-6,
        "alone %s, checked %s" % (alone, checked),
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
    from_wcs = fixtures_while(gi, side_ix.Label, [top_ix.Label])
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
    own = fixtures_while(gi, side_ix.Label, [top_ix.Label])
    b = bounds(own.get("G55", [(0, 0, 0)]))
    check(
        "with a Fixture of its own it indexes from its own origin, under that work offset",
        set(own) == {"G55"}
        and near(b[:5], flat)
        and set(fixtures_while(gi, top_ix.Label, [side_ix.Label])) == {"G54"},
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
        "both on work offset G55" in message,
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
        "Pre-Rotary Move" in message and "G55" in message and side_ix.Label in message,
        message[:200],
    )
    ix.Fixtures = ["G54"]
    ix.OrderOutputBy = order
    doc.recompute()

    # --- the stock: a WCS on its face, and centered on the model, which stays put -------------
    import Part
    import Path.Main.Stock as PathStock

    Z = Vector(0, 0, 1)
    sj, sm = make_job(doc, part, "Stock Job")
    stock = sj.Stock
    check(
        "a new job's stock is FreeCAD's own, from the model's bounding box",
        PathStock.StockType.FromStock(stock) == PathStock.StockType.FromBase,
    )
    for name, value in (("ExtXneg", 2), ("ExtXpos", 6), ("ExtYneg", 1), ("ExtYpos", 3), ("ExtZneg", 0), ("ExtZpos", 4)):
        setattr(stock, name, value)
    doc.recompute()
    sb = stock.Shape.BoundBox
    top = face_at(stock, sb.ZMax)
    job, on_stock, created = model.wcs_from_selection(doc, [Sel(stock, [top])])
    doc.recompute()
    check(
        "a face of a job's stock makes that job's WCS, the job found by its stock among several",
        job == sj and created and model.wcs_of(sj) == on_stock,
        job.Label,
    )
    centre = stock.Shape.getElement(top).CenterOfMass
    check(
        "attached to the stock's face, its origin the face's centre, its Z up",
        on_stock.AttachmentSupport[0][0] == stock
        and on_stock.MapMode == "FlatFace"
        and (on_stock.Placement.Base - centre).Length < 1e-6
        and on_stock.Placement.Rotation.multVec(Z).isEqual(Z, 1e-9),
        str(on_stock.Placement),
    )
    corner = Vector(sb.XMin, sb.YMin, sb.ZMax)
    _, at_corner, _ = model.wcs_from_selection(doc, [Sel(stock, [top, vertex_at(stock, corner)])], job=sj)
    doc.recompute()
    check(
        "with a vertex of the stock, its origin is there",
        (at_corner.Placement.Base - corner).Length < 1e-6 and at_corner.AttachmentSupport[0][0] == stock,
        str(at_corner.Placement),
    )
    far = Vector(sb.XMax, sb.YMax, sb.ZMax)
    _, by_vertex, _ = model.wcs_from_selection(doc, [Sel(stock, [vertex_at(stock, far)])], job=sj)
    doc.recompute()
    check(
        "a vertex of the stock alone: a WCS there, parallel to the document's XY, attached to the stock",
        (by_vertex.Placement.Base - far).Length < 1e-6
        and by_vertex.AttachmentSupport[0][0] == stock
        and by_vertex.MapMode == "ObjectXY"
        and model.wcs_of(sj) == by_vertex,
        str(by_vertex.Placement),
    )
    other_stock = op1.Stock
    ob = other_stock.Shape.BoundBox
    foreign = vertex_at(other_stock, Vector(ob.XMin, ob.YMin, ob.ZMax))
    for what, make in (("the WCS", model.wcs_from_selection), ("a new plane", model.plane_from_selection)):
        try:
            make(doc, [Sel(stock, [top]), Sel(other_stock, [foreign])], job=sj)
            message = ""
        except model.Refusal as e:
            message = str(e)
        check(
            "%s from this job's stock face with another job's stock vertex for the origin is refused" % what,
            "is not part of Stock Job's model or stock" in message,
            message,
        )
    try:
        model.wcs_from_selection(doc, [Sel(other_stock, [face_at(other_stock, other_stock.Shape.BoundBox.ZMax)])], job=sj)
        message = ""
    except model.Refusal as e:
        message = str(e)
    check("another job's stock is refused", "is not part of Stock Job's model or stock" in message, message)
    _, side = model.plane_from_selection(doc, [Sel(stock, [faces_facing(stock, Vector(1, 0, 0))[0]])], job=sj)
    check(
        "a new plane from the selection takes a face of the stock too",
        side.Placement.Rotation.multVec(Z).isEqual(Vector(1, 0, 0), 1e-6),
        str(side.Placement),
    )

    model_at = Placement(sm.Placement)
    middle = PathStock.shapeBoundBox(sj.Model.Group).Center
    model.center_stock(sj, xy=True)
    c = stock.Shape.BoundBox.Center
    extents = [getattr(stock, n).Value for n in ("ExtXneg", "ExtXpos", "ExtYneg", "ExtYpos", "ExtZneg", "ExtZpos")]
    check(
        "Center Stock XY on Model: the stock's middle is the model's in X and Y, its Z left alone",
        abs(c.x - middle.x) < 1e-6 and abs(c.y - middle.y) < 1e-6 and abs(stock.Shape.BoundBox.ZMax - sb.ZMax) < 1e-6,
        str(c),
    )
    check(
        "the stock keeps its size: each side's extent becomes their average (4, 4 / 2, 2), Z's stay 0 and 4",
        all(abs(a - b) < 1e-9 for a, b in zip(extents, (4, 4, 2, 2, 0, 4))),
        str(extents),
    )
    check("the model does not move", sm.Placement.isSame(model_at, 1e-9), str(sm.Placement))
    moved_corner = corner + Vector(-2, -1, 0)
    check(
        "a WCS on the stock's face goes with it, and one on a vertex of it",
        (at_corner.Placement.Base - moved_corner).Length < 1e-6
        and (by_vertex.Placement.Base - (far + Vector(-2, -1, 0))).Length < 1e-6,
        "%s %s" % (at_corner.Placement.Base, by_vertex.Placement.Base),
    )
    model.center_stock(sj)
    c = stock.Shape.BoundBox.Center
    check(
        "Center Stock XYZ on Model: centered in Z too (2, 2); the WCS on its top goes down with it",
        (c - middle).Length < 1e-6
        and abs(stock.ExtZneg.Value - 2) < 1e-9
        and abs(stock.ExtZpos.Value - 2) < 1e-9
        and (at_corner.Placement.Base - (moved_corner - Vector(0, 0, 2))).Length < 1e-6
        and (by_vertex.Placement.Base - (far + Vector(-2, -1, -2))).Length < 1e-6
        and sm.Placement.isSame(model_at, 1e-9),
        "%s %s" % (c, at_corner.Placement.Base),
    )
    check("centered already, it stays", model.center_stock(sj).Length < 1e-9)

    bj, bm = make_job(doc, part, "Box Job")
    old = bj.Stock
    box = PathStock.CreateBox(bj, extent=Vector(150, 100, 40), placement=Placement(Vector(-60, 20, -3), Rotation()))
    bj.Stock = box
    doc.removeObject(old.Name)
    doc.recompute()
    box_model = Placement(bm.Placement)
    model.center_stock(bj)
    c, middle = box.Shape.BoundBox.Center, PathStock.shapeBoundBox(bj.Model.Group).Center
    check(
        "a box stock is moved onto the model's middle, its size kept, the model left where it is",
        (c - middle).Length < 1e-6
        and (box.Length.Value, box.Width.Value, box.Height.Value) == (150, 100, 40)
        and bm.Placement.isSame(box_model, 1e-9),
        "%s %s" % (c, middle),
    )

    class InProcessStock:  # the In-process Stock add-on's feature, by its class name
        def execute(self, obj):
            pass

    ips = doc.addObject("Part::FeaturePython", "FakeInProcessStock")
    ips.Proxy = InProcessStock()
    ips.Shape = Part.makeBox(10, 10, 10)
    bj.Stock = ips
    try:
        model.center_stock(bj)
        message = ""
    except model.Refusal as e:
        message = str(e)
    check("an In-process Stock is refused: it is where the job before left the material", "In-process Stock" in message, message)
    import Draft

    ips_clone = Draft.make_clone(ips)
    ips_clone2 = Draft.make_clone(ips_clone)  # a Draft clone of it picked as an existing solid: cloned again
    doc.recompute()
    bj.Stock = ips_clone2
    try:
        model.center_stock(bj)
        message = ""
    except model.Refusal as e:
        message = str(e)
    check("and so is a clone of a clone of one", "In-process Stock" in message, message)
    bj.Stock = box
    for o in (ips_clone2, ips_clone, ips):  # its class is this file's: not saved below
        doc.removeObject(o.Name)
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
