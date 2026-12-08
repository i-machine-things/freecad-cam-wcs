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
# the WCS before the last change, and whether that change moved operations: picking that
# plane again undoes the change (follows)
LAST_FROM = "WorkCoordinateSystemLastFrom"
LAST_MOVED = "WorkCoordinateSystemLastMoved"
LAST_ADOPTED = "WorkCoordinateSystemLastAdopted"  # operations it gave a plane they lacked
Z = FreeCAD.Vector(0, 0, 1)
TILT_TOLERANCE = 1e-6  # as FreeCAD's own test for a tilted work plane
ORIGIN_TOLERANCE = 1e-4  # mm: plane origins closer than this are one origin
HOWTO = (
    "Select a work plane of the job, or a planar face of its model or stock (plus a point for "
    "the origin, a vertex or a hole or boss (its round edge or face), and an edge for the X "
    "direction, if you like), or a point alone for a WCS parallel to the document's XY there."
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
    if not hasattr(job, LAST_FROM):
        job.addProperty(
            "App::PropertyString",
            LAST_FROM,
            "WCS",
            "The work plane that was the WCS before the last change, so that picking it again undoes it",
            0,
            False,
            True,
        )
    if not hasattr(job, LAST_ADOPTED):
        job.addProperty(
            "App::PropertyStringList",
            LAST_ADOPTED,
            "WCS",
            "The operations the last change of the WCS put on it because they had no work plane",
            0,
            False,
            True,
        )
    if not hasattr(job, LAST_MOVED):
        job.addProperty(
            "App::PropertyBool",
            LAST_MOVED,
            "WCS",
            "Whether the last change of the WCS moved the operations on the plane it came from",
            0,
            False,
            True,
        )


def set_wcs(job, plane):
    """Make plane, one of job's work planes, the job's WCS; None for the document's origin.

    The operations and work offsets go as on_wcs_changed says: a plane not in use takes the
    previous WCS's operations, one in use trades work offsets with it. The caller
    recomputes."""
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


def unused(job, plane):
    """No operation of job is on plane, and it names no work offset of its own: making it
    the WCS moves the setup to it (on_wcs_changed)."""
    import Path.Base.Util as PathUtil

    if _fixture(plane) is not None:
        return False
    for item in getattr(getattr(job, "Operations", None), "Group", []) or []:
        if getattr(PathUtil.baseOp(item), "Workplane", None) == plane:
            return False
    return True


def follows(job, new):
    """Whether making new job's WCS moves the operations on the current WCS to it. Picking
    again the plane the last change came from undoes that change: they move back only if it
    moved them. Otherwise they move to a plane not in use (unused), the setup moving to that
    face, and to none."""
    if new is not None and new.Name == getattr(job, LAST_FROM, ""):
        return bool(getattr(job, LAST_MOVED, False))
    return new is None or unused(job, new)


def on_wcs_changed(job):
    """After job's WCS changed. The new WCS takes the previous one's work offset, the home
    position (B0): the job's own, normally, or the one the previous WCS named; the previous
    WCS takes the new one's. Whether the operations on the previous WCS go with it is
    follows(): to a plane not in use they do, the setup moving to that face; to a plane in
    use every operation keeps its plane; and making the previous plane the WCS again undoes
    the change either way, so a wrong pick is put right by picking the right one. Operations
    with no work plane go to the new WCS, and back to no plane when the change is undone; to
    none, the previous WCS keeps its work offset."""
    import Path.Base.Util as PathUtil

    new = wcs_of(job)
    new_name = new.Name if new is not None else ""
    old_name = getattr(job, PREVIOUS, "")
    if old_name == new_name:
        return
    old = job.Document.getObject(old_name) if old_name else None
    follow = follows(job, new)
    undoing = new is not None and new.Name == getattr(job, LAST_FROM, "")
    unplaced = set(getattr(job, LAST_ADOPTED, []) or []) if undoing else set()
    adopted = []
    for item in getattr(getattr(job, "Operations", None), "Group", []) or []:
        op = PathUtil.baseOp(item)
        if not hasattr(op, "Workplane"):
            continue
        current = op.Workplane
        if op.Name in unplaced and old is not None and current == old:
            op.Workplane = None  # it had no plane before the change this undoes
            continue
        if current == new:
            continue
        if current is None and new is not None:
            op.Workplane = new
            adopted.append(op.Name)
        elif follow and old is not None and current == old:
            op.Workplane = new
    if old is not None and new is not None:
        mine, theirs = _fixture(new) or "", _fixture(old) or ""
        if mine != theirs:
            new.Fixture, old.Fixture = theirs, mine
    setattr(job, PREVIOUS, new_name)
    if hasattr(job, LAST_FROM) and hasattr(job, LAST_MOVED):  # a job saved before they were
        setattr(job, LAST_FROM, old_name)
        setattr(job, LAST_MOVED, follow)
    if hasattr(job, LAST_ADOPTED):
        setattr(job, LAST_ADOPTED, adopted)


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


def index_mode(strategy):
    """How the job's rotary is posted, from its machine's rotation strategy (as FreeCAD's
    post reads it: None without rotary axes):
      "offsets"     None, or no rotary: each plane's work offset holds the rotary's position
                    and the plane's zero, set at the machine; every index is G0 G55 B0;
      "programmed"  DWO, TWP or post transform (refused by the posts that cannot write it):
                    the post positions the rotary from the WCS, as FreeCAD does."""
    value = getattr(strategy, "value", strategy)
    return "offsets" if value in (None, "none") else "programmed"


def job_index_mode(job):
    """index_mode for job's machine, as its post will read the machine's rotation strategy."""
    try:
        machine = job.Proxy.getMachine()
    except Exception:
        machine = None
    strategy = None
    if machine is not None and getattr(machine, "has_rotary_axes", False):
        strategy = getattr(getattr(machine, "kinematics", None), "rotation_strategy", None)
    return index_mode(strategy)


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


def post_frame(job, wcs, source, mode="offsets", legacy=False, machine=None, index=None):
    """How the post is to treat source, an operation or dressup of job, whose WCS is wcs.

    mode "offsets" (index_mode): every plane is on a work offset of its own, which holds the
    rotary's position and the plane's zero, set at the machine; the program never positions
    the rotary (it writes B0 with each work offset) and does no center-of-rotation math.
    mode "programmed": the post positions the rotary from the WCS; the control applies its
    center of rotation (DWO) or the tilted plane (TWP).

    Returns (shown, turn, fixture):
      shown   the Placement the post is to read for it: none (identity) for a plane posted from
              its own zero without a programmed rotary; for a turned plane with a programmed
              rotary, its turn from the WCS when its plane has a Fixture of its own (it posts
              from its own origin, that work offset set with the rotary at 0), else its
              placement from the WCS (it posts from the WCS's zero);
      turn    the turn about Z that brings its path into the machine's axes about its own
              origin: a parallel plane's turned X, or with "offsets" a turned plane's X as the
              rotary leaves it; else None;
      fixture the WCS's Fixture for an operation that shares the WCS origin but whose own
              plane names none, else None (the plane's own, or the Job's, applies).
    Raises Refusal when the operation cannot be posted in this job as it is set up."""
    import Path.Base.Util as PathUtil

    placement = getattr(source, "Placement", None) or FreeCAD.Placement()
    plane = PathUtil.workplaneObjectForOp(source)
    label = getattr(source, "Label", "?")
    rel = relative(wcs, placement)

    if not is_parallel(rel):
        if mode == "programmed" and not legacy:
            fixture = _fixture(plane)
            if fixture is None:
                # indexed from the WCS's zero, under the WCS's work offset; the control moves
                # that zero about its center of rotation as the rotary turns
                return rel, None, _fixture(wcs)
            # indexed from its own origin, under its own work offset, set with the rotary at 0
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
                "%s has no work plane, so it is in the document's XY, which is turned from %s's "
                "WCS %s. Set its Work Plane to %s." % (label, job.Label, wcs.Label, wcs.Label)
            )
        if legacy:
            who, instead = _poster(legacy)
            raise Refusal(
                "%s is on work plane %s, turned from %s's WCS %s, and %s cannot index to it. %s."
                % (label, plane.Label, job.Label, wcs.Label, who, instead)
            )
        if _fixture(plane) is None:
            raise Refusal(
                "%s is on work plane %s, turned from %s's WCS %s. Each plane needs a work offset of "
                "its own, which holds its rotary position: give %s one%s (Job editor, Workplan "
                "tab)." % (label, plane.Label, job.Label, wcs.Label, plane.Label, such_as(job))
            )
        letter, axis = index or index_axis_of(job, machine, [source])
        turn = index_turn(rel, axis)
        if turn is False:
            why = ""
            if _machine_axis(machine) is None:
                name = "X" if axis.isEqual(AXES["X"], 1e-6) else "Y"
                count = len(getattr(machine, "rotary_axes", None) or {})
                why = ": the machine definition names %s, so the job indexes about %s (%s), as its first turned plane does" % (
                    "more than one rotary axis" if count > 1 else "no rotary axis", name, letter
                )
            raise Refusal(
                "%s is on work plane %s, which the %s axis cannot turn to face the tool%s."
                % (label, plane.Label, letter, why)
            )
        return FreeCAD.Placement(), turn, None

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


def _machine_axis(machine):
    """(letter, axis) of the machine's rotary axis, when it has exactly one; else None."""
    axes = list((getattr(machine, "rotary_axes", None) or {}).values())
    if len(axes) == 1:
        v = FreeCAD.Vector(axes[0].rotation_vector)
        if v.Length > 1e-9:
            return axes[0].name, v.normalize()
    return None


def index_axis_of(job, machine=None, sources=None):
    """(letter, axis in the WCS) of the one rotary an export of job indexes with, so that
    every plane is checked against the axis its index lines name: the machine's one rotary
    axis if it has one; else the one the first plane turned from the WCS turns about, among
    the planes of sources (the operations posted, in order; the job's work planes when None):
    about X an A axis, about Y a B axis, turned any other way the job's default (index_axis).
    None for an export that does not index: no rotary on the machine and no plane turned."""
    import Path.Base.Util as PathUtil

    found = _machine_axis(machine)
    if found is not None:
        return found
    wcs = wcs_of(job)
    if wcs is None:
        return None
    if sources is None:
        placements = [plane.Placement for plane in workplanes_of(job)]
    else:
        placements = [
            getattr(source, "Placement", None) or FreeCAD.Placement()
            for source in sources
            if PathUtil.workplaneObjectForOp(source) is not None
        ]
    for placement in placements:
        rel = relative(wcs, placement)
        if is_parallel(rel):
            continue
        axis = rel.Rotation.Axis
        for letter, name in (("A", "X"), ("B", "Y")):
            if axis.isEqual(AXES[name], 1e-6) or axis.isEqual(-AXES[name], 1e-6):
                return letter, AXES[name]
        name = index_axis(job)
        return ("A" if name == "X" else "B"), AXES[name]
    return None


def index_turn(rel, axis):
    """The turn about Z an index about axis leaves on a plane at rel (to the WCS): the index
    brings the plane's +Z to the tool, and its X then lies this far round from the machine's.
    None for none; False when no index about axis faces the plane to the tool."""
    d = rel.Rotation.multVec(Z)
    v = FreeCAD.Vector(axis).normalize()
    if abs(v.dot(d) - v.dot(Z)) > 1e-6:
        return False
    u, w = d - v * v.dot(d), Z - v * v.dot(Z)
    if u.Length < 1e-9 or w.Length < 1e-9:
        return False
    angle = math.degrees(math.atan2(v.dot(u.cross(w)), u.dot(w)))
    index = FreeCAD.Rotation(v, angle)
    if not index.multVec(d).isEqual(Z, 1e-6):
        index = FreeCAD.Rotation(v, -angle)
        if not index.multVec(d).isEqual(Z, 1e-6):
            return False
    turn = FreeCAD.Placement(FreeCAD.Vector(), index.multiply(rel.Rotation))
    return None if turn.isIdentity(1e-9) else turn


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


def own_offset(job, wcs, source):
    """(Fixture word, origin and tool axis in the WCS, plane label) for an operation whose
    plane, not the WCS, names a work offset of its own, whether the plane is parallel to the
    WCS or turned from it; None for any other. Two planes on one work offset must share its
    zero."""
    import Path.Base.Util as PathUtil

    plane = PathUtil.workplaneObjectForOp(source)
    if plane is None or plane == wcs or _fixture(plane) is None:
        return None
    rel = relative(wcs, getattr(source, "Placement", None) or FreeCAD.Placement())
    return normal_word(_fixture(plane)), (rel.Base, rel.Rotation.multVec(Z)), plane.Label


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


# --- tool planes: index planes, and several operations at once ------------------------------

X = FreeCAD.Vector(1, 0, 0)
AXES = {"X": X, "Y": FreeCAD.Vector(0, 1, 0)}  # an A axis turns about X, a B axis about Y
NAMED_TURNS = {  # turns about the WCS's axes, named for the face they bring up
    "X": {90.0: "Front", 180.0: "Bottom", -90.0: "Back"},
    "Y": {90.0: "Right", 180.0: "Bottom", -90.0: "Left"},
}
FIXTURES = ["G54", "G55", "G56", "G57", "G58", "G59"] + ["G54.1 P%d" % n for n in range(1, 49)]


def _turn(degrees):
    """degrees brought into (-180, 180]."""
    turn = math.fmod(float(degrees), 360.0)
    if turn <= -180.0:
        turn += 360.0
    elif turn > 180.0:
        turn -= 360.0
    return 0.0 if abs(turn) < 1e-9 else turn


def turn_label(degrees, axis="X"):
    turn = _turn(degrees)
    return NAMED_TURNS[axis].get(turn) or "%s%+g°" % (axis, turn)


def index_axis(job):
    """The WCS axis job's rotary turns about: Y when its machine's one rotary axis turns
    about Y (a B axis), else X (an A axis)."""
    try:
        machine = job.Proxy.getMachine()
    except Exception:
        machine = None
    axes = list((getattr(machine, "rotary_axes", None) or {}).values())
    if len(axes) == 1:
        v = FreeCAD.Vector(axes[0].rotation_vector)
        if v.Length > 1e-9 and abs(abs(v.normalize().y) - 1.0) < 1e-9:
            return "Y"
    return "X"


def next_fixture(job):
    """The work offset after the highest one job uses (its own, and its work planes'), for
    a new plane: each plane of a job on a work offset of its own. After the last one, the
    first one free; None when every one is in use."""
    used = set(home_offsets(job, wcs_of(job))) | {wcs_offset(job)}
    used |= {normal_word(_fixture(p)) for p in workplanes_of(job) if _fixture(p)}
    known = [FIXTURES.index(w) for w in used if w in FIXTURES]
    start = max(known) + 1 if known else 0
    for word in FIXTURES[start:] + FIXTURES[:start]:
        if word not in used:
            return word
    return None


def such_as(job):
    """", such as G56": the work offset to suggest for a plane of job, if one is free."""
    word = next_fixture(job)
    return ", such as %s" % word if word else ""


FIXTURE_WORD = re.compile(r"^G5[4-9](\.[1-9])?( P\d+)?$")


def wcs_offset(job):
    """The work offset of job's WCS, its home position (B0): the WCS's own Fixture, else
    the job's first work offset (G54)."""
    wcs = wcs_of(job)
    word = _fixture(wcs) if wcs is not None else None
    fixtures = [normal_word(f) for f in getattr(job, "Fixtures", []) or []]
    return normal_word(word) if word else (fixtures[0] if fixtures else "G54")


def _zero(job, plane):
    """A plane's zero, as a work offset knows it: its origin and its tool axis, in the WCS."""
    wcs = wcs_of(job)
    rel = relative(wcs, plane.Placement) if wcs is not None else plane.Placement
    return rel.Base, rel.Rotation.multVec(Z)


def set_offset(job, plane, word):
    """Put plane on work offset word. The WCS is the home position (B0) on its own work
    offset (the job's G54 unless it names another); no other plane may use that one, and two
    planes share a work offset only if they share its zero. Empty: the plane takes the WCS's.
    Returns the word set."""
    word = normal_word(word)
    if word and not FIXTURE_WORD.match(word):
        raise Refusal("%s is not a work offset (G54 to G59.9, or G54.1 Pn)." % word)
    wcs = wcs_of(job)
    if plane == wcs:
        fixtures = [normal_word(f) for f in job.Fixtures]
        home = word or (fixtures[0] if fixtures else "G54")
        for other in workplanes_of(job):
            if other == wcs or normal_word(_fixture(other)) != home:
                continue
            o, a = _zero(job, other)
            if o.Length > ORIGIN_TOLERANCE or not a.isEqual(Z, 1e-6):
                raise Refusal(
                    "%s is the work offset of %s, which has another zero, so it cannot be the "
                    "WCS's as well, the home position (B0). Give %s another one first, or pick "
                    "another for the WCS." % (home, other.Label, other.Label)
                )
        plane.Fixture = "" if not word or (fixtures and word == fixtures[0]) else word
        return word or wcs_offset(job)
    home = set(home_offsets(job, wcs)) | {wcs_offset(job)}
    if word and word in home:
        raise Refusal(
            "%s is the work offset of the WCS%s, the home position (B0). Give %s another one%s."
            % (word, " %s" % wcs.Label if wcs else "", plane.Label, such_as(job))
        )
    if word:
        origin, axis = _zero(job, plane)
        for other in workplanes_of(job):
            if other == plane or other == wcs or normal_word(_fixture(other)) != word:
                continue
            o, a = _zero(job, other)
            if (o - origin).Length > ORIGIN_TOLERANCE or not a.isEqual(axis, 1e-6):
                raise Refusal(
                    "%s is already the work offset of %s, which has another zero. Give %s "
                    "another one%s." % (word, other.Label, plane.Label, such_as(job))
                )
    plane.Fixture = word
    return word


def make_wcs(job, plane):
    """Make plane job's WCS, its home position (B0) on the job's own work offset (G54). A
    plane in use trades work offsets with the old WCS and every operation keeps its plane;
    to one not in use, the old WCS's operations move (on_wcs_changed)."""
    set_wcs(job, plane)
    return plane


def _in_wcs(wcs, placement):
    """placement as seen from the WCS; from the document's origin and axes without one."""
    return relative(wcs, placement) if wcs is not None else FreeCAD.Placement(placement)


def _follows(plane, wcs):
    """Whether plane follows wcs as the planes _place_index makes do: wcs itself, or a plane
    attached to it (ObjectXY), its offset from it the attachment offset."""
    if plane == wcs:
        return True
    support = getattr(plane, "AttachmentSupport", None) or []
    return getattr(plane, "MapMode", "") == "ObjectXY" and len(support) == 1 and support[0][0] == wcs


def _place_index(job, wcs, offset, stem):
    """job's work plane at offset (a Placement: its origin and turn) from wcs, from the
    document's origin and axes for a job without a WCS, with a work offset of its own, the next
    the job does not use (next_fixture); attached to the WCS so it follows it, and so its
    axes carry the WCS's tilt. stem names a new one, after job.Label.

    For no offset that is the WCS itself. An existing plane at that pose is handed back if it
    follows the WCS (_follows; any, for a job without one), given the next work offset if it
    has lost its own; one that does not (CAM's own Work Plane, on a face) is passed over."""
    import Path.Main.Workplane as PathWorkplane

    def at_pose(plane):
        rel = _in_wcs(wcs, plane.Placement)
        return (rel.Base - offset.Base).Length <= ORIGIN_TOLERANCE and rel.Rotation.isSame(offset.Rotation, 1e-9)

    if wcs is not None and at_pose(wcs):
        return wcs
    home = offset.Base.Length <= ORIGIN_TOLERANCE and offset.Rotation.isSame(FreeCAD.Rotation(), 1e-9)
    for plane in workplanes_of(job):
        if plane == wcs or not at_pose(plane) or (wcs is not None and not _follows(plane, wcs)):
            continue
        if not home and _fixture(plane) is None:  # at the job's own zero it may share its offset
            fixture = next_fixture(job)
            if fixture is None:
                raise Refusal(
                    "%s is already there, without a work offset of its own, and every work offset, "
                    "%s to %s, is in use in %s." % (plane.Label, FIXTURES[0], FIXTURES[-1], job.Label)
                )
            PathWorkplane.ensureFixtureProperty(plane)
            plane.Fixture = fixture
        return plane
    fixture = next_fixture(job)
    if fixture is None:
        raise Refusal(
            "Every work offset, %s to %s, is in use in %s, and a new plane needs one of its own."
            % (FIXTURES[0], FIXTURES[-1], job.Label)
        )
    frame = wcs.Placement if wcs is not None else FreeCAD.Placement()
    plane = PathWorkplane.createWorkplane(
        job,
        label=_unique_label(job.Document, "%s %s" % (job.Label, stem)),
        placement=frame.multiply(offset),
    )
    if wcs is not None:
        plane.AttachmentSupport = [(wcs, "")]
        plane.MapMode = "ObjectXY"
        plane.AttachmentOffset = offset
    plane.Fixture = fixture
    job.Document.recompute()
    return plane


def index_plane(job, degrees, axis="X"):
    """job's work plane turned degrees about its WCS's X (an A axis) or Y (a B axis), with
    the WCS origin and a work offset of its own, the next the job does not use (next_fixture).
    It is attached to the WCS, so it follows it. The WCS itself for 0; an
    existing plane with that turn is reused."""
    wcs = wcs_of(job)
    if wcs is None:
        raise Refusal("Set %s's WCS first: index planes turn about its axes." % job.Label)
    turn = _turn(degrees)
    if turn == 0.0:
        return wcs
    wanted = FreeCAD.Placement(FreeCAD.Vector(), FreeCAD.Rotation(AXES[axis], turn))
    return _place_index(job, wcs, wanted, turn_label(turn, axis))


def faces_tool(chain, positions, tool_axis):
    """Whether the rotaries at positions turn tool_axis (a plane's +Z, in the WCS) to the
    tool: the table's turn of it lands where the head points the tool, +Z without a head."""
    from Machine.models.machine import AxisRole
    from Path.Base.Generator import rotation

    table = [a for a in chain if a.role == AxisRole.TABLE_ROTARY]
    head = [a for a in chain if a.role != AxisRole.TABLE_ROTARY]
    achieved = rotation.compute_rotation_matrix(head, positions).multVec(Z) if head else Z
    target = rotation.compute_rotation_matrix(table, positions).multVec(tool_axis) if table else tool_axis
    return (achieved - target).Length < 1e-6


def _single_axis_angles(axis, tool_axis):
    """Angles that may turn tool_axis to the tool about one rotary axis: the signed angle
    between them about the axis, either sign (the check decides), a turn either way."""
    from Machine.models.machine import AxisRole

    a = FreeCAD.Vector(axis.rotation_vector).normalize()
    u, v = (tool_axis, Z) if axis.role == AxisRole.TABLE_ROTARY else (Z, tool_axis)
    u = u - a * a.dot(u)
    v = v - a * a.dot(v)
    if u.Length < 1e-9 or v.Length < 1e-9:
        return []
    base = math.degrees(math.atan2(a.dot(u.cross(v)), u.dot(v)))
    return [sign * base + 360.0 * k for sign in (1, -1) for k in (-2, -1, 0, 1, 2)]


def checked_pose(chain, placement, positions, reason, current=None):
    """FreeCAD 26.3's solver for a single rotary axis takes a half turn for the same position,
    which turns the plane away from the tool: the cut would come from inside the table. So
    every pose is checked, and for one axis the angle that does face the tool is worked out,
    within the axis's limits, nearest where it is. Returns (positions, reason), as the
    post's _solve_pose does; positions None when no pose faces the plane to the tool."""
    tool_axis = placement.Rotation.multVec(Z)
    if positions is not None and faces_tool(chain, positions, tool_axis):
        return positions, reason
    if len(chain) != 1:
        return None, reason or "the rotaries' answer turns the plane away from the tool"
    axis = chain[0]
    here = (current or {}).get(axis.name, 0.0)
    best = None
    for angle in _single_axis_angles(axis, tool_axis):
        candidate = {axis.name: round(angle, 9)}
        if not axis.min_limit - 1e-9 <= angle <= axis.max_limit + 1e-9:
            continue
        if not faces_tool(chain, candidate, tool_axis):
            continue
        key = (round(abs(angle - here), 9), round(abs(angle), 9))
        if best is None or key < best[0]:
            best = (key, candidate)
    if best is None:
        return None, "%s cannot turn this plane to face the tool within its limits" % axis.name
    return best[1], None


def set_plane(ops, plane):
    """Put several operations on one work plane (dressups: their base operations), all
    at once. Returns the operations changed; the caller recomputes."""
    import Path.Base.Util as PathUtil

    changed = []
    for item in ops:
        op = PathUtil.baseOp(item)
        if hasattr(op, "Workplane") and op.Workplane != plane and op not in changed:
            op.Workplane = plane
            changed.append(op)
    return changed


def plane_summary(job, op):
    """op's work plane as the Job editor's Workplan lists it: its label, how it lies to the
    job's WCS (the WCS itself, parallel to it, or turned: about X or Y, an index position)
    and the work offset of its own, if it has one."""
    import Path.Base.Util as PathUtil

    plane = PathUtil.workplaneObjectForOp(op)
    wcs = wcs_of(job)
    if plane is None:
        return "None" if wcs is None else "None (document XY)"
    notes = []
    if wcs is not None and plane == wcs:
        notes.extend(["WCS", wcs_offset(job)])
    elif wcs is not None:
        rel = relative(wcs, plane.Placement)
        axis, angle = rel.Rotation.Axis, math.degrees(rel.Rotation.Angle)
        if is_parallel(rel):
            notes.append("parallel")
        else:
            for name, vector in AXES.items():
                if axis.isEqual(vector, 1e-6) or axis.isEqual(-vector, 1e-6):
                    notes.append("%s%+g°" % (name, _turn(angle if axis.dot(vector) > 0 else -angle)))
                    break
            else:
                tilt = math.degrees(math.acos(max(-1.0, min(1.0, rel.Rotation.multVec(Z).dot(Z)))))
                notes.append("tilted %g°" % round(tilt, 3))
    if _fixture(plane) and plane != wcs:
        notes.append(normal_word(_fixture(plane)))
    return "%s (%s)" % (plane.Label, ", ".join(notes)) if notes else plane.Label


# --- making a WCS from the selection -------------------------------------------------------


def _parse_selection(selection):
    """(jobs, work planes, faces, vertices, edges) of a selection (FreeCADGui.Selection.
    getSelectionEx() or a list of objects with .Object and .SubElementNames): the jobs and
    work planes picked as objects, and the (object, sub-element name) of each face, vertex
    and edge."""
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
    return picked_jobs, planes, faces, vertices, edges


def _round(shape):
    """Whether a face or edge is a hole's or a boss's: a cylinder (its wall) or a cone (a
    countersink, a chamfer); a circle or an arc (its rim), or an ellipse (the rim of a hole
    meeting a face at a slant)."""
    import Part

    if isinstance(shape, Part.Face):
        return isinstance(shape.Surface, (Part.Cylinder, Part.Cone))
    if getattr(shape, "Degenerated", False):
        return False  # a cone's apex, a sphere's pole: no curve at all
    try:
        curve = shape.Curve
    except Exception:
        return False
    return isinstance(curve, (Part.Circle, Part.ArcOfCircle, Part.Ellipse, Part.ArcOfEllipse))


def _anchors(faces, vertices, edges):
    """The selected faces, vertices and edges by what they are for: (planar faces, the
    plane's orientation; points, its origin: vertices, and holes and bosses, their round
    faces and edges; straight edges, its X direction). A face neither planar nor round is
    refused."""
    import Path.Base.Util as PathUtil

    planar, points, straight = [], [], []
    for obj, sub in faces:
        face = obj.Shape.getElement(sub)
        if _round(face):
            points.append((obj, sub))
        elif PathUtil.isPlanarFace(face):
            planar.append((obj, sub))
        else:
            raise Refusal(
                "%s.%s is neither planar nor round: a plane needs a planar face, and its origin a "
                "vertex, or a hole or boss (a round face or edge)." % (obj.Label, sub)
            )
    points.extend(vertices)
    for obj, sub in edges:
        (points if _round(obj.Shape.getElement(sub)) else straight).append((obj, sub))
    return planar, points, straight


def _point(obj, sub, on=None, up=None):
    """The point a selected vertex stands for; a round edge's centre; for a round face (a hole,
    a boss) the point where its axis meets the plane of on, a planar face (a hole's centre on
    the face it is in, a boss's on the face it stands on), else the centre of its rim furthest
    along up, the new plane's Z (the rim the tool comes to: a boss's top, a hole's mouth). A
    face whose axis lies along the plane has no such point, and is refused."""
    shape = obj.Shape.getElement(sub)
    if sub.startswith("Vertex"):
        return FreeCAD.Vector(shape.Point)
    if sub.startswith("Edge"):
        return FreeCAD.Vector(shape.Curve.Center)
    centre = FreeCAD.Vector(shape.Surface.Center)
    axis = FreeCAD.Vector(shape.Surface.Axis).normalize()
    across = _face_normal(on) if on is not None else (up or Z)
    if abs(axis.dot(across)) < 1e-6:
        raise Refusal(
            "%s.%s lies along the plane, so it gives no one point for the origin: pick one of its "
            "round edges instead." % (obj.Label, sub)
        )
    if on is not None:
        return centre + axis * ((on.CenterOfMass - centre).dot(across) / axis.dot(across))
    rims = [FreeCAD.Vector(e.Curve.Center) for e in shape.Edges if _round(e)]
    if not rims:  # rims of no simple shape: the face's ends along its axis
        rims = [centre + axis * (v.Point - centre).dot(axis) for v in shape.Vertexes]
    return max(rims, key=lambda end: end.dot(across))


def wcs_from_selection(doc, selection, job=None):
    """Make the WCS the selection describes, and return (job, plane, created).

    selection is FreeCADGui.Selection.getSelectionEx() or a list of objects with .Object
    and .SubElementNames. It may hold:
      - one work plane of a job: that plane becomes the job's WCS;
      - a planar face of the job's model or stock, plus at most one point (the origin) and
        one straight edge (the X direction): a new work plane on the face, which it follows;
      - a point alone (and an edge, if you like): a new work plane parallel to the document's
        XY at that point.
    A point is a vertex, or a hole or boss: its round edge or face (_point).
    job, when given (the Job editor), is the job to set it on; otherwise a Job in the
    selection, the job whose model was picked, or the document's only job."""
    jobs = jobs_of(doc)
    if not jobs:
        raise Refusal("There is no CAM job in this document.")
    picked_jobs, planes, faces, vertices, edges = _parse_selection(selection)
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

    planar, points, straight = _anchors(faces, vertices, edges)
    if len(planar) > 1 or len(points) > 1 or len(straight) > 1 or not (planar or points):
        raise Refusal(HOWTO)

    anchor = (planar or points)[0][0]
    if job is None:
        job = _job_for(jobs, anchor)
    base = sub = face = None
    if planar:
        obj, sub = planar[0]
        base = face_source(job, obj)
        import Path.Base.Util as PathUtil

        face = base.Shape.getElement(sub)
        if not PathUtil.isPlanarFace(face):
            raise Refusal("%s.%s is not planar: a WCS needs a planar face." % (obj.Label, sub))
    held = face_source(job, points[0][0]) if points else None  # the origin's: this job's too
    origin = _point(*points[0], on=face) if points else None
    xdir = None
    if straight:
        obj, name = straight[0]
        xdir = _edge_direction(obj.Shape.getElement(name), origin)
    stock = getattr(job, "Stock", None)
    on_stock = stock if base is None and held is not None and held == stock else None
    plane = create_wcs(job, base, sub, origin, xdir, on=on_stock)
    return job, plane, True


PLANE_HOWTO = (
    "Select a planar face of the job's model or stock (plus a point for the origin, a vertex, a hole or "
    "boss (its round edge or face) or a work plane such as the WCS, and an edge for the X "
    "direction, if you like), or a point alone for a plane parallel to the WCS there."
)


def _face_normal(face):
    u0, u1, v0, v1 = face.ParameterRange
    return face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)


def _shortest_turn(job, local):
    """The Rotation that turns the WCS's Z the shortest way to local, a unit vector in the WCS's
    axes. For a face an index about the WCS's X or Y brings up, that is the turn Add Index
    Plane makes. A vector opposite the WCS's Z (within TILT_TOLERANCE, FreeCAD's own test for
    a tilted plane) has no shortest way: it is half a turn about the job's index axis
    (index_axis). One further off keeps its own turn, so the plane's Z stays the face's."""
    if local.isEqual(-Z, TILT_TOLERANCE):
        return FreeCAD.Rotation(AXES[index_axis(job)], 180.0)
    return FreeCAD.Rotation(Z, local)


def delta_label(turn, spin=0.0):
    """How a plane's turn from the WCS is named, as Add Index Plane names its planes: Front,
    Right, X+30°, Y-45°; "Tilt 32°" for a turn about neither X nor Y. turn is the Rotation that
    tilts the WCS's Z to the plane's; for none, "Z+90°" if the plane is only spun that far
    about its Z (spin), else "Plane"."""
    if FreeCAD.Placement(FreeCAD.Vector(), turn).isIdentity(1e-9):
        spin = _turn(spin)
        return "Z%+g°" % spin if spin else "Plane"
    axis, angle = turn.Axis, math.degrees(turn.Angle)
    for name in ("X", "Y"):
        if axis.isEqual(AXES[name], 1e-6):
            return turn_label(angle, name)
        if axis.isEqual(-AXES[name], 1e-6):
            return turn_label(-angle, name)
    tilt = math.degrees(math.acos(max(-1.0, min(1.0, turn.multVec(Z).dot(Z)))))
    return "Tilt %g°" % round(tilt, 3)


def plane_from_selection(doc, selection, job=None, at_wcs=False):
    """A new work plane of job from the selection, as wcs_from_selection makes the WCS but
    not made the WCS, and built as Add Index Plane builds its planes (_place_index): attached
    to the WCS, the delta from it (origin and turn) its attachment offset, named by that turn,
    on a work offset of its own, the next the job does not use. Its axes are the WCS's, tilt
    included (the document's axes for a job without a WCS). Returns (job, plane).

    selection is FreeCADGui.Selection.getSelectionEx() or a list of objects with .Object
    and .SubElementNames. It may hold:
      - a planar face of the job's model or stock, plus at most one point for the origin and
        one straight edge (the X direction): a plane on the face, its Z the face's normal, its X
        the edge's (pointing away from the origin picked), else the WCS's X after the WCS is
        turned the shortest way to face the tool to that face (_shortest_turn);
      - a point alone (and an edge, if you like): a plane parallel to the WCS at that point,
        its X turned to the edge.
    A point is a vertex, a hole or a boss (its round edge or face: _point), or a work plane of
    job selected as an object, for its origin. Without a point, the origin is the face's
    centre, or, with at_wcs, the WCS's origin (the document's for a job without a WCS). On the
    WCS's origin, picked or with at_wcs, the plane is the one Add Index Plane makes for that
    turn. The same selection again gives the same plane. job, when given (the Job editor), is
    the job to add it to; otherwise a Job in the selection, the job whose model was picked, or
    the document's only job."""
    jobs = jobs_of(doc)
    if not jobs:
        raise Refusal("There is no CAM job in this document.")
    picked_jobs, planes, faces, vertices, edges = _parse_selection(selection)
    if job is None and len(picked_jobs) == 1:
        job = picked_jobs[0]
    planar, points, straight = _anchors(faces, vertices, edges)
    origins = points + planes
    if len(planar) > 1 or len(straight) > 1 or len(origins) > 1 or not (planar or origins):
        raise Refusal(PLANE_HOWTO)

    if job is None:
        if planar or points:
            job = _job_for(jobs, (planar or points)[0][0])
        else:
            job = plane_owner(planes[0])
    for picked in planes:
        owner = plane_owner(picked)
        if owner != job:
            raise Refusal("%s is a work plane of %s, not of %s." % (picked.Label, owner.Label, job.Label))
    wcs = wcs_of(job)
    frame = wcs.Placement if wcs is not None else FreeCAD.Placement()
    face = None
    if planar:
        obj, sub = planar[0]
        base = face_source(job, obj)
        import Path.Base.Util as PathUtil

        face = base.Shape.getElement(sub)
        if not PathUtil.isPlanarFace(face):
            raise Refusal("%s.%s is not planar: a work plane needs a planar face." % (obj.Label, sub))
    origin = None
    if points:  # with no face, a hole's or boss's rim the tool comes to along the WCS's Z
        face_source(job, points[0][0])  # this job's model or stock, as the face
        origin = _point(*points[0], on=face, up=frame.Rotation.multVec(Z))
    elif planes:
        origin = FreeCAD.Vector(planes[0].Placement.Base)
    elif face is not None and at_wcs:
        origin = FreeCAD.Vector(frame.Base)
    xdir = None
    if straight:  # away from the origin picked; for the face's centre, as Setup's, the edge's own way
        obj, name = straight[0]
        xdir = _edge_direction(obj.Shape.getElement(name), origin)

    normal = Z  # in the WCS's axes: a point alone leaves the WCS's Z
    if face is not None:
        normal = frame.Rotation.inverted().multVec(_face_normal(face))
        if origin is None:
            origin = face.CenterOfMass
    turn = _shortest_turn(job, normal)
    spin = 0.0
    if xdir is not None:  # the edge's angle about the plane's Z, from where the turn leaves X
        spin = _angle_in(FreeCAD.Placement(FreeCAD.Vector(), turn), frame.Rotation.inverted().multVec(xdir))
    offset = FreeCAD.Placement(frame.inverse().multVec(origin), turn.multiply(FreeCAD.Rotation(Z, spin)))
    return job, _place_index(job, wcs, offset, delta_label(turn, spin))


def _job_for(jobs, obj):
    if len(jobs) == 1:
        return jobs[0]
    owners = [j for j in jobs if getattr(j, "Stock", None) == obj]
    if len(owners) == 1:
        return owners[0]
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


def face_source(job, obj):
    """What a face picked on obj is taken from: job's own model for obj (to_job_model), or
    job's stock, picked itself."""
    base = to_job_model(job, obj)
    if base is None and obj is not None and obj == getattr(job, "Stock", None):
        base = obj
    if base is None:
        raise Refusal("%s is not part of %s's model or stock." % (obj.Label, job.Label))
    return base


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


def create_wcs(job, base=None, sub=None, origin=None, xdir=None, label=None, on=None):
    """A new work plane of job (FreeCAD's own: Path.Main.Workplane.createWorkplane), made its
    WCS. On base's planar face sub (base: the job's model, or its stock), origin at the face's
    centre unless origin (a point) is given; else parallel to the document's XY at origin,
    attached to the model, or to on (the job's stock, for a vertex of it) so it goes with that.
    xdir turns its X about its Z."""
    import Path.Main.Workplane as PathWorkplane

    doc = job.Document
    label = label or _unique_label(doc, "%s WCS" % job.Label)
    if base is None:
        rotation = FreeCAD.Rotation()
        if xdir is not None:
            rotation = FreeCAD.Rotation(Z, _angle_in(FreeCAD.Placement(), xdir))
        placement = FreeCAD.Placement(origin or FreeCAD.Vector(), rotation)
        plane = PathWorkplane.createWorkplane(job, label=label, placement=placement)
        if on is not None:
            plane.AttachmentSupport = [(on, "")]
            plane.MapMode = "ObjectXY"
            plane.AttachmentOffset = on.Placement.inverse().multiply(placement)
            doc.recompute()
    else:
        if PathWorkplane.resolveToJobModel(job, base) is not None:
            plane = PathWorkplane.createWorkplane(job, base, sub, label=label)
        else:
            plane = _on_stock_face(job, base, sub, label)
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


def _on_stock_face(job, stock, sub, label):
    """A new work plane of job on its stock's face sub, as FreeCAD's createWorkplane puts one on
    a face of the model (FreeCAD's own would also warn that the stock is not the model):
    attached to the face, so it follows the stock, its origin the face's centre."""
    import Path.Main.Workplane as PathWorkplane

    plane = PathWorkplane.createWorkplane(job, label=label)
    plane.AttachmentSupport = [(stock, sub)]
    plane.MapMode = "FlatFace"
    plane.AttachmentOffset = FreeCAD.Placement()
    job.Document.recompute()
    centre = stock.Shape.getElement(sub).CenterOfMass
    plane.AttachmentOffset = FreeCAD.Placement(plane.Placement.inverse().multVec(centre), FreeCAD.Rotation())
    job.Document.recompute()
    return plane


def in_process_stock(stock):
    """Whether stock is an In-process Stock (the add-on's), itself or through clones of one
    (the job's clone of a Draft clone of it, say): where an earlier job left the material."""
    seen, todo = set(), [stock]
    while todo:
        obj = todo.pop()
        if obj is None or obj.Name in seen:
            continue
        seen.add(obj.Name)
        if type(getattr(obj, "Proxy", None)).__name__ == "InProcessStock":
            return True
        todo.extend(getattr(obj, "Objects", None) or [])
    return False


def center_stock(job, xy=False):
    """Move job's stock so its middle is the middle of the job's model, in X, Y and Z, or in X
    and Y only with xy; the model does not move. FreeCAD's own stock from the model's bounding
    box keeps its size: the extents on each side become their average, so the Job editor still
    shows what is around the model. Any other stock is moved. The job's work planes on the
    stock (a WCS on its top face) move with it: a plane on a face follows it only across the
    face. An In-process Stock is refused: it is where an earlier job left the material.
    Returns the distance moved (a Vector)."""
    import Path.Main.Stock as PathStock

    stock = getattr(job, "Stock", None)
    models = list(getattr(getattr(job, "Model", None), "Group", None) or [])
    if stock is None:
        raise Refusal("%s has no stock to center." % job.Label)
    if not models:
        raise Refusal("%s has no model to center the stock on." % job.Label)
    if in_process_stock(stock):
        raise Refusal(
            "%s is an In-process Stock: it is where the job before left the material, so it "
            "is not moved." % stock.Label
        )
    middle = PathStock.shapeBoundBox(models).Center
    by = middle - stock.Shape.BoundBox.Center
    if xy:
        by.z = 0
    if by.Length < 1e-9:
        return by
    axes = "XY" if xy else "XYZ"
    was = stock.Shape.BoundBox.Center
    carried = [
        (plane, FreeCAD.Placement(plane.Placement))
        for plane in workplanes_of(job)
        if any(ref[0] == stock for ref in (getattr(plane, "AttachmentSupport", None) or []))
    ]
    before = FreeCAD.Placement(stock.Placement)
    extents = [n for n in ("Ext%s%s" % (a, side) for a in "XYZ" for side in ("neg", "pos")) if hasattr(stock, n)]
    sizes = {n: getattr(stock, n).Value for n in extents}
    kind = PathStock.StockType.FromStock(stock)
    if kind == PathStock.StockType.FromBase and before.Rotation.isIdentity():
        corner = PathStock.shapeBoundBox(models)
        base = FreeCAD.Vector(before.Base)
        for axis in axes:
            neg, pos = "Ext%sneg" % axis, "Ext%spos" % axis
            half = (getattr(stock, neg).Value + getattr(stock, pos).Value) / 2
            setattr(stock, neg, half)
            setattr(stock, pos, half)
            setattr(base, axis.lower(), getattr(corner, "%sMin" % axis))
        stock.Placement = FreeCAD.Placement(base, before.Rotation)
    else:
        stock.Placement = FreeCAD.Placement(before.Base + by, before.Rotation)
    job.Document.recompute()
    off = middle - stock.Shape.BoundBox.Center
    if any(abs(getattr(off, axis.lower())) > 1e-6 for axis in axes):
        for name, value in sizes.items():
            setattr(stock, name, value)
        stock.Placement = before
        job.Document.recompute()
        raise Refusal("%s did not move when its placement changed, so it cannot be centered." % stock.Label)
    moved = stock.Shape.BoundBox.Center - was
    for plane, placement in carried:
        frame = plane.Placement.multiply(plane.AttachmentOffset.inverse())
        want = FreeCAD.Placement(placement.Base + moved, placement.Rotation)
        plane.AttachmentOffset = frame.inverse().multiply(want)
    if carried:
        job.Document.recompute()
    return moved


def _angle_in(frame, direction):
    local = frame.Rotation.inverted().multVec(direction)
    if math.hypot(local.x, local.y) < 1e-9:
        raise Refusal("The X edge is along the plane's Z: pick an edge that lies in the plane.")
    return math.degrees(math.atan2(local.y, local.x))
