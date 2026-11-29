# SPDX-License-Identifier: LGPL-2.1-or-later
"""Makes the README pictures in FreeCAD 26.3. Run with docs/make_screenshots.sh, which also
turns the simulator frames into docs/images/simulator.gif."""

import os
import sys
import time
import traceback

import FreeCAD
import FreeCADGui
from PySide import QtGui

IMAGES = os.environ["IMAGES"]
FRAMES = os.environ["FRAMES"]
sys.path.insert(0, os.path.join(os.environ["CAM_WCS_REPO"], "tests"))
LOG = open(os.path.join(IMAGES, "make_screenshots.log"), "w")
# The Addon Manager shows a README image as is only while it is narrower than 97% of its
# README view (about 740 px in its default 800 px window); wider ones are shrunk without
# smoothing and the text breaks up. GitHub's README column is wider, so this suits both.
MAX_WIDTH = 720
# The simulator GIF: each setup seen from the same side of the part throughout, the
# part never moving; frames per setup, held frames at its end, crossfade between setups.
# (job, camera looking along, simulator speed-ups (x1 2 5 10 25 50), caption)
SETUPS = (
    ("Op1", (-0.4, 1, -0.65), 3, "Op1: WCS on the top"),
    ("Op2", (-0.4, 1, 0.65), 3, "Op2: WCS on the bottom"),
    ("Op3", (-1, 0.9, -0.45), 5, "Op3: WCS on the 32° bevel"),
)
PER_SETUP, HOLD, FADE = 48, 14, 6


def save(pixmap, name):
    """Save a screenshot, refusing any that would be blurred where the README is shown."""
    if pixmap.devicePixelRatio() != 1:
        raise RuntimeError("%s: scale factor %s, not 1" % (name, pixmap.devicePixelRatio()))
    if pixmap.width() > MAX_WIDTH:
        raise RuntimeError("%s: %d px wide, more than %d" % (name, pixmap.width(), MAX_WIDTH))
    pixmap.save(os.path.join(IMAGES, name))
    LOG.write("%s %dx%d\n" % (name, pixmap.width(), pixmap.height()))


def settle(n=10):
    """Process events for n * 50 ms: the tree, the 3D view and Draft update on timers."""
    for _ in range(n):
        QtGui.QApplication.processEvents()
        time.sleep(0.05)
    QtGui.QApplication.processEvents()


def widget(kind):
    """The live widget whose class name holds kind."""
    import shiboken6

    for w in QtGui.QApplication.allWidgets():
        if shiboken6.isValid(w) and kind in w.metaObject().className() and w.isVisible():
            return w
    return None


def named(name):
    import shiboken6

    for w in QtGui.QApplication.allWidgets():
        if shiboken6.isValid(w) and w.objectName() == name:
            return w
    raise RuntimeError("no widget %s" % name)


def view3d():
    """The document's 3D view: which view is active depends on window focus."""
    return FreeCADGui.ActiveDocument.mdiViewsOfType("Gui::View3DInventor")[0]


def docks(mw, names):
    return [d for d in mw.findChildren(QtGui.QDockWidget) if d.objectName() in names]


def looking(direction):
    """The camera orientation that looks along direction with the document's Z up."""
    back = -FreeCAD.Vector(*direction).normalize()  # a camera looks down its own -Z
    right = FreeCAD.Vector(0, 0, 1).cross(back).normalize()
    up = back.cross(right)
    return FreeCAD.Rotation(
        FreeCAD.Matrix(right.x, up.x, back.x, 0, right.y, up.y, back.y, 0, right.z, up.z, back.z, 0, 0, 0, 0, 1)
    )


def fit_on(view, direction, obj, margin=1.3):
    """Look along direction at obj, fitted with some margin."""
    view.setCameraOrientation(looking(direction))
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.Selection.addSelection(obj)
    FreeCADGui.SendMsgToActiveView("ViewSelection")
    FreeCADGui.Selection.clearSelection()
    settle(20)
    cam = view.getCameraNode()
    if cam.getTypeId().getName() == "OrthographicCamera":
        cam.height.setValue(cam.height.getValue() * margin)
    settle(20)


def chain_stock(doc, before, after):
    """after's stock: what before leaves (the In-process Stock add-on)."""
    import Path.Main.Job as PathJob
    import Path.Main.Stock as PathStock
    from inprocess_stock import feature

    stock = feature.create(before)
    doc.recompute()
    clone = PathJob.createResourceClone(after, stock, "Stock", "Stock")
    PathStock.SetupStockObject(clone, PathStock.StockType.Unknown)
    old = after.Stock
    after.Stock = clone
    doc.removeObject(old.Name)
    for op in after.Operations.Group:
        op.touch()
    doc.recompute()
    stock.ViewObject.Visibility = False
    return stock


def simulate(mw, job, direction, faster, index):
    """Run the CAM Simulator on job, seen from direction in the document (the part not
    moving), and save its frames. The simulator copies the 3D view's camera when it opens,
    and draws the job in its WCS: so the camera it gets is the one direction gives, turned
    into the WCS."""
    from cam_wcs import model

    view = view3d()
    seen = looking(direction)
    view.setCameraOrientation(model.wcs_of(job).Placement.Rotation.inverted().multiply(seen))
    settle(5)
    FreeCADGui.runCommand("CAM_SimulatorGL")
    settle(20)
    jobs = named("comboJobs")
    jobs.setCurrentIndex(jobs.findText(job.Label))
    settle(10)
    named("toolButtonPlay").click()
    settle(10)
    for _ in range(faster):
        named("fasterButton").click()
    stage = named("stageSlider")
    start = stage.value()
    settle(10)
    if stage.value() == start:
        named("playButton").click()
    gl = widget("DlgCAMSimulator")
    paths = []

    def grab():  # each frame straight to a file: a long run does not pile up in memory
        path = os.path.join(FRAMES, "raw-%d-%04d.png" % (index, len(paths)))
        if not gl.grab().toImage().save(path):
            raise RuntimeError("could not save the simulator frame %s" % path)
        paths.append(path)

    for _ in range(3000):
        grab()
        if stage.value() >= stage.maximum():
            break
        settle(2)
    grab()
    LOG.write("%s: %d frames, stage %d of %d\n" % (job.Label, len(paths), stage.value(), stage.maximum()))
    FreeCADGui.Control.closeDialog()
    settle(10)
    import shiboken6

    closed = []
    for sub in mw.findChild(QtGui.QMdiArea).subWindowList():
        if shiboken6.isValid(sub) and "CAM Simulator" in sub.windowTitle():
            closed.append(sub.windowTitle())
            sub.close()  # the next job opens a new one, which takes the camera it is given
    settle(20)
    LOG.write("closed %s\n" % closed)
    return paths


def gif_frames(segments):
    """The frames of simulator.gif: each setup evenly sampled down to PER_SETUP frames, its
    end held, a crossfade into the next, and its caption on every frame."""
    from PIL import Image, ImageDraw, ImageFont

    font = None
    for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",):
        if os.path.exists(path):
            font = ImageFont.truetype(path, 17)
    font = font or ImageFont.load_default()

    def captioned(image, caption):
        image = image.convert("RGB")
        draw = ImageDraw.Draw(image)
        box = draw.textbbox((12, 10), caption, font=font)
        draw.rectangle((box[0] - 8, box[1] - 6, box[2] + 8, box[3] + 6), fill=(255, 255, 255))
        draw.text((12, 10), caption, fill=(30, 36, 44), font=font)
        return image

    out = []
    previous = None
    for paths, caption in segments:
        step = max(1, len(paths) / PER_SETUP)
        picked = [paths[min(int(i * step), len(paths) - 1)] for i in range(min(PER_SETUP, len(paths)))]
        picked.append(paths[-1])
        images = [captioned(Image.open(p), caption) for p in picked]
        if previous is not None:
            for i in range(1, FADE + 1):
                out.append(Image.blend(previous, images[0], i / (FADE + 1)))
        out.extend(images)
        out.extend([images[-1]] * HOLD)
        previous = images[-1]
    for i, image in enumerate(out):
        image.save(os.path.join(FRAMES, "gif-%04d.png" % i))
    LOG.write("simulator.gif: %d frames, %dx%d\n" % (len(out), out[0].width, out[0].height))


def main():
    from cam_wcs import model
    from common import add_part, build_indexed, build_op1, build_op2, build_op3

    view_prefs = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/View")
    view_prefs.SetBool("UseNavigationAnimations", False)
    view_prefs.SetFloat("LocalCoordinateSystemSize", 0.35)  # WCS axes in proportion to the part
    mw = FreeCADGui.getMainWindow()
    if mw.devicePixelRatioF() != 1:
        raise RuntimeError("scale factor %s: run docs/make_screenshots.sh" % mw.devicePixelRatioF())
    mw.resize(1400, 860)
    for dock in docks(mw, ("Report view", "Python console", "Selection view")):
        dock.hide()
    FreeCADGui.activateWorkbench("CAMWorkbench")
    doc = FreeCAD.newDocument("Example")
    settle()
    part = add_part(doc)
    op1 = build_op1(doc, part)[0]
    op2 = build_op2(doc, part)[0]
    op3 = build_op3(doc, part)[0]
    jobs = {"Op1": op1, "Op2": op2, "Op3": op3}
    chain_stock(doc, op1, op2)
    chain_stock(doc, op2, op3)
    indexed = build_indexed(doc, axis="Y")[0]  # a B axis
    settle(20)

    # 1. the WCS row in Op2's Job editor
    FreeCADGui.ActiveDocument.setEdit(op2)
    settle(30)
    panel = op2.ViewObject.Proxy.taskPanel
    for tabs in panel.form.findChildren(QtGui.QTabWidget) + (
        [panel.form] if isinstance(panel.form, QtGui.QTabWidget) else []
    ):
        for i in range(tabs.count()):
            if tabs.widget(i).objectName() == "tabSetup":
                tabs.setCurrentIndex(i)
    settle(10)
    save(panel._camWcsRow.group.grab(), "wcs-row.png")
    panel.reject()
    settle(20)

    # 1b. the indexed job's Workplan: each toolpath's plane
    FreeCADGui.ActiveDocument.setEdit(indexed)
    settle(30)
    panel = indexed.ViewObject.Proxy.taskPanel
    for tabs in panel.form.findChildren(QtGui.QTabWidget) + (
        [panel.form] if isinstance(panel.form, QtGui.QTabWidget) else []
    ):
        for i in range(tabs.count()):
            if tabs.widget(i).objectName() == "tabWorkplan":
                tabs.setCurrentIndex(i)
    planes = panel._camWcsPlanes
    planes.tree.topLevelItem(1).setSelected(True)
    planes.combo.setCurrentIndex(planes.combo.findText("Indexed B Right"))
    planes.axis.setCurrentIndex(planes.axis.findData("Y"))
    settle(10)
    save(panel.form.grab(), "workplan.png")
    panel.reject()
    settle(20)

    # 2. the three jobs' toolpaths on the part, which never moved, and their WCSs. Hiding a
    # group hides what is in it, so groups first, then what is to be seen. A hidden Job also
    # leaves out its origin marker at the document's origin, which is not program zero here.
    keep = set(op1.Operations.Group + op2.Operations.Group + op3.Operations.Group)
    keep.discard(op3.Operations.Group[0])  # the bevel's facing passes would hide the rest
    keep.add(op3.Model.Group[0])
    for job in jobs.values():
        plane = model.wcs_of(job)
        keep.add(plane)
        keep.update(f for f in plane.OriginFeatures if not getattr(f, "Role", "").endswith("_Plane"))
    groups = [o for o in doc.Objects if model.is_job(o) or o.TypeId == "App::DocumentObjectGroup"]
    for o in groups:
        o.ViewObject.Visibility = False
    for o in doc.Objects:
        if o.ViewObject and o not in groups and o.TypeId != "App::Origin":
            o.ViewObject.Visibility = o in keep
    op3.Model.Group[0].ViewObject.Transparency = 55
    bars = [t for t in mw.findChildren(QtGui.QToolBar) if t.isVisible()]
    for t in bars:
        t.hide()
    for dock in docks(mw, ("Model", "Combo View")):
        dock.hide()
    mw.resize(MAX_WIDTH, 480)
    settle(20)
    fit_on(view3d(), (-1, 1.2, -0.8), op3.Model.Group[0], margin=1.12)
    save(widget("View3DInventor").grab(), "toolpaths.png")

    # 3. the CAM Simulator, the three setups one after the other
    segments = []
    for index, (label, direction, faster, caption) in enumerate(SETUPS):
        segments.append((simulate(mw, jobs[label], direction, faster, index), caption))
    gif_frames(segments)
    for t in bars:
        t.show()
    LOG.write("done\n")


ok = False
try:
    main()
    ok = True
except Exception:
    LOG.write(traceback.format_exc())
LOG.close()
os._exit(0 if ok else 1)
