# SPDX-License-Identifier: LGPL-2.1-or-later
"""The WCS of a CAM Job, and how the Job's operations are posted from it.

The rules, in FreeCAD's terms:

- A Job's WCS is one of its work planes. Its origin and axes are where the part sits on the
  machine; the part itself never moves.
- An operation's work plane is its tool plane. Parallel to the WCS, the operation is plain
  3-axis work and posts from its own plane's origin: on the WCS that is the WCS origin; on
  another plane (a second vise, say) it is that plane's origin, under that plane's Fixture.
- A work plane tilted relative to the WCS needs rotary axes; their positions are solved from
  the WCS, not from the document's axes.

A Job without a WCS is posted exactly as FreeCAD posts it.
"""

import math
import re

import FreeCAD

PROPERTY = "WorkCoordinateSystem"
PREVIOUS = "WorkCoordinateSystemPrevious"
Z = FreeCAD.Vector(0, 0, 1)
TILT_TOLERANCE = 1e-6  # as FreeCAD's own test for a tilted work plane
ORIGIN_TOLERANCE = 1e-4  # mm: plane origins closer than this are one origin
HOWTO = (
    "Select a work plane of the job, or a planar face of its model (plus a vertex for the "
    "origin and an edge for the X direction, if you like), or a vertex alone for a WCS "
    "parallel to the document's XY at that point."
)


class Refusal(ValueError):
    """What the user has to change before an operation, or a WCS, can be made."""


# --- the Job and its WCS ---------------------------------------------------------------


def is_job(obj):
    """True for a CAM Job (the test FreeCAD's own PathUtils.findParentJob uses)."""
    proxy = getattr(obj, "Proxy", None)
    return getattr(proxy, "__module__", None) == "Path.Main.Job" and hasattr(obj, "Operations")


def job_of(obj):
    """The Job an operation, dressup or work plane belongs to, or None."""
    if obj is None:
        return None
    if is_job(obj):
        return obj
    owner = plane_owner(obj)
    if owner is not None:
        return owner
    from PathScripts import PathUtils

    try:
        return PathUtils.findParentJob(obj)
    except Exception:
        return None


def jobs_of(doc):
    return [o for o in doc.Objects if is_job(o)] if doc else []


def wcs_of(job):
    """The work plane that is job's WCS, or None: the document's own origin and axes."""
    plane = getattr(job, PROPERTY, None) if job is not None else None
    if plane is None or not hasattr(plane, "Placement"):
        return None
    return plane


def workplanes_of(job):
    group = getattr(job, "Workplanes", None)
    return list(getattr(group, "Group", []) or [])


def plane_owner(obj):
    """The Job whose Workplanes group holds obj, or None."""
    for parent in getattr(obj, "InList", []) or []:
        for job in getattr(parent, "InList", []) or []:
            if is_job(job) and getattr(job, "Workplanes", None) == parent:
                return job
    return None


def ensure_properties(job):
    if not hasattr(job, PROPERTY):
        job.addProperty(
            "App::PropertyLink",
            PROPERTY,
            "WCS",
            "The work plane this job is set up on, its WCS: its origin is program "
            "zero and its +Z the machine's Z, and the part does not move. Operations on it, or "
            "on work planes parallel to it, post as 3-axis code from their own plane's origin; "
            "planes tilted to it need rotary axes. Empty: the document's origin and axes.",
        )
    if not hasattr(job, PREVIOUS):
        job.addProperty(
            "App::PropertyString",
            PREVIOUS,
            "WCS",
            "The work plane that was the WCS, so that the operations on it follow a change",
            0,
            False,
            True,
        )


def set_wcs(job, plane):
    """Make plane, one of job's work planes, the job's WCS; None for the document's origin.

    The operations that were on the previous WCS, and those with no work plane, move to the
    new one (on_wcs_changed). The caller recomputes."""
    if plane is not None:
        if getattr(plane, "TypeId", "") != "Part::LocalCoordinateSystem":
            raise Refusal("%s is not a work plane." % plane.Label)
        owner = plane_owner(plane)
        if owner is not None and owner != job:
            raise Refusal("%s is a work plane of %s, not of %s." % (plane.Label, owner.Label, job.Label))
        if owner is None:
            job.Proxy.setupWorkplanes(job)
            job.Workplanes.addObject(plane)
    ensure_properties(job)
    if getattr(job, PROPERTY) != plane:
        setattr(job, PROPERTY, plane)
    on_wcs_changed(job)  # the document observer has normally done this already


def on_wcs_changed(job):
    """After job's WCS changed: the operations on the previous WCS, and those with no work
    plane, follow the new one. Operations on any other plane keep it."""
    import Path.Base.Util as PathUtil

    new = wcs_of(job)
    new_name = new.Name if new is not None else ""
    old_name = getattr(job, PREVIOUS, "")
    if old_name == new_name:
        return
    old = job.Document.getObject(old_name) if old_name else None
    for item in getattr(getattr(job, "Operations", None), "Group", []) or []:
        op = PathUtil.baseOp(item)
        if not hasattr(op, "Workplane"):
            continue
        current = op.Workplane
        if (current is None or (old is not None and current == old)) and current != new:
            op.Workplane = new
    setattr(job, PREVIOUS, new_name)


def adopt_wcs(op):
    """A new operation in a job with a WCS starts on it, unless it took a plane from the
    operation before it (FreeCAD's own default)."""
    if not hasattr(op, "Workplane") or op.Workplane is not None:
        return
    plane = wcs_of(job_of(op))
    if plane is not None:
        op.Workplane = plane


# --- posting -------------------------------------------------------------------------------


def relative(wcs, placement):
    """placement as seen from the WCS."""
    return wcs.Placement.inverse().multiply(placement)


def is_parallel(rel):
    return rel.Rotation.multVec(Z).isEqual(Z, TILT_TOLERANCE)


def tool_axis_in_wcs(obj, tool_axis):
    """obj's tool axis in its job's WCS; None when the WCS's own Z (nothing to index)."""
    plane = wcs_of(job_of(obj))
    if plane is None:
        return tool_axis
    axis = plane.Placement.Rotation.inverted().multVec(tool_axis)
    return None if axis.isEqual(Z, TILT_TOLERANCE) else axis


def normal_word(word):
    """A work offset as the control reads it: upper case, one space before a P number, and
    the P number as a number, as FreeCAD's post writes it ("g54.1p03" is "G54.1 P3")."""
    word = " ".join((word or "").upper().replace("P", " P").split())
    return re.sub(r" P0+(?=\d)", " P", word)


def _fixture(plane):
    value = (getattr(plane, "Fixture", "") or "").strip() if plane is not None else ""
    return value or None


def _length(value):
    return FreeCAD.Units.Quantity(value, FreeCAD.Units.Length).UserString


def home_offsets(job, wcs):
    """The work offsets whose zero is the WCS origin: the WCS's own Fixture, and the job's
    work offsets, which FreeCAD selects before each repetition of the program and follows
    with a move to the clearance height, measured from the WCS."""
    words = [normal_word(_fixture(wcs))] if _fixture(wcs) else []
    return words + [normal_word(f) for f in job.Fixtures if normal_word(f) not in words]


# Two ways of posting that select no plane's own work offset and position no rotary, and write
# each operation's path as they get it: (who, what to do instead)
LEGACY = ("a legacy post-processor", "Use a post-processor of the current kind")
NO_MACHINE = (
    "FreeCAD's posting of a job without a machine",
    "Pick a machine for the job on the Job editor's Output tab",
)


def _poster(legacy):
    """(who, what to do instead) for legacy: True for LEGACY, or LEGACY or NO_MACHINE."""
    return LEGACY if legacy is True else legacy


def post_frame(job, wcs, source, rotary, legacy=False):
    """How the post is to treat source, an operation or dressup of job, whose WCS is wcs.

    Returns (shown, turn, fixture):
      shown   the Placement the post is to read for it: none (identity) for a work plane
              parallel to the WCS, which posts from its own origin as plain 3-axis code; for
              a tilted one, which a rotary machine indexes to, its turn from the WCS when its
              plane has a Fixture of its own (it posts from its own origin, that work offset
              set with the rotaries at 0), else its placement relative to the WCS (it posts
              from the WCS's zero);
      turn    for a parallel plane whose X is turned from the WCS's: the turn that brings
              its path into the WCS's axes about its own origin, else None;
      fixture the WCS's Fixture for an operation that shares the WCS origin but whose own
              plane names none, else None (the plane's own, or the Job's, applies).
    Raises Refusal when the operation cannot be posted in this job as it is set up."""
    import Path.Base.Util as PathUtil

    placement = getattr(source, "Placement", None) or FreeCAD.Placement()
    plane = PathUtil.workplaneObjectForOp(source)
    label = getattr(source, "Label", "?")
    rel = relative(wcs, placement)

    if not is_parallel(rel):
        if rotary and not legacy:
            fixture = _fixture(plane)
            if fixture is None:
                # indexed from the WCS's zero, under the WCS's work offset; the control moves
                # that zero about its pivot as the rotaries turn
                return rel, None, _fixture(wcs)
            # indexed from its own origin, under its own work offset
            home = home_offsets(job, wcs)
            if normal_word(fixture) in home and rel.Base.Length > ORIGIN_TOLERANCE:
                raise Refusal(
                    "%s indexes from the origin of work plane %s, %s from the WCS origin, but "
                    "%s's Fixture %s has the WCS origin as its zero (the job's work offsets: %s). "
                    "Give %s a Fixture of its own, such as %s, or clear its Fixture to index "
                    "from the WCS's zero."
                    % (label, plane.Label, _length(rel.Base.Length), plane.Label, fixture,
                       ", ".join(home), plane.Label, _next_fixture(home))
                )
            return FreeCAD.Placement(FreeCAD.Vector(), rel.Rotation), None, None
        if plane is None:
            raise Refusal(
                "%s has no work plane, so it is in the document's XY, which is tilted to %s's "
                "WCS %s. Set its Work Plane to %s." % (label, job.Label, wcs.Label, wcs.Label)
            )
        if legacy:
            who, instead = _poster(legacy)
            raise Refusal(
                "%s is on work plane %s, which is tilted to %s's WCS %s, and %s cannot index to "
                "it. %s." % (label, plane.Label, job.Label, wcs.Label, who, instead)
            )
        raise Refusal(
            "%s is on work plane %s, which is tilted to %s's WCS %s. With a machine without "
            "rotary axes every operation must be on the WCS or on a work plane parallel to it."
            % (label, plane.Label, job.Label, wcs.Label)
        )

    turn = FreeCAD.Placement(FreeCAD.Vector(), rel.Rotation)
    turn = None if turn.isIdentity(1e-9) else turn
    offset = rel.Base.Length
    if offset <= ORIGIN_TOLERANCE:
        inherited = None if _fixture(plane) else _fixture(wcs)
        if legacy:
            _legacy_fixture(job, label, plane or wcs, _fixture(plane) or inherited, legacy)
        return FreeCAD.Placement(), turn, inherited

    # its own origin: program zero under its own Fixture
    where = "%s from the WCS origin" % _length(offset)
    if plane is None:
        raise Refusal(
            "%s has no work plane, so it posts from the document's origin, %s. Set its Work "
            "Plane to %s, or to a plane with a Fixture of its own." % (label, where, wcs.Label)
        )
    if legacy:
        who, instead = _poster(legacy)
        raise Refusal(
            "%s posts from the origin of work plane %s, %s, under that plane's Fixture, and %s "
            "cannot select a plane's Fixture. %s, or put the operation on %s."
            % (label, plane.Label, where, who, instead, wcs.Label)
        )
    fixture = _fixture(plane)
    used = home_offsets(job, wcs)
    if fixture is None:
        raise Refusal(
            "%s posts from the origin of work plane %s, %s, so the machine needs a work offset "
            "for it: set %s's Fixture to one the job does not use for its WCS (%s), such as %s."
            % (label, plane.Label, where, plane.Label, ", ".join(used) or "none", _next_fixture(used))
        )
    if normal_word(fixture) in used:
        raise Refusal(
            "%s posts from the origin of work plane %s, %s, but %s's Fixture %s has the WCS "
            "origin as its zero (the job's work offsets: %s). Give %s a Fixture of its own, "
            "such as %s."
            % (label, plane.Label, where, plane.Label, fixture, ", ".join(used), plane.Label,
               _next_fixture(used))
        )
    return FreeCAD.Placement(), turn, None


def _legacy_fixture(job, label, plane, word, legacy=True):
    """A legacy post-processor, or FreeCAD's posting of a job without a machine, runs the
    program under the job's own work offsets only, so a Fixture the WCS (or the operation's
    plane) names must be the job's one work offset."""
    if word is None:
        return
    who, instead = _poster(legacy)
    fixtures = [normal_word(f) for f in job.Fixtures]
    if fixtures != [normal_word(word)]:
        raise Refusal(
            "%s runs under %s, the Fixture of work plane %s, and %s can only use the job's own "
            "work offsets (%s). Set the job's work coordinate system to %s alone (Job editor, "
            "Output tab), or %s."
            % (label, normal_word(word), plane.Label, who, ", ".join(fixtures) or "none",
               normal_word(word), instead[0].lower() + instead[1:])
        )


def own_origin(job, wcs, source):
    """(Fixture word, origin in the WCS, plane label) for an operation whose plane, not the
    WCS, names a Fixture of its own: that work offset's zero is the plane's origin, whether
    the plane is parallel to the WCS or tilted to it. None for any other."""
    import Path.Base.Util as PathUtil

    plane = PathUtil.workplaneObjectForOp(source)
    if plane is None or plane == wcs or _fixture(plane) is None:
        return None
    rel = relative(wcs, getattr(source, "Placement", None) or FreeCAD.Placement())
    return normal_word(_fixture(plane)), rel.Base, plane.Label


def _next_fixture(used):
    for word in ("G54", "G55", "G56", "G57", "G58", "G59"):
        if word not in used:
            return word
    return "G54.1 P1"


def moved(shape, placement):
    """A copy of shape with placement applied to its geometry."""
    copy = shape.copy()
    copy.transformShape(placement.toMatrix(), False, False)
    return copy


# --- making a WCS from the selection -------------------------------------------------------


def wcs_from_selection(doc, selection, job=None):
    """Make the WCS the selection describes, and return (job, plane, created).

    selection is FreeCADGui.Selection.getSelectionEx() or a list of objects with .Object
    and .SubElementNames. It may hold:
      - one work plane of a job: that plane becomes the job's WCS;
      - a planar face of the job's model, plus at most one vertex (the origin) and one
        straight edge (the X direction): a new work plane on the face;
      - a vertex alone (and an edge, if you like): a new work plane parallel to the document's
        XY at that vertex.
    job, when given (the Job editor), is the job to set it on; otherwise a Job in the
    selection, the job whose model was picked, or the document's only job."""
    jobs = jobs_of(doc)
    if not jobs:
        raise Refusal("There is no CAM job in this document.")
    picked_jobs, planes, faces, vertices, edges = [], [], [], [], []
    for sel in selection:
        obj = sel.Object
        if is_job(obj):
            picked_jobs.append(obj)
            continue
        subs = [s for s in sel.SubElementNames if s]
        if not subs:
            if plane_owner(obj) is not None:
                planes.append(obj)
            continue
        for sub in subs:
            if sub.startswith("Face"):
                faces.append((obj, sub))
            elif sub.startswith("Vertex"):
                vertices.append((obj, sub))
            elif sub.startswith("Edge"):
                edges.append((obj, sub))
    if job is None and len(picked_jobs) == 1:
        job = picked_jobs[0]

    if planes and not (faces or vertices or edges):
        if len(planes) != 1:
            raise Refusal("Select one work plane.")
        plane = planes[0]
        owner = plane_owner(plane)
        if job is not None and owner != job:
            raise Refusal("%s is a work plane of %s, not of %s." % (plane.Label, owner.Label, job.Label))
        set_wcs(owner, plane)
        return owner, plane, False

    if len(faces) > 1 or len(vertices) > 1 or len(edges) > 1 or not (faces or vertices):
        raise Refusal(HOWTO)

    anchor = (faces or vertices)[0][0]
    if job is None:
        job = _job_for(jobs, anchor)
    base = sub = None
    if faces:
        obj, sub = faces[0]
        base = to_job_model(job, obj)
        if base is None:
            raise Refusal("%s is not part of %s's model." % (obj.Label, job.Label))
        import Path.Base.Util as PathUtil

        if not PathUtil.isPlanarFace(base.Shape.getElement(sub)):
            raise Refusal("%s.%s is not planar: a WCS needs a planar face." % (obj.Label, sub))
    origin = None
    if vertices:
        obj, name = vertices[0]
        origin = FreeCAD.Vector(obj.Shape.getElement(name).Point)
    xdir = None
    if edges:
        obj, name = edges[0]
        xdir = _edge_direction(obj.Shape.getElement(name), origin)
    plane = create_wcs(job, base, sub, origin, xdir)
    return job, plane, True


def _job_for(jobs, obj):
    if len(jobs) == 1:
        return jobs[0]
    owners = [j for j in jobs if obj in (getattr(j.Model, "Group", []) or [])]
    if len(owners) == 1:
        return owners[0]
    import Path.Main.Workplane as PathWorkplane

    owners = [j for j in jobs if PathWorkplane.resolveToJobModel(j, obj) is not None]
    if len(owners) == 1:
        return owners[0]
    raise Refusal(
        "%s is in more than one job's model: select the job in the tree as well, or set the "
        "WCS from the job's editor (Setup > Layout)." % obj.Label
    )


def to_job_model(job, obj):
    """job's own model for obj: obj itself, its clone in job, or for a clone in another job's
    model, job's clone of the same part. None if obj is none of these."""
    import Path.Main.Workplane as PathWorkplane

    model = PathWorkplane.resolveToJobModel(job, obj)
    if model is not None:
        return model
    for other in jobs_of(job.Document):
        if other == job or obj not in (getattr(other.Model, "Group", []) or []):
            continue
        original = other.Proxy.baseObject(other, obj)
        if original is not None and original != obj:
            return PathWorkplane.resolveToJobModel(job, original)
    return None


def _edge_direction(edge, origin):
    import Part

    if not isinstance(edge.Curve, (Part.Line, Part.LineSegment)):
        raise Refusal("The X direction needs a straight edge.")
    a, b = edge.Vertexes[0].Point, edge.Vertexes[-1].Point
    if origin is not None and (b - origin).Length < (a - origin).Length:
        a, b = b, a  # pointing away from the origin
    direction = b - a
    if direction.Length < 1e-9:
        raise Refusal("The edge has no length.")
    return direction.normalize()


def _unique_label(doc, stem):
    taken = {o.Label for o in doc.Objects}
    label, index = stem, 0
    while label in taken:
        index += 1
        label = "%s%03d" % (stem, index)
    return label


def create_wcs(job, base=None, sub=None, origin=None, xdir=None, label=None):
    """A new work plane of job (FreeCAD's own: Path.Main.Workplane.createWorkplane), made its
    WCS. On base's planar face sub, origin at the face's centre unless origin (a point) is
    given; else parallel to the document's XY at origin. xdir turns its X about its Z."""
    import Path.Main.Workplane as PathWorkplane

    doc = job.Document
    label = label or _unique_label(doc, "%s WCS" % job.Label)
    if base is None:
        rotation = FreeCAD.Rotation()
        if xdir is not None:
            rotation = FreeCAD.Rotation(Z, _angle_in(FreeCAD.Placement(), xdir))
        plane = PathWorkplane.createWorkplane(
            job, label=label, placement=FreeCAD.Placement(origin or FreeCAD.Vector(), rotation)
        )
    else:
        plane = PathWorkplane.createWorkplane(job, base, sub, label=label)
        if origin is not None or xdir is not None:
            frame = plane.Placement.multiply(plane.AttachmentOffset.inverse())
            offset = FreeCAD.Placement(plane.AttachmentOffset)
            if origin is not None:
                offset.Base = frame.inverse().multVec(origin)
            if xdir is not None:
                try:
                    offset.Rotation = FreeCAD.Rotation(Z, _angle_in(frame, xdir))
                except Refusal:
                    doc.removeObject(plane.Name)  # no half-made WCS left behind
                    raise
            plane.AttachmentOffset = offset
            doc.recompute()
    set_wcs(job, plane)
    return plane


def _angle_in(frame, direction):
    local = frame.Rotation.inverted().multVec(direction)
    if math.hypot(local.x, local.y) < 1e-9:
        raise Refusal("The X edge is along the plane's Z: pick an edge that lies in the plane.")
    return math.degrees(math.atan2(local.y, local.x))
