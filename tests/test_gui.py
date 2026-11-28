# SPDX-License-Identifier: LGPL-2.1-or-later
"""GUI test for CAM WCS: the WCS button, the WCS row in the Job editor and the CAM Simulator.
Run with tests/run_gui_test.sh, on the document tests/run_tests.sh saves."""

import os
import sys
import time
import traceback

import FreeCAD
import FreeCADGui
import Part
from PySide import QtCore, QtGui

OUT = os.environ["OUT"]
sys.path.insert(0, os.path.join(os.environ["CAM_WCS_REPO"], "tests"))
LOG = open(os.path.join(OUT, "gui.log"), "w")
RESULTS = []


def log(msg):
    LOG.write(msg + "\n")
    LOG.flush()


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    log("%s %s %s" % ("PASS" if ok else "FAIL", name, detail))


def settle(n=10):
    for _ in range(n):
        QtGui.QApplication.processEvents()
        time.sleep(0.05)
    QtGui.QApplication.processEvents()


def watchdog():
    """Close any dialog that should not be there, so the test never waits for a click."""
    for w in QtGui.QApplication.topLevelWidgets():
        if isinstance(w, QtGui.QDialog) and w.isVisible():
            text = w.text() if isinstance(w, QtGui.QMessageBox) else w.windowTitle()
            log("UNEXPECTED dialog %s: %r" % (w.metaObject().className(), text))
            RESULTS.append(False)
            w.reject()


def shot(widget, name):
    widget.grab().save(os.path.join(OUT, name))
    log("screenshot %s" % name)


def model_face(obj, z):
    faces = [
        "Face%d" % (i + 1)
        for i, f in enumerate(obj.Shape.Faces)
        if isinstance(f.Surface, Part.Plane) and abs(f.BoundBox.ZMin - z) < 1e-6 and f.BoundBox.ZLength < 1e-6
    ]
    return max(faces, key=lambda n: obj.Shape.getElement(n).Area)


def vertex(obj, point):
    return [
        "Vertex%d" % (i + 1) for i, v in enumerate(obj.Shape.Vertexes) if (v.Point - point).Length < 1e-6
    ][0]


def main():
    import Path.Main.Workplane as PathWorkplane

    from cam_wcs import model
    from common import add_part, build_op2

    mw = FreeCADGui.getMainWindow()
    mw.resize(1400, 900)
    FreeCADGui.activateWorkbench("CAMWorkbench")
    doc = FreeCAD.newDocument("CamWcsGui")
    doc.UndoMode = 1
    settle(10)
    part = add_part(doc)
    op2, clone, wcs, pocket, _ = build_op2(doc, part)
    PathWorkplane.createWorkplane(
        op2,
        label="Other",
        placement=FreeCAD.Placement(wcs.Placement.Base + FreeCAD.Vector(5, 5, 0), wcs.Placement.Rotation),
    )
    doc.recompute()
    FreeCADGui.SendMsgToActiveView("ViewFit")
    settle(20)

    # the button, after CAM's Work Plane
    found = False
    for bar in mw.findChildren(QtGui.QToolBar):
        texts = [a.text() for a in bar.actions()]
        if "Work Plane" in texts:
            i = texts.index("Work Plane")
            found = i + 1 < len(texts) and texts[i + 1] == "WCS"
            log("toolbar %s: %s" % (bar.objectName(), texts))
    check("the WCS button is next to Work Plane", found)

    # the Job editor
    FreeCADGui.ActiveDocument.setEdit(op2)
    settle(30)
    panel = op2.ViewObject.Proxy.taskPanel
    row = getattr(panel, "_camWcsRow", None)
    check("the Job editor has the WCS row", row is not None)
    for tabs in panel.form.findChildren(QtGui.QTabWidget) + ([panel.form] if isinstance(panel.form, QtGui.QTabWidget) else []):
        for i in range(tabs.count()):
            if tabs.widget(i).objectName() == "tabSetup":
                tabs.setCurrentIndex(i)
    settle(10)
    check("it shows the job's WCS", row.combo.currentText() == wcs.Label, row.combo.currentText())
    check("and what is on it", row.status.text().startswith("%s is the WCS: 2 operations" % wcs.Label), row.status.text())
    shot(row.group, "editor-row.png")
    shot(mw, "editor-window.png")

    row.combo.setCurrentIndex(row.combo.findData(""))
    settle(10)
    check("None clears the WCS, and its operations follow", model.wcs_of(op2) is None and pocket.Workplane is None, row.status.text())
    row.combo.setCurrentIndex(row.combo.findData(wcs.Name))
    settle(10)
    check("picking it again puts them back", model.wcs_of(op2) == wcs and pocket.Workplane == wcs)

    corner = clone.Shape.BoundBox
    far_corner = FreeCAD.Vector(corner.XMax, corner.YMin, corner.ZMin)
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.Selection.addSelection(doc.Name, clone.Name, model_face(clone, corner.ZMin))
    FreeCADGui.Selection.addSelection(doc.Name, clone.Name, vertex(clone, far_corner))
    row.create.click()
    settle(20)
    new = model.wcs_of(op2)
    check(
        "New from Selection makes a WCS on the face, origin at the vertex",
        new is not None and new != wcs and (new.Placement.Base - far_corner).Length < 1e-6 and pocket.Workplane == new,
        "%s %s" % (new.Label if new else None, new.Placement if new else ""),
    )
    new_name = new.Name if new else ""
    panel.reject()
    settle(20)
    check(
        "Cancel undoes it all",
        model.wcs_of(op2) == wcs and pocket.Workplane == wcs and doc.getObject(new_name) is None,
    )

    # the button on a selected work plane
    other = doc.getObjectsByLabel("Other")[0]
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.Selection.addSelection(other)
    FreeCADGui.runCommand("CamWcs_Set")
    settle(10)
    check("the button makes a selected work plane the WCS", model.wcs_of(op2) == other and pocket.Workplane == other)
    doc.undo()
    settle(10)
    check("and Undo takes it back", model.wcs_of(op2) == wcs and pocket.Workplane == wcs)
    FreeCADGui.Selection.clearSelection()

    # the CAM Simulator, cutting Op2 as it sits on the machine
    moved = []
    original = model.moved

    def record(shape, placement):
        result = original(shape, placement)
        moved.append(result.BoundBox)
        return result

    model.moved = record
    FreeCADGui.runCommand("CAM_SimulatorGL")
    settle(20)
    jobs = mw.findChild(QtGui.QComboBox, "comboJobs")
    index = jobs.findText("Op2")
    jobs.setCurrentIndex(index)
    settle(10)
    play = mw.findChild(QtGui.QToolButton, "toolButtonPlay")
    play.click()
    for _ in range(60):
        settle(4)
    model.moved = original
    stock = moved[0] if moved else None
    check(
        "the simulator gets the stock in the WCS: X -1..101 Y -1..81 Z -31..1",
        stock is not None
        and all(
            abs(a - b) < 1e-6
            for a, b in zip(
                (stock.XMin, stock.XMax, stock.YMin, stock.YMax, stock.ZMin, stock.ZMax),
                (-1, 101, -1, 81, -31, 1),
            )
        ),
        str(stock),
    )
    shot(mw, "simulator.png")

    # planes with one tool axis are one index position, whichever way their X points
    from types import SimpleNamespace

    from cam_wcs import gui as wcs_gui

    tilt = FreeCAD.Rotation(FreeCAD.Vector(0, 1, 0), 32)
    spun = tilt.multiply(FreeCAD.Rotation(FreeCAD.Vector(0, 0, 1), 90))  # its +Z, X turned 90
    planes = (("tilted", tilt), ("tilted, X turned", spun), ("level", FreeCAD.Rotation()))
    fakes = [
        SimpleNamespace(Label=name, Placement=wcs.Placement.multiply(FreeCAD.Placement(FreeCAD.Vector(), r)))
        for name, r in planes
    ]
    groups = wcs_gui.poses(wcs, fakes)
    names = [[op.Label for op in members] for _, members in groups]
    check(
        "planes with one tool axis share an index position, the first one's turn its frame",
        names == [["tilted", "tilted, X turned"], ["level"]] and groups[0][0].isSame(tilt, 1e-9),
        str(names),
    )
    FreeCADGui.Control.closeDialog()
    settle(10)


timer = QtCore.QTimer()
timer.timeout.connect(watchdog)
timer.start(500)
try:
    main()
except Exception:
    log(traceback.format_exc())
    RESULTS.append(False)
log("%d pass, %d fail" % (sum(RESULTS), len(RESULTS) - sum(RESULTS)))
LOG.close()
os._exit(0)
