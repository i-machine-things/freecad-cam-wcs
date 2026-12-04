# SPDX-License-Identifier: LGPL-2.1-or-later
"""Where CAM WCS changes FreeCAD's CAM.

Each hook is applied to its module the moment the module is imported (or at once, if it
already is), so nothing of CAM is loaded early. Every hook hands a Job without a WCS to
FreeCAD's own code untouched. If FreeCAD's post-processor has changed so much that its hook
cannot be applied, posting a Job with a WCS is refused rather than posted wrong.
"""

import importlib.abc
import re
import sys

import FreeCAD

from . import model

_HOOKS = {}
_INSTALLED = False
FAILED = []
FIXTURE_KEY = "cam_wcs_fixture"


def hook(module_name):
    """Register fn(module) to run when module_name is imported."""

    def register(fn):
        _HOOKS.setdefault(module_name, []).append(fn)
        if _INSTALLED and module_name in sys.modules:
            _run(fn, sys.modules[module_name])
        return fn

    return register


def _run(fn, module):
    try:
        fn(module)
    except Exception as e:
        FAILED.append((module.__name__, fn.__name__, str(e)))
        FreeCAD.Console.PrintError(
            "CAM WCS: could not hook %s (%s). Jobs with a WCS may not work in this FreeCAD.\n"
            % (module.__name__, e)
        )


def _apply(module):
    for fn in _HOOKS.get(module.__name__, []):
        _run(fn, module)


def replaced(owner, name, make):
    """Replace owner.name by make(original), once: a function already replaced is left."""
    current = owner.__dict__.get(name) if isinstance(owner, type) else None
    if current is None:
        current = getattr(owner, name)
    is_static = isinstance(current, staticmethod)
    function = current.__func__ if is_static else current
    if getattr(function, "_cam_wcs_original", None) is not None:
        return
    new = make(function)
    new._cam_wcs_original = function
    new.__name__ = function.__name__
    new.__doc__ = function.__doc__
    setattr(owner, name, staticmethod(new) if is_static else new)


class _Loader(importlib.abc.Loader):
    """The module's own loader, with the hooks run after the module is executed."""

    def __init__(self, loader):
        self._loader = loader

    def create_module(self, spec):
        return self._loader.create_module(spec)

    def exec_module(self, module):
        self._loader.exec_module(module)
        _apply(module)

    def __getattr__(self, name):
        return getattr(self._loader, name)


_RESOLVING = set()


class _Finder(importlib.abc.MetaPathFinder):
    """Finds a hooked module with the finders after it, and wraps its loader. Another add-on
    hooking the same way asks every finder, this one included: while this one is resolving a
    module it answers nothing for it, so the two do not ask each other for ever."""

    def find_spec(self, fullname, path, target=None):
        if fullname not in _HOOKS or fullname in _RESOLVING:
            return None
        _RESOLVING.add(fullname)
        try:
            for finder in sys.meta_path:
                if isinstance(finder, _Finder):
                    continue
                find = getattr(finder, "find_spec", None)
                if find is None:
                    continue
                spec = find(fullname, path, target)
                if spec is not None:
                    if spec.loader is not None and hasattr(spec.loader, "exec_module"):
                        spec.loader = _Loader(spec.loader)
                    return spec
            return None
        finally:
            _RESOLVING.discard(fullname)


class _Observer:
    """Operations follow a change of their Job's WCS (model.on_wcs_changed)."""

    def slotChangedObject(self, obj, prop):
        if prop != model.PROPERTY:
            return
        try:
            doc = obj.Document
            if doc.Restoring or doc.Transacting or not model.is_job(obj):
                return
            model.on_wcs_changed(obj)
        except Exception as e:
            FreeCAD.Console.PrintError("CAM WCS: %s\n" % e)


_OBSERVER = None


def install():
    """Hook CAM's modules as they are imported, and watch for WCS changes."""
    global _INSTALLED, _OBSERVER
    if not any(isinstance(f, _Finder) for f in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
    _INSTALLED = True
    for name in list(_HOOKS):
        if name in sys.modules:
            _apply(sys.modules[name])
    if _OBSERVER is None:
        _OBSERVER = _Observer()
        FreeCAD.addDocumentObserver(_OBSERVER)


# --- work planes ---------------------------------------------------------------------------


@hook("Path.Main.Workplane")
def _workplanes(m):
    """A new work plane is shown. In FreeCAD 26.3 a coordinate system's view starts hidden
    (Part's own coordinate system command shows each one it makes), and CAM's
    createWorkplane does not show it, so a plane made with CAM's Work Plane button, Set Work
    Plane from Face or CAM WCS was not drawn at all. Shown, it draws what configureView
    leaves: its axes and origin, the datum planes hidden. Planes in a document being opened
    keep what was saved."""

    def create(original):
        def createWorkplane(job, *args, **kwargs):
            plane = original(job, *args, **kwargs)
            view = getattr(plane, "ViewObject", None)
            if view is not None and not getattr(plane.Document, "Restoring", False):
                view.Visibility = True
            return plane

        return createWorkplane

    replaced(m, "createWorkplane", create)


# --- operations ----------------------------------------------------------------------------


@hook("Path.Op.Base")
def _operations(m):
    def default_values(original):
        def setDefaultValues(self, obj):
            job = original(self, obj)  # ObjectOp.__init__ applies the setup sheet with it
            model.adopt_wcs(obj)
            return job

        return setDefaultValues

    def reachability(original):
        def _warnIfUnreachableByIndexing(self, obj, tool_axis):
            axis = model.tool_axis_in_wcs(obj, tool_axis)
            if axis is None:
                return None  # the WCS's own Z: nothing to index to
            return original(self, obj, axis)

        return _warnIfUnreachableByIndexing

    def frame_setup(original):
        def _setup_workplane_transform(self, obj, warn=True):
            result = original(self, obj, warn)
            if warn and hasattr(obj, "Workplane"):
                import Path.Base.Util as PathUtil

                axis = PathUtil.workplaneForOp(obj).Rotation.multVec(model.Z)
                # FreeCAD checks only planes tilted to the document's Z; one level with it
                # may be tilted to the WCS all the same
                if axis.isEqual(model.Z, model.TILT_TOLERANCE) and model.tool_axis_in_wcs(obj, axis) is not None:
                    self._warnIfUnreachableByIndexing(obj, axis)
            return result

        return _setup_workplane_transform

    replaced(m.ObjectOp, "setDefaultValues", default_values)
    replaced(m.ObjectOp, "_warnIfUnreachableByIndexing", reachability)
    replaced(m.ObjectOp, "_setup_workplane_transform", frame_setup)


# --- the post-processor --------------------------------------------------------------------


class _Framed:
    """An operation as the post reads it in a Job with a WCS: the same object, with its
    Placement measured from the WCS (none at all for a plane parallel to the WCS)."""

    __slots__ = ("_op", "_placement")

    def __init__(self, op, placement):
        object.__setattr__(self, "_op", op)
        object.__setattr__(self, "_placement", placement)

    @property
    def Placement(self):
        return self._placement

    def __getattr__(self, name):
        return getattr(object.__getattribute__(self, "_op"), name)

    def __setattr__(self, name, value):
        setattr(self._op, name, value)

    def __eq__(self, other):
        return self._op == (other._op if isinstance(other, _Framed) else other)

    def __hash__(self):
        return hash(self._op)


POST_NEEDS = {
    "PostProcessor": (
        "_expand_workplane_frames",
        "_plane_fixture_of",
        "_rotation_strategy",
        "_rotaries_move_between_operations",
        "_solve_pose",
        "_operations_to_post",
        "_rotary_block_postables",
        "_operation_setup",
        "_make_postable",
        "_buildPostList",
        "_convert_item_commands",
    ),
    "WrapperPost": ("_place_operations", "_refuse_tilted_operations"),
}
# Set on a post-processor while its export2() runs, which frames the WCS in
# _expand_workplane_frames; any other export of a job with a WCS is framed as it builds its
# post list.
IN_EXPORT2 = "_cam_wcs_in_export2"
# Until every post hook is in place, a job with a WCS is refused rather than posted from the
# document's origin.
POST_STATE = {"ready": False, "why": "its hooks into the post-processor were not applied"}


def _tidy(path):
    """path as a post can take it in the WCS's frame: its coordinates to the nanometre, without
    the float noise of a turned plane's frame (some posts compare them exactly: FreeCAD's DXF
    export takes a vertical move off by 1e-15 for an edge of no length), and its arcs without
    the zero K words such a frame leaves on them (a missing K is zero; OpenSBP refuses any K
    on an arc in the XY plane). A command keeps its annotations."""
    import Path

    commands, changed = [], False
    for c in path.Commands:
        params = c.Parameters
        tidy = {}
        for k, v in params.items():
            if k in "XYZIJK":
                v2 = round(v, 9) + 0.0
                if k == "K" and c.Name in ARCS and v2 == 0.0:
                    continue
                tidy[k] = v2
            else:
                tidy[k] = v
        if tidy != params:
            c.Parameters = tidy
            changed = True
        commands.append(c)
    return Path.Path(commands) if changed else path


ARCS = ("G2", "G3", "G02", "G03")
# On an index's postable: its commands are written on one line where the post writes G-code
INDEX_KEY = "cam_wcs_index"
# On a plane's fixture selection whose index follows it
INDEX_FIXTURE_KEY = "cam_wcs_index_fixture"
_FIXTURE_LINE = re.compile(r"G\d+(?:\.\d+)?(?:\s*P\d+)?")  # G55, G54.1 P3, Haas's G154 P3
_RAPID_LINE = re.compile(r"(G0+)(?![\d.])\s*(.*)")


def _word(command):
    """A work offset command as its words, to compare: G55, G54.1 P3."""
    return " ".join([command.Name.upper()] + ["%s%g" % (k, v) for k, v in command.Parameters.items()])


def one_line(lines, space=" "):
    """An index as the post wrote it, the work offset and then the move (G55, G0 B90.000), on
    one line: G0 G55 B90.000. Lines in any other form (a Heidenhain preset cycle, a Dynapath E
    code, numbered lines) are left as the post wrote them."""
    if len(lines) < 2 or not _FIXTURE_LINE.fullmatch(lines[0].strip()):
        return lines
    rapid = _RAPID_LINE.fullmatch(lines[1].strip())
    if rapid is None:
        return lines
    return [space.join(w for w in (rapid.group(1), lines[0].strip(), rapid.group(2)) if w)] + lines[2:]


def _own(postables):
    """Each operation item once. FreeCAD's post list repeats one item for every fixture
    when it orders by tool or by operation; framing it twice would turn its path twice.
    A repeat gets a copy of its own, its data included."""
    import dataclasses

    seen = set()
    for _, items in postables:
        for i, item in enumerate(items):
            if item.item_type != "operation":
                continue
            if id(item) in seen:
                item = dataclasses.replace(item, data=dict(item.data))
                items[i] = item
            seen.add(id(item))


def _clearances(job, wcs, postables, retract=True):
    """Before a second fixture FreeCAD moves to the stock's top plus the clearance offset,
    on the document's Z. In a job with a WCS the program's Z is the WCS's: the job's work
    offsets all have the WCS origin as their zero (model.home_offsets).

    The move runs where the rotaries are, and a fixture change does not move them. After an
    operation that left the table turned, a height measured from the WCS does not clear the
    turned part, so the move is left out: FreeCAD commands the next operation's pose after
    the change and brings the tool clear first, with the machine's Pre-Rotary Move. A
    machine without one (retract False) cannot post such a job."""
    import Path

    bb = job.Stock.Shape.BoundBox
    to_wcs = wcs.Placement.inverse()
    top = max(
        to_wcs.multVec(FreeCAD.Vector(x, y, z)).z
        for x in (bb.XMin, bb.XMax)
        for y in (bb.YMin, bb.YMax)
        for z in (bb.ZMin, bb.ZMax)
    )
    clearance = top + job.SetupSheet.ClearanceHeightOffset.Value
    turned = None  # the operation that left the table turned, if the last one did
    for _, items in postables:
        for item in items:
            if item.item_type == "operation" and item.source is not None:
                placement = getattr(item.source, "Placement", None) or FreeCAD.Placement()
                turned = None if model.is_parallel(model.relative(wcs, placement)) else item.source
                continue
            if item.item_type != "fixture" or item.source is not None:
                continue
            commands = item.path.Commands
            if not (len(commands) > 1 and commands[1].Name in ("G0", "G00") and set(commands[1].Parameters) == {"Z"}):
                continue
            if turned is None:
                item.path = Path.Path([commands[0], Path.Command("G0", {"Z": clearance})] + commands[2:])
                continue
            if not retract:
                raise model.Refusal(
                    "%s changes to work offset %s with the table still turned for %s, and the "
                    "machine has no Pre-Rotary Move to bring the tool clear before the table turns "
                    "back: a clearance height measured from the WCS does not clear the turned part. "
                    "Set the machine's Pre-Rotary Move (Machine Editor, for example G53 G0 Z0)."
                    % (job.Label, commands[0].Name, getattr(turned, "Label", "?"))
                )
            item.path = Path.Path([commands[0]] + commands[2:])


@hook("Path.Post.Processor")
def _post(m):
    POST_STATE["ready"] = False
    _guard_exports(m)
    missing = [
        "%s.%s" % (cls, name)
        for cls, names in POST_NEEDS.items()
        for name in names
        if not hasattr(getattr(m, cls, None), name)
    ]
    if missing:
        POST_STATE["why"] = "this FreeCAD's post-processor has changed (%s missing)" % ", ".join(missing)
        raise RuntimeError("this FreeCAD's post-processor has no %s" % ", ".join(missing))

    import Path.Base.Util as PathUtil

    PostProcessor, WrapperPost, CAMValueError = m.PostProcessor, m.WrapperPost, m.CAMValueError

    def refused(job, source, refusal):
        return CAMValueError(str(refusal), job=job, operation=source)

    def frame_all(job, wcs, postables, mode="offsets", legacy=False, machine=None, retract=True, index=None):
        """Frame every operation item: post_frame's answer for each, refusals raised, one
        work offset never used for two zeros. Yields (item, shown, turn, fixture).
        retract: the machine has a Pre-Rotary Move. index: with "offsets", the rotary the
        export indexes with (model.index_axis_of), the same for every operation."""
        _own(postables)
        try:
            _clearances(job, wcs, postables, retract)
        except model.Refusal as e:
            raise refused(job, None, e)
        zeros = {}
        for _, items in postables:
            for item in items:
                if item.item_type != "operation" or item.source is None:
                    continue
                try:
                    shown, turn, fixture = model.post_frame(job, wcs, item.source, mode, legacy, machine, index)
                    own = model.own_offset(job, wcs, item.source)
                    if own is not None:
                        word, (origin, axis), label = own
                        if mode != "offsets":
                            # a programmed rotary: the work offset is set with the rotary at 0,
                            # so its zero is only its origin
                            axis = model.Z
                        home = model.home_offsets(job, wcs)
                        if word in home and (
                            origin.Length > model.ORIGIN_TOLERANCE or not axis.isEqual(model.Z, 1e-6)
                        ):
                            raise model.Refusal(
                                "Work plane %s is on %s, a work offset of the WCS %s, the home "
                                "position (B0). Give %s a work offset of its own%s."
                                % (label, word, wcs.Label, label, model.such_as(job))
                            )
                        first = zeros.setdefault(word, (origin, axis, label))
                        if (first[0] - origin).Length > model.ORIGIN_TOLERANCE or not first[1].isEqual(axis, 1e-6):
                            raise model.Refusal(
                                "Work planes %s and %s are both on work offset %s, but have different "
                                "zeros: one work offset can only have one. Give each its own Fixture."
                                % (first[2], label, word)
                            )
                except model.Refusal as e:
                    raise refused(job, item.source, e)
                yield item, shown, turn, fixture

    def expand(original):
        def _expand_workplane_frames(self, postables):
            job = getattr(self, "_job", None)
            wcs = model.wcs_of(job)
            if wcs is None:
                return original(self, postables)
            machine = getattr(self, "_machine", None)
            strategy = self._rotation_strategy()
            mode = model.index_mode(strategy)  # the machine definition's rotation strategy
            retract = bool((getattr(self, "values", {}).get("PRE_ROTARY_MOVE") or "").strip())
            index = None
            if mode == "offsets":
                sources = [
                    item.source
                    for _, items in postables
                    for item in items
                    if item.item_type == "operation" and item.source is not None
                ]
                index = model.index_axis_of(job, machine, sources)
                # the rotary is never programmed: each plane's work offset holds its position
                # and its zero, set at the machine. So for this export FreeCAD poses nothing.
                self._rotation_strategy = lambda: None
            framed = []
            try:
                for item, shown, turn, fixture in frame_all(
                    job, wcs, postables, mode, machine=machine, retract=retract, index=index
                ):
                    if turn is not None:
                        item.path = PathUtil.applyPlacementToPath(turn, item.path)
                    item.path = _tidy(item.path)
                    item.data[FIXTURE_KEY] = fixture
                    framed.append((item, item.source))
                    item.source = _Framed(item.source, shown)
                result = original(self, postables)
            except m.CAMError as e:
                if isinstance(getattr(e, "operation", None), _Framed):
                    e.operation = e.operation._op
                raise
            finally:
                for item, source in framed:
                    item.source = source
                self.__dict__.pop("_rotation_strategy", None)
            for item, _ in framed:
                item.data["placed"] = True  # a legacy-style getPathWithPlacement() adds nothing
            if index is not None:
                offset_lines(self, result, index[0])
            elif strategy is not None and strategy.value in ("dwo", "post_transform"):
                index_lines(self, result)
            return result

        return _expand_workplane_frames

    def offset_lines(processor, sections, letter):
        """Each index is one line: G0, the work offset, the rotary at 0 (G0 G55 B0.000). The
        work offset holds the rotary's position and the plane's zero, set at the machine; the
        program never positions the rotary. The line comes before the first operation of a
        section, wherever the work offset changes and after a tool change, between the machine's Pre-Rotary Move,
        which clears the tool before the table turns, and its Post-Rotary Move, as FreeCAD
        wraps a rotary move. A plane's own Fixture selection moves to the index, the machine's
        fixture blocks with it, and goes onto the line."""
        import Path

        setup = {m.Constants.DATA_OPERATION_SETUP: True}
        for _, items in sections:
            current = indexed = held = None
            out = []
            for item in items:
                if item.item_type == "fixture" and item.path is not None and item.path.Commands:
                    current = item.path.Commands[0]  # G55, or G54.1 with its P number
                    if item.data.get("work_plane_fixture"):
                        held = item  # it goes with the index
                        continue
                    # the job's own Fixture line is kept, and changes the work offset: ordered by
                    # operation, G54 comes again before each one, so the next index is written
                    indexed = None
                if item.item_type == "tool_controller":
                    # nor is the rotary assumed after a tool change (FreeCAD poses it again too):
                    # a tool change macro may send it home
                    indexed = None
                if item.item_type == "operation" and current is not None and _word(current) != indexed:
                    out.extend(processor._operation_setup(processor._rotary_block_postables("PRE_ROTARY_MOVE")))
                    if held is not None:
                        out.append(_with_index(held))
                    move = [Path.Command("G0", {letter: 0.0})]
                    out.extend(index_postables(processor, "Index", None if held else current, move, setup))
                    out.extend(processor._operation_setup(processor._rotary_block_postables("POST_ROTARY_MOVE")))
                    indexed, held = _word(current), None
                elif item.item_type == "operation" and held is not None:
                    out.append(held)  # no index after all: the selection where FreeCAD put it
                    held = None
                out.append(item)
            items[:] = out

    def index_lines(processor, sections):
        """Each index move on one line, with the work offset it cuts under: G0 G55 B90.000.
        A plane's own Fixture, selected for the move, moves to just before it (after Haas's
        G255, say) and goes onto its line; it stays FreeCAD's fixture selection, so the
        machine's fixture blocks still wrap it."""
        for _, items in sections:
            current = None
            out = []
            for item in items:
                if item.item_type == "fixture" and item.path is not None and item.path.Commands:
                    current = item.path.Commands[0]  # G55, or G54.1 with its P number
                if item.item_type == "rotation" and item.data.get("pose_change") and item.path is not None:
                    plane = None  # a plane's own Fixture, selected for this move
                    for back in range(len(out) - 1, -1, -1):
                        if out[back].item_type in ("operation", "tool_controller"):
                            break
                        if out[back].item_type == "fixture" and out[back].data.get("work_plane_fixture"):
                            plane = _with_index(out.pop(back))
                            break
                    if plane is not None:
                        out.append(plane)
                    fixture = None if plane is not None else current  # else the line restates it
                    out.extend(index_postables(processor, "Rotary positioning", fixture, item.path.Commands, item.data))
                    continue
                out.append(item)
            items[:] = out

    def index_postables(processor, label, fixture, moves, data):
        """The index as commands, for the post to write in its own words: Heidenhain's preset
        cycle and L block, Dynapath's E code, Haas's G154 P. A post that writes them as G-code
        gets them on one line (convert_item). Before them, an empty text postable, which ends
        FreeCAD's duplicate pass: it would take the rotary word off a move to where the rotary
        already reads (A0 after A0), which under another work offset is another position."""
        import Path

        commands = [Path.Command(fixture.Name, dict(fixture.Parameters))] if fixture is not None else []
        commands += [Path.Command(c.Name, dict(c.Parameters)) for c in moves]
        data = dict(data, **{INDEX_KEY: True, "pose_change": True})  # wrapped here, not again
        return [processor._make_postable(label, ""), processor._make_postable(label, commands, data)]

    def _with_index(fixture_item):
        """A plane's fixture selection whose index follows it: the two go on one line, if the
        post writes nothing between them (no Post-Fixture block)."""
        fixture_item.data[INDEX_FIXTURE_KEY] = True
        return fixture_item

    def convert_item(original):
        def _convert_item_commands(self, item, gcode_lines):
            start = len(gcode_lines)
            original(self, item, gcode_lines)
            if item.data.get(INDEX_FIXTURE_KEY):
                self.__dict__[INDEX_FIXTURE_KEY] = (id(gcode_lines), start, len(gcode_lines))
            elif item.data.get(INDEX_KEY):
                fixture = self.__dict__.pop(INDEX_FIXTURE_KEY, None)
                if fixture is not None and fixture[0] == id(gcode_lines) and fixture[2] == start:
                    start = fixture[1]  # the plane's selection, just written: the same line
                gcode_lines[start:] = one_line(gcode_lines[start:], self.values.get("COMMAND_SPACE", " "))

        return _convert_item_commands

    def plane_fixture(original):
        def _plane_fixture_of(self, item):
            word = original(self, item)
            if word is not None or item.data.get(FIXTURE_KEY) is None:
                return word
            word = item.data[FIXTURE_KEY]
            if not m._FIXTURE_WORD.match(word):
                wcs = model.wcs_of(getattr(self, "_job", None))
                raise CAMValueError(
                    "Work plane '%s', the WCS, names '%s' as its fixture, which is not a work "
                    "coordinate system (G54-G59.9, or G54.1 Pn)."
                    % (wcs.Label if wcs else "?", word),
                    job=getattr(self, "_job", None),
                    operation=item.source,
                )
            return model.normal_word(word)

        return _plane_fixture_of

    def rotaries_move(original):
        def _rotaries_move_between_operations(self, job):
            wcs = model.wcs_of(job)
            if wcs is None:
                return original(self, job)
            if model.index_mode(self._rotation_strategy()) == "offsets":
                return False  # the program never moves the rotary: the work offsets hold it
            from Path.Base.Generator import rotation

            chain = rotation.build_kinematic_chain(self._machine)
            previous = current = None
            for op in self._operations_to_post():
                base = PathUtil.baseOp(op)
                rel = model.relative(wcs, getattr(base, "Placement", None) or FreeCAD.Placement())
                pose = FreeCAD.Placement() if model.is_parallel(rel) else rel
                positions, _ = self._solve_pose(pose, chain, current)
                if positions is None:
                    continue
                current = positions
                key = tuple(sorted((k, round(float(v), 6)) for k, v in positions.items()))
                if previous is not None and key != previous:
                    return True
                previous = key
            return False

        return _rotaries_move_between_operations

    def solve_pose(original):
        def _solve_pose(self, placement, chain, current=None):
            positions, reason = original(self, placement, chain, current)
            if model.wcs_of(getattr(self, "_job", None)) is None:
                return positions, reason
            if not model.is_parallel(placement):
                positions, reason = model.checked_pose(chain, placement, positions, reason, current)
            return positions, reason

        return _solve_pose

    def legacy_refuse(original):
        def _refuse_tilted_operations(self):
            job = getattr(self, "_job", None)
            wcs = model.wcs_of(job)
            if wcs is None:
                return original(self)
            for op in self._operations_to_post():
                try:
                    model.post_frame(job, wcs, op, legacy=True)
                except model.Refusal as e:
                    raise refused(job, op, e)
            return None

        return _refuse_tilted_operations

    def legacy_place(original):
        def _place_operations(postables):
            ops = [
                item
                for _, items in postables
                for item in items
                if item.item_type == "operation" and item.source is not None
            ]
            job = model.job_of(ops[0].source) if ops else None
            wcs = model.wcs_of(job)
            if wcs is None:
                return original(postables)
            for item, _, turn, _ in list(frame_all(job, wcs, postables, legacy=True)):
                if turn is not None:
                    item.path = PathUtil.applyPlacementToPath(turn, item.path)
                item.path = _tidy(item.path)
                item.data["placed"] = True
            return None

        return _place_operations

    def plain_build(original):
        def _buildPostList(self):
            postables = original(self)
            job = getattr(self, "_job", None)
            wcs = model.wcs_of(job)
            if wcs is None or isinstance(self, WrapperPost) or self.__dict__.get(IN_EXPORT2):
                return postables  # export2 frames it in _expand_workplane_frames
            # FreeCAD's posting of a job without a machine (the post-processor's export(), or a
            # post's own): it writes each operation's path as stored, in its plane's frame, and
            # selects no plane's work offset, as a legacy post-processor does
            for item, _, turn, _ in list(frame_all(job, wcs, postables, legacy=model.NO_MACHINE)):
                if turn is not None:
                    item.path = PathUtil.applyPlacementToPath(turn, item.path)
                item.path = _tidy(item.path)
                item.data["placed"] = True
            return postables

        return _buildPostList

    replaced(PostProcessor, "_expand_workplane_frames", expand)
    replaced(PostProcessor, "_plane_fixture_of", plane_fixture)
    replaced(PostProcessor, "_rotaries_move_between_operations", rotaries_move)
    replaced(PostProcessor, "_solve_pose", solve_pose)
    replaced(WrapperPost, "_refuse_tilted_operations", legacy_refuse)
    replaced(WrapperPost, "_place_operations", legacy_place)
    replaced(PostProcessor, "_buildPostList", plain_build)
    replaced(PostProcessor, "_convert_item_commands", convert_item)
    POST_STATE["ready"] = True


def _guard_exports(m):
    """Installed before the other post hooks: until they are all in place, posting a job
    with a WCS is refused, since FreeCAD would post it from the document's origin. Jobs
    without a WCS post as ever."""
    error = getattr(m, "CAMValueError", None)

    def guard(original, name):
        def export(self, *args, **kwargs):
            job = getattr(self, "_job", None)
            if not POST_STATE["ready"] and model.wcs_of(job) is not None:
                message = "CAM WCS cannot post %s: %s. Clear the job's Work Coordinate System, or update CAM WCS." % (
                    job.Label,
                    POST_STATE["why"],
                )
                if error is not None:
                    raise error(message, job=job)
                raise RuntimeError(message)
            if name != "export2":
                return original(self, *args, **kwargs)
            self.__dict__[IN_EXPORT2] = True
            try:
                return original(self, *args, **kwargs)
            finally:
                self.__dict__.pop(IN_EXPORT2, None)

        return export

    for cls_name in ("PostProcessor", "WrapperPost"):
        cls = getattr(m, cls_name, None)
        for name in ("export", "export2"):
            if cls is not None and name in cls.__dict__:
                replaced(cls, name, lambda original, name=name: guard(original, name))
