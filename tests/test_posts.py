# SPDX-License-Identifier: LGPL-2.1-or-later
"""Every post-processor FreeCAD 26.3 ships, on jobs with and without a WCS, both ways FreeCAD
posts: export2() (a job with a machine) and export() (a job without one, and the legacy
posts). Run with tests/run_post_tests.sh, which installs the add-on in a throwaway profile.

- A job without a WCS posts exactly as FreeCAD posts it, whatever the post.
- A job with a WCS posts the cuts linuxcnc does (which tests/test_model.py checks), under the
  same work offsets, or is refused with a message, when that post or that way of posting
  cannot write what the job needs (a plane's own work offset, an index). It never posts from
  the wrong zero.
- A post FreeCAD itself cannot run here (it crashes on the job without a WCS too) is
  reported, not failed."""

import os
import re
import signal
import sys
import traceback

import FreeCAD
from FreeCAD import Placement, Vector

REPO = os.environ["CAM_WCS_REPO"]
OUT = os.environ["OUT"]
sys.path.insert(0, REPO)
sys.path.insert(0, os.path.join(REPO, "tests"))

import Path.Main.Workplane as PathWorkplane  # noqa: E402
import Path.Post.Processor as Processor  # noqa: E402

from cam_wcs import model  # noqa: E402
from common import AT, add_part, build_op1, build_op2, build_op3, face_at, facing, make_job, pocket  # noqa: E402

SCRIPTS = os.path.join(os.path.dirname(Processor.__file__), "scripts")
POSTS = sorted(f[: -len("_post.py")] for f in os.listdir(SCRIPTS) if f.endswith("_post.py"))
# posts whose output is not G-code with X/Y/Z words (or whose axes are not the program's): they
# are run, and must not crash or post a job they should refuse, but their cuts are not compared
NOT_GCODE = {
    "dxf", "heidenhain", "heidenhain_legacy", "nccad_legacy", "opensbp", "opensbp_legacy",
    "philips_legacy", "rml_legacy", "snapmaker_legacy", "svg",
}  # fmt: skip
# posts that write no Z (plasma, wire EDM): their cuts are compared in X and Y
XY_ONLY = {"fangling_legacy", "wedm_legacy"}
# what a job needs that some posts, or some ways of posting, cannot write
NEEDS = {
    "op2_vise": "a plane's own work offset",
    "bevel": "an index",
    "indexed": "an index",
    "indexed_dwo": "an index",
}
REFUSALS = (
    "legacy post-processor",
    "without a machine",
    "Unsupported command",  # posts without work offsets (Estlcam, OpenSBP)
    "cannot emit the DWO strategy",
    "has no rotary axes",
)

RESULTS = []
DRESSED = []  # (dressup label, its operation's label)


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok)))
    print("%s %s %s" % ("PASS" if ok else "FAIL", name, detail), flush=True)


class Hung(Exception):
    pass


def _alarm(*_):
    raise Hung("no answer in 60 s")


signal.signal(signal.SIGALRM, _alarm)


def plain_machine():
    from Machine.models.machine import Machine

    m = Machine(name="Plain 3-axis")
    m.output.output_header = False
    return m


def b_axis_machine():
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


def run(job, name, flow, machine=None):
    """("ok", text) | ("refused", message) | ("crash", last line of the traceback)"""
    owner = job["job"] if isinstance(job, dict) else job
    saved = owner.PostProcessorArgs
    if name.startswith("snapmaker"):
        owner.PostProcessorArgs = "--machine=A350"  # it cannot run without one
    signal.alarm(60)
    try:
        p = Processor.PostProcessorFactory.get_post_processor(job, name)
        if flow == "export2":
            p.reinitialize()
            p._machine = machine or plain_machine()
            out = p.export2()
        else:
            out = p.export()
        if out is None:
            return "crash", "no output"
        return "ok", "\n".join(g if isinstance(g, str) else repr(g) for _, g in out)
    except SystemExit as e:
        return "crash", "exit %s" % e
    except Exception as e:
        if any(c.__name__ == "CAMError" for c in type(e).__mro__):
            return "refused", str(e)
        return "crash", traceback.format_exc().strip().splitlines()[-1]
    finally:
        signal.alarm(0)
        owner.PostProcessorArgs = saved


class unhooked:
    """The post with every CAM WCS hook taken out, while it lasts."""

    def __enter__(self):
        self.saved = []
        for cls in (Processor.PostProcessor, Processor.WrapperPost):
            for n, current in list(cls.__dict__.items()):
                fn = current.__func__ if isinstance(current, staticmethod) else current
                original = getattr(fn, "_cam_wcs_original", None)
                if original is not None:
                    self.saved.append((cls, n, current))
                    setattr(cls, n, staticmethod(original) if isinstance(current, staticmethod) else original)
        return self

    def __exit__(self, *exc):
        for cls, n, current in self.saved:
            setattr(cls, n, current)


FEEDS = {1, 2, 3, 73, 81, 82, 83, 85, 86, 89}


def cuts_by_offset(text, xy=False):
    """{work offset: [feed move end points]} of G-code text in mm, or None if it is not G-code.
    xy: for a post that writes no Z, the end points at Z 0."""
    found, cur, motion, scale, offset, seen = {}, {}, None, 1.0, "G54", False
    for raw in text.splitlines():
        line = re.sub(r"\(.*?\)", "", raw).split(";")[0].strip()
        words = re.findall(r"([A-Za-z])\s*([-+]?\d*\.?\d+)", line)
        if not words:
            continue
        dynapath = re.fullmatch(r"E(\d\d)", line)  # Dynapath's work offsets: E01 is G54
        if dynapath:
            n = int(dynapath.group(1))
            offset = "G%d" % (53 + n) if n <= 6 else "G59.%d" % (n - 6)
            continue
        gs = [round(float(v), 1) for k, v in words if k.upper() == "G"]
        if 20.0 in gs:
            scale = 25.4
        if 21.0 in gs:
            scale = 1.0
        if 53.0 in gs:
            continue  # machine coordinates
        for g in gs:
            if 54.0 <= g <= 59.9:
                offset = "G%g" % g
                ps = [v for k, v in words if k.upper() == "P"]
                if g == 54.1 and ps:
                    offset += " P%d" % int(float(ps[0]))
            elif g == int(g) and int(g) in FEEDS | {0}:
                motion, seen = int(g), True
            elif g == 80.0:
                motion = None
        moved = False
        for k, v in words:
            if k.upper() in "XYZ":
                cur[k.upper()] = float(v) * scale
                moved = True
        if moved and motion in FEEDS and ("Z" in cur or xy):
            found.setdefault(offset, []).append((cur.get("X", 0.0), cur.get("Y", 0.0), cur.get("Z", 0.0)))
    return found if seen else None


def cuts_of(text, label, labels):
    """The feed move end points under the comment label, until another of labels."""
    pts, cur, active = [], {}, False
    names = {n.lower() for n in labels}
    for raw in text.splitlines():
        t = raw.strip()
        if t.startswith("(") and t[1:-1].lower() in names:
            active = t[1:-1].lower() == label.lower()
            continue
        words = re.findall(r"([A-Za-z])\s*([-+]?\d*\.?\d+)", re.sub(r"\(.*?\)", "", t))
        for k, v in words:
            if k.upper() in "XYZ":
                cur[k.upper()] = float(v)
        if active and words and words[0][0].upper() == "G" and round(float(words[0][1])) in FEEDS and "Z" in cur:
            pts.append((cur.get("X", 0.0), cur.get("Y", 0.0), cur["Z"]))
    return pts


def offsets_by_label(text, labels):
    """[(label, the work offset its first feed move cuts under)], in the order posted."""
    out, offset, label = [], "G54", None
    names = {n.lower(): n for n in labels}
    for raw in text.splitlines():
        t = raw.strip()
        if t.startswith("(") and t[1:-1].lower() in names:
            label = names[t[1:-1].lower()]
            continue
        words = re.findall(r"([A-Za-z])\s*([-+]?\d*\.?\d+)", re.sub(r"\(.*?\)", "", t))
        gs = [round(float(v), 1) for k, v in words if k.upper() == "G"]
        for g in gs:
            if 54.0 <= g <= 59.9:
                offset = "G%g" % g
        if label and gs and int(gs[0]) in FEEDS and any(k.upper() in "XYZ" for k, _ in words):
            out.append((label, offset))
            label = None
    return out


# what an index is in a post that writes its own words for a work offset or a move, on the
# indexed jobs (G55 is the side pocket's plane): never the G-code line of the others
INDEX_FORMS = {
    "heidenhain": r"Q339=\+2 [^\n]*\n\d+ L A[-+]\d",  # preset 2, then an L block
    "dynapath": r"(?m)^E02\nG0A-?\d",  # E02 is G55
}
INDEX_LINE = r"(?m)^G0 G55 A-?\d"  # the G-code posts: the work offset and the rotary on one line


def bounds(pts):
    return tuple(round(f(p[i] for p in pts), 2) for i in range(3) for f in (min, max))


def summary(found):
    return {k: bounds(v) for k, v in sorted(found.items())} if found else found


def same(a, b, tol=0.02, n=6):
    """Two summaries alike: the same work offsets, and the first n of their bounds."""
    return a.keys() == b.keys() and all(all(abs(x - y) <= tol for x, y in zip(a[k][:n], b[k][:n])) for k in a)


def steady(text):
    """text without the lines that tell when it was written"""
    return "\n".join(line for line in text.splitlines() if not re.search(r"(?i)output time|\d{4}-\d\d-\d\d \d\d:\d\d", line))


def jobs_of(doc):
    part = add_part(doc)
    jobs = {}
    plain, mp = make_job(doc, part, "Plain")
    pocket(plain, mp, "Plain Pocket", face_at(mp, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    facing(plain, "Plain Face", plain.Tools.Group[0])  # arcs
    jobs["plain"] = (plain, None)
    jobs["op1"] = (build_op1(doc, part)[0], None)
    op2, _, _, _, drill2 = build_op2(doc, part)
    jobs["op2"] = (op2, None)
    jobs["op2_drill_only"] = ({"job": op2, "operations": [drill2]}, None)  # Post Selected
    import Path.Dressup.Boundary as PathBoundary

    dressed, _, _, pocket_d, _ = build_op2(doc, part)
    DRESSED.append((PathBoundary.Create(pocket_d).Label, pocket_d.Label))  # on the WCS's pocket
    jobs["op2_dressup"] = (dressed, None)
    j, m2, wcs2, p2, _ = build_op2(doc, part)
    vise = PathWorkplane.createWorkplane(
        j, label="Vise 2", placement=Placement(wcs2.Placement.Base + Vector(150, 0, 0), wcs2.Placement.Rotation)
    )
    vise.Fixture = "G55"
    pocket(j, m2, "Vise2 Pocket", face_at(m2, AT.z + 8, small=1300), p2.ToolController).Workplane = vise
    jobs["op2_vise"] = (j, None)
    j3, _, wcs3, _, _ = build_op3(doc, part)
    jobs["op3"] = (j3, None)
    # the bevel pocket on a plane of its own, tilted to a top WCS, indexed by a B axis
    ix, mx = make_job(doc, part, "Indexed")
    from common import Sel, faces_facing, NORMAL, vertex_at

    model.wcs_from_selection(doc, [Sel(mx, [vertex_at(mx, AT + Vector(0, 0, 30))])], job=ix)
    top = pocket(ix, mx, "Top Pocket", face_at(mx, AT.z + 20, small=2500), ("5mm_Endmill", 1))
    bevel = PathWorkplane.createWorkplane(ix, label="Bevel", placement=wcs3.Placement)
    bevel.Fixture = "G55"
    side = pocket(ix, mx, "Bevel Pocket", faces_facing(mx, NORMAL)[1], top.ToolController)
    side.Workplane = bevel
    doc.recompute()
    side.setExpression("StartDepth", None)
    side.StartDepth = 0.0
    jobs["bevel"] = (ix, b_axis_machine())
    # one job on a 4th axis (A), its faces on index planes of their own work offsets: no
    # rotation strategy declared (G0 G55 A0), and DWO (the post programs the angle)
    from Machine.models.machine import RotationStrategy
    from common import build_indexed, fourth_axis

    bar = build_indexed(doc)[0]
    jobs["indexed"] = (bar, fourth_axis(RotationStrategy.NONE))
    jobs["indexed_dwo"] = (bar, fourth_axis(RotationStrategy.DWO))
    for job, _ in jobs.values():
        job = job["job"] if isinstance(job, dict) else job
        for tc in job.Tools.Group:  # some posts refuse a feed of 0
            tc.HorizFeed, tc.VertFeed = 600.0, 300.0
    doc.recompute()
    return jobs


def main():
    doc = FreeCAD.newDocument("CamWcsPosts")
    jobs = jobs_of(doc)

    # the cuts each job is to post, from posts the model tests check
    ref = {}
    for key, (job, machine) in jobs.items():
        kind, text = run(job, "haas" if machine else "linuxcnc", "export2", machine)
        ref[key] = cuts_by_offset(text) if kind == "ok" else None
        check("the reference posts %s" % key, ref[key], text[:200] if kind != "ok" else summary(ref[key]))
    dressup, base = DRESSED[0]
    _, dressed_text = run(jobs["op2_dressup"][0], "linuxcnc", "export2")
    _, plain_text = run(jobs["op2"][0], "linuxcnc", "export2")
    import Path.Base.Util as PathUtil

    labels = [dressup, base]
    for job in (jobs["op2"][0], jobs["op2_dressup"][0]):
        labels += [o.Label for o in job.Operations.Group] + [PathUtil.baseOp(o).Label for o in job.Operations.Group]
    got = cuts_of(dressed_text, dressup, labels) or cuts_of(dressed_text, base, labels)  # posted under its operation's name
    want = cuts_of(plain_text, base, labels) or cuts_of(plain_text, "Op2 Pocket", labels)
    check(
        "a dressup posts in the WCS's frame: its pocket's X, Y and depth (a boundary dressup "
        "leaves out the moves above the stock)",
        got and want and bounds(got)[:5] == bounds(want)[:5],
        "%s vs %s" % (bounds(got) if got else None, bounds(want) if want else None),
    )
    check(
        "posting the drill alone posts its holes, from the WCS",
        ref["op2_drill_only"] and same(summary(ref["op2_drill_only"]), {"G54": (10.0, 90.0, 10.0, 70.0, -12.0, -12.0)}),
        summary(ref["op2_drill_only"]),
    )

    # two operations in a row on one index plane, the output ordered by operation: FreeCAD
    # writes the job's own G54 before each, so the second needs its index line again
    from Machine.models.machine import RotationStrategy
    from common import build_indexed, faces_facing, fourth_axis
    from cam_wcs import model as wcs_model

    job, mdl, _, top, side, holes = build_indexed(doc)
    again = pocket(job, mdl, "Side Again", faces_facing(mdl, Vector(0, -1, 0))[1], top.ToolController)
    wcs_model.set_plane([again], side.Workplane)
    job.Operations.Group = [top, side, again, holes]
    for tc in job.Tools.Group:
        tc.HorizFeed, tc.VertFeed = 600.0, 300.0
    doc.recompute()
    labels = [o.Label for o in (top, side, again, holes)]
    want = [(top.Label, "G54"), (side.Label, "G55"), (again.Label, "G55"), (holes.Label, "G56")]
    for order in ("Fixture", "Operation"):
        job.OrderOutputBy, job.SplitOutput = order, False
        for name in ("linuxcnc", "haas"):
            kind, text = run(job, name, "export2", fourth_axis(RotationStrategy.NONE))
            got = offsets_by_label(text, labels) if kind == "ok" else text[:200]
            check(
                "ordered by %s, %s: each operation cuts under its plane's work offset, the second "
                "on G55 too" % (order.lower(), name),
                got == want,
                got,
            )

    # the index comes again after a tool change, as FreeCAD poses the rotary again: a tool
    # change macro may send it home. With one tool, the two G55 pockets share their index
    from common import tc as make_tc

    job.OrderOutputBy = "Fixture"
    for label, tool in (("one tool", top.ToolController), ("a tool change", None)):
        if tool is None:
            tool = make_tc(doc, job, "5mm_Endmill", 3)
            tool.HorizFeed, tool.VertFeed = 600.0, 300.0
        again.ToolController = tool
        doc.recompute()
        kind, text = run(job, "linuxcnc", "export2", fourth_axis(RotationStrategy.NONE))
        indexes = re.findall(r"(?m)^G0 (G5\d) A0\.000$", text) if kind == "ok" else text[:200]
        want = ["G54", "G55", "G56"] if label == "one tool" else ["G54", "G55", "G55", "G56"]
        check("ordered by fixture, %s between the G55 pockets: index lines %s" % (label, want), indexes == want, indexes)

    # the machine's Pre- and Post-Fixture blocks wrap a plane's own Fixture selection, as
    # FreeCAD writes them for any fixture; the index move follows on a line of its own
    for strategy, name in ((RotationStrategy.NONE, "linuxcnc"), (RotationStrategy.DWO, "haas")):
        machine = fourth_axis(strategy)
        machine.postprocessor_properties.update(pre_fixture_change="M0", post_fixture_change="M1")
        kind, text = run(jobs["indexed"][0], name, "export2", machine)
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        at = next((i for i, line in enumerate(lines) if re.search(r"\bG55\b", line)), None)
        check(
            "%s, rotation strategy %s, fixture blocks M0 and M1: they wrap the G55 selection, "
            "then the index move" % (name, strategy.name),
            kind == "ok" and at and lines[at - 1 : at + 2] == ["M0", "G55", "M1"] and re.match(r"G0 A-?\d", lines[at + 2]),
            lines[at - 2 : at + 4] if kind == "ok" and at else text[:200],
        )

    broken = {}  # (post, flow): how FreeCAD's own post fails here, without a WCS
    noted = []
    for name in POSTS:
        for flow in ["export"] if name.endswith("_legacy") else ["export2", "export"]:
            for key, (job, machine) in jobs.items():
                if flow == "export" and machine is not None:
                    if key == "indexed_dwo":
                        continue  # without a machine it is the same job as "indexed"
                    machine = None  # a job without a machine
                what = "%s %s %s" % (name, flow, key)
                kind, text = run(job, name, flow, machine)
                if kind == "ok":
                    with open(os.path.join(OUT, "%s.%s.%s.out" % (name, flow, key)), "w") as f:
                        f.write(text)
                if kind == "ok" and flow == "export2" and key in ("indexed", "indexed_dwo"):
                    form = INDEX_FORMS.get(name)
                    if form:
                        check(
                            "%s: the index in the post's own words, no G-code work offset" % what,
                            re.search(form, text) and not re.search(r"\bG5[4-9]\b", text),
                            text[:300],
                        )
                    elif name in ("linuxcnc", "haas", "fanuc"):
                        check("%s: the index on one line, G0 G55 A" % what, re.search(INDEX_LINE, text), text[:300])
                if key == "plain":
                    with unhooked():
                        kind2, text2 = run(job, name, flow, machine)
                    if kind == "crash" and kind2 == "crash":
                        broken[(name, flow)] = text
                        noted.append("%s: FreeCAD's own post fails here: %s" % (what, text))
                        continue
                    check(
                        "%s: as FreeCAD posts it" % what,
                        kind == kind2 and (kind != "ok" or steady(text) == steady(text2)),
                        "%s / %s" % (kind, kind2),
                    )
                    continue
                if kind == "crash":
                    if (name, flow) in broken:
                        noted.append("%s: FreeCAD's own post fails here: %s" % (what, text))
                        continue
                    check("%s: no crash" % what, False, text)
                    continue
                if kind == "refused":
                    check(
                        "%s: refused, for %s, which it cannot write" % (what, NEEDS.get(key, "nothing")),
                        key in NEEDS and any(r in text for r in REFUSALS),
                        text[:240],
                    )
                    continue
                if name in NOT_GCODE:
                    noted.append("%s: posted, %d characters, not G-code: not compared" % (what, len(text)))
                    continue
                xy = name in XY_ONLY
                found = cuts_by_offset(text, xy)
                check(
                    "%s: the cuts%s and work offsets of the reference" % (what, " (X, Y)" if xy else ""),
                    found and ref[key] is not None and same(summary(found), summary(ref[key]), n=4 if xy else 6),
                    "%s vs %s" % (summary(found), summary(ref[key])),
                )
    for line in noted:
        print("NOTE " + line, flush=True)


try:
    main()
except Exception:
    traceback.print_exc()
    RESULTS.append(("exception", False))
failed = [n for n, ok in RESULTS if not ok]
print("%d pass, %d fail" % (len(RESULTS) - len(failed), len(failed)), flush=True)
os._exit(1 if failed else 0)
