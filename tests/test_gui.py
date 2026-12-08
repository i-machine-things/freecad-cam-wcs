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
    other = PathWorkplane.createWorkplane(
        op2,
        label="Other",
        placement=FreeCAD.Placement(wcs.Placement.Base + FreeCAD.Vector(5, 5, 0), wcs.Placement.Rotation),
    )
    doc.recompute()
    FreeCADGui.SendMsgToActiveView("ViewFit")
    settle(20)
    shown = {f.Role: f.ViewObject.Visibility for f in other.OriginFeatures}
    check(
        "a new work plane (CAM's own) is shown: its axes and origin, not its datum planes",
        other.ViewObject.Visibility
        and all(shown[r] for r in ("X_Axis", "Y_Axis", "Z_Axis", "Origin"))
        and not any(shown[r] for r in ("XY_Plane", "XZ_Plane", "YZ_Plane")),
        "%s %s" % (other.ViewObject.Visibility, shown),
    )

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
    check("and no text while nothing is wrong", row.status.isHidden() and not row.status.text(), row.status.text())
    check("nor an explanation line", panel.form.findChild(QtGui.QLabel, "camWcsHint") is None)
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
    check("and shows it", new is not None and new.ViewObject.Visibility)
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

    # 3.5D: the Workplan's plane column and row, and the simulator one index position at a time
    from common import build_indexed

    job4, m4, wcs4, top4, front4, back4 = build_indexed(doc)
    FreeCADGui.ActiveDocument.setEdit(job4)
    settle(30)
    panel = job4.ViewObject.Proxy.taskPanel
    planes = getattr(panel, "_camWcsPlanes", None)
    check("the Workplan has the Plane column and row", planes is not None)
    for tabs in panel.form.findChildren(QtGui.QTabWidget) + (
        [panel.form] if isinstance(panel.form, QtGui.QTabWidget) else []
    ):
        for i in range(tabs.count()):
            if tabs.widget(i).objectName() == "tabWorkplan":
                tabs.setCurrentIndex(i)
    settle(10)
    tree = planes.tree
    column = [tree.topLevelItem(i).text(planes.column) for i in range(tree.topLevelItemCount())]
    check(
        "it lists each operation's plane",
        column == ["Indexed WCS (WCS, G54)", "Indexed Front (X+90°, G55)", "Indexed Back (X-90°, G56)"],
        str(column),
    )
    shot(panel.form, "workplan.png")
    check(
        "with no rotation strategy, the tooltips say each work offset holds its face's rotary position",
        "holds the rotary's position" in planes.offset.toolTip() and "rotary's position" in planes.add.toolTip(),
        planes.offset.toolTip(),
    )
    from cam_wcs import model as wcs_model

    saved_mode = wcs_model.job_index_mode
    wcs_model.job_index_mode = lambda job: "programmed"
    try:
        panel.form.setCurrentIndex(0)  # the Workplan shown again: the machine may have changed
        for tabs in [panel.form]:
            for i in range(tabs.count()):
                if tabs.widget(i).objectName() == "tabWorkplan":
                    tabs.setCurrentIndex(i)
        settle(5)
        programmed = planes.offset.toolTip(), planes.add.toolTip()
    finally:
        wcs_model.job_index_mode = saved_mode
        planes.explain()
    check(
        "with a programmed rotary, they say every work offset is set with the rotary at 0",
        "with the rotary at 0" in programmed[0] and "with the rotary at 0" in programmed[1],
        programmed[0],
    )
    back_plane = back4.Workplane
    front_plane = front4.Workplane

    def listed():
        return [tree.topLevelItem(i).text(planes.column) for i in range(tree.topLevelItemCount())]

    first = listed()
    tree.clearSelection()
    tree.setCurrentItem(tree.topLevelItem(1))
    settle(5)
    check(
        "selecting an operation puts its plane and work offset in the boxes below",
        planes.combo.currentData() == front_plane.Name and planes.offset.currentText() == "G55",
        "%s / %s" % (planes.combo.currentText(), planes.offset.currentText()),
    )
    import Path.Base.Util as PathUtil

    unplaced = PathUtil.baseOp(tree.topLevelItem(2).data(planes.panel.DataObject, 0))
    kept_plane = unplaced.Workplane
    unplaced.Workplane = None
    tree.clearSelection()
    tree.setCurrentItem(tree.topLevelItem(2))
    settle(5)
    check(
        "an operation on no plane shows none, and no work offset to edit",
        planes.combo.currentIndex() == -1 and planes.offset.currentText() == "" and planes.plane() is None,
        "%r / %r" % (planes.combo.currentText(), planes.offset.currentText()),
    )
    unplaced.Workplane = kept_plane
    tree.clearSelection()
    tree.setCurrentItem(tree.topLevelItem(1))
    settle(5)
    planes.make.click()  # the wrong pick
    settle(20)
    check(
        "Make WCS on a plane in use: each operation keeps its plane, the old WCS takes its work offset",
        model.wcs_of(job4) == front_plane
        and (top4.Workplane, front4.Workplane, back4.Workplane) == (wcs4, front_plane, back_plane)
        and (wcs4.Fixture, front_plane.Fixture) == ("G55", "")
        and planes.status.isHidden() and not planes.status.text(),
        planes.status.text(),
    )
    tree.setCurrentItem(tree.topLevelItem(0))  # an operation on the old WCS
    settle(5)
    planes.make.click()
    settle(20)
    check(
        "picking an operation on the old WCS and Make WCS puts it all back",
        model.wcs_of(job4) == wcs4 and listed() == first,
        str(listed()),
    )
    tree.clearSelection()
    tree.topLevelItem(0).setSelected(True)
    tree.topLevelItem(1).setSelected(True)
    planes.combo.setCurrentIndex(planes.combo.findData(back_plane.Name))
    planes.apply.click()
    settle(20)
    column = [tree.topLevelItem(i).text(planes.column) for i in range(tree.topLevelItemCount())]
    check(
        "Set for Selected puts the two selected on that plane",
        top4.Workplane == back_plane and front4.Workplane == back_plane and column[0] == column[2],
        planes.status.text(),
    )
    check("the index axis is X for a job without a B axis", planes.axis.currentData() == "X")
    back_plane.Fixture = ""  # lost its work offset, with three operations on it
    planes.fill_column()
    lost = listed()
    planes.angle.setValue(-90)
    planes.add.click()
    settle(20)
    check(
        "Add Index Plane at a plane in use without a work offset gives it the next one, and its "
        "operations' Plane column says so",
        back_plane.Fixture == "G56" and "G56" not in lost[0]
        and listed() == ["Indexed Back (X-90°, G56)"] * 3 and planes.status.isHidden(),
        "%s %s -> %s" % (back_plane.Fixture, lost, listed()),
    )
    planes.angle.setValue(45)
    planes.add.click()
    settle(20)
    check(
        "Add Index Plane makes one turned 45 degrees, on the next work offset",
        planes.combo.currentText() == "Indexed X+45°" and planes.offset.currentText() == "G57"
        and planes.status.isHidden(),
        planes.status.text(),
    )
    added = doc.getObject(planes.combo.currentData() or "")
    check("and shows it", added is not None and added.ViewObject.Visibility, added.Label if added else "none")

    planes.combo.setCurrentIndex(planes.combo.findData(back_plane.Name))
    settle(5)
    check("the work offset shows the plane's", planes.offset.currentText() == "G56", planes.offset.currentText())
    planes.offset_picked("G54")
    check(
        "G54, the WCS's (B0), is refused for it",
        back_plane.Fixture == "G56" and "home position" in planes.status.text() and not planes.status.isHidden(),
        planes.status.text(),
    )
    planes.offset_picked("G58")
    check(
        "a free one is set, and the message goes",
        back_plane.Fixture == "G58" and planes.offset.currentText() == "G58" and planes.status.isHidden(),
        planes.status.text(),
    )
    planes.combo.setCurrentIndex(planes.combo.findData(front_plane.Name))
    planes.make.click()
    settle(20)
    check(
        "Make WCS makes that plane the home position on the job's work offset",
        model.wcs_of(job4) == front_plane and front_plane.Fixture == "" and planes.offset.currentText() == "G54",
        planes.status.text(),
    )

    from common import faces_facing

    check(
        "the Workplan tab has no axis box: a plane from the selection takes its axes from the WCS",
        not hasattr(planes, "faceAxis") and planes.fromSelection.text() == "New from Selection"
        and planes.atWcs.text() == "Origin at the WCS origin" and not planes.atWcs.isChecked(),
    )
    before_planes = len(model.workplanes_of(job4))
    far = max(m4.Shape.Vertexes, key=lambda v: (v.Point - front_plane.Placement.Base).Length).Point
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.Selection.addSelection(doc.Name, m4.Name, vertex(m4, far))
    planes.fromSelection.click()
    settle(20)
    selplane = doc.getObject(planes.combo.currentData() or "")
    check(
        "New from Selection: a vertex makes a plane at it with the WCS's tilt (the WCS is turned a quarter from "
        "the document's axes), on the next work offset, and the WCS stays",
        selplane is not None
        and len(model.workplanes_of(job4)) == before_planes + 1
        and model.wcs_of(job4) == front_plane
        and selplane.Placement.Rotation.isSame(front_plane.Placement.Rotation, 1e-9)
        and not selplane.Placement.Rotation.isSame(FreeCAD.Rotation(), 1e-3)
        and (selplane.Placement.Base - far).Length < 1e-6
        and selplane.AttachmentSupport[0][0] == front_plane
        and selplane.Label == "Indexed Plane"
        and selplane.Fixture == "G59" and planes.offset.currentText() == "G59" and planes.status.isHidden(),
        planes.status.text(),
    )
    check("and shows it", selplane is not None and selplane.ViewObject.Visibility)
    row = panel._camWcsRow
    check(
        "the Setup tab's WCS box lists it too",
        selplane is not None and row.combo.findData(selplane.Name) >= 0,
        [row.combo.itemText(i) for i in range(row.combo.count())],
    )
    selplane_name = selplane.Name if selplane else ""
    FreeCADGui.Selection.clearSelection()
    far_end = faces_facing(m4, FreeCAD.Vector(1, 0, 0))[0]
    FreeCADGui.Selection.addSelection(doc.Name, m4.Name, far_end)
    planes.fromSelection.click()
    settle(20)
    faceplane = doc.getObject(planes.combo.currentData() or "")
    z, x = FreeCAD.Vector(0, 0, 1), FreeCAD.Vector(1, 0, 0)
    turned_x = front_plane.Placement.Rotation.multVec(FreeCAD.Rotation(FreeCAD.Vector(0, 1, 0), 90).multVec(x))
    check(
        "a face: Z its normal, X the WCS's X turned the shortest way to it; another work offset, the WCS stays",
        faceplane is not None
        and faceplane != selplane
        and len(model.workplanes_of(job4)) == before_planes + 2
        and model.wcs_of(job4) == front_plane
        and faceplane.Placement.Rotation.multVec(z).isEqual(x, 1e-6)
        and faceplane.Placement.Rotation.multVec(x).isEqual(turned_x, 1e-6)
        and faceplane.Fixture not in ("", selplane.Fixture),
        "%s %s" % (planes.status.text(), faceplane.Placement if faceplane else None),
    )
    check(
        "like an index plane, it is attached to the WCS with the delta angle from it (a quarter about Y) as its "
        "offset, and named by it: Right",
        faceplane is not None
        and faceplane.MapMode == "ObjectXY" and faceplane.AttachmentSupport[0][0] == front_plane
        and faceplane.AttachmentOffset.Rotation.isSame(FreeCAD.Rotation(FreeCAD.Vector(0, 1, 0), 90), 1e-9)
        and faceplane.Label == "Indexed Right" and planes.status.isHidden(),
        "%s %s" % (faceplane.Label if faceplane else None, faceplane.AttachmentOffset if faceplane else None),
    )
    faceplane_name = faceplane.Name if faceplane else ""
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.Selection.addSelection(doc.Name, m4.Name, far_end)
    FreeCADGui.Selection.addSelection(doc.Name, front_plane.Name)  # the WCS, picked in the tree
    planes.fromSelection.click()
    settle(20)
    centred = doc.getObject(planes.combo.currentData() or "")
    quarter_y = FreeCAD.Placement(FreeCAD.Vector(), FreeCAD.Rotation(FreeCAD.Vector(0, 1, 0), 90))
    check(
        "the face with the WCS picked in the tree: a plane on the WCS's origin turned to the face, as Add Index "
        "Plane makes it",
        centred is not None and centred not in (faceplane, selplane, front_plane)
        and centred.AttachmentSupport[0][0] == front_plane and centred.AttachmentOffset.isSame(quarter_y, 1e-9)
        and (centred.Placement.Base - front_plane.Placement.Base).Length < 1e-6
        and len(model.workplanes_of(job4)) == before_planes + 3,
        "%s %s" % (planes.status.text(), centred.AttachmentOffset if centred else None),
    )
    centred_name = centred.Name if centred else ""
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.Selection.addSelection(doc.Name, m4.Name, far_end)
    planes.atWcs.setChecked(True)
    planes.fromSelection.click()
    settle(20)
    planes.atWcs.setChecked(False)
    check(
        "the face alone with Origin at the WCS origin ticked: that plane, already there",
        planes.combo.currentData() == centred_name and len(model.workplanes_of(job4)) == before_planes + 3
        and planes.status.isHidden(),
        planes.status.text(),
    )
    FreeCADGui.Selection.clearSelection()
    planes.fromSelection.click()
    settle(5)
    check(
        "nothing selected: it says what to select",
        "Select a planar face" in planes.status.text() and not planes.status.isHidden(),
        planes.status.text(),
    )
    planes.combo.setCurrentIndex(planes.combo.findData(front_plane.Name))  # the WCS: nothing to do
    planes.make.click()
    settle(5)
    check("the next thing that goes right takes the message away", planes.status.isHidden(), planes.status.text())

    shot(panel.form, "workplan-offsets.png")
    panel.reject()
    settle(20)
    check(
        "Cancel puts it all back",
        top4.Workplane == wcs4
        and front4.Workplane.Label == "Indexed Front"
        and not doc.getObjectsByLabel("Indexed X+45°")
        and doc.getObject(selplane_name) is None
        and doc.getObject(faceplane_name) is None
        and doc.getObject(centred_name) is None
        and back_plane.Fixture == "G56"
        and front_plane.Fixture == "G55"
        and model.wcs_of(job4) == wcs4,
    )

    frames = []

    def frame_of(shape, placement):
        frames.append(FreeCAD.Placement(placement))
        return original(shape, placement)

    model.moved = frame_of
    FreeCADGui.runCommand("CAM_SimulatorGL")
    settle(20)
    jobs = mw.findChild(QtGui.QComboBox, "comboJobs")
    jobs.setCurrentIndex(jobs.findText("Indexed"))
    settle(10)
    listed = mw.findChild(QtGui.QListWidget, "listOperations")
    for i in range(listed.count()):
        item = listed.item(i)
        item.setCheckState(QtCore.Qt.Checked if item.text() == "Side Pocket" else QtCore.Qt.Unchecked)
    settle(5)
    mw.findChild(QtGui.QToolButton, "toolButtonPlay").click()
    for _ in range(20):
        settle(4)
    model.moved = original
    turned = wcs4.Placement.multiply(FreeCAD.Placement(FreeCAD.Vector(), FreeCAD.Rotation(FreeCAD.Vector(1, 0, 0), 90)))
    check(
        "the simulator cuts the front pocket with the front turned up",
        bool(frames) and frames[0].isSame(turned.inverse(), 1e-6),
        str(frames[:1]),
    )
    shot(mw, "simulator-indexed.png")
    FreeCADGui.Control.closeDialog()
    settle(10)

    # the stock: Center buttons on the Stock target center it on the model; a WCS on its face
    from common import make_job

    sj, sm = make_job(doc, part, "Stock Job")
    stock = sj.Stock
    for name, value in (("ExtXneg", 2), ("ExtXpos", 6), ("ExtYneg", 1), ("ExtYpos", 3), ("ExtZneg", 0), ("ExtZpos", 4)):
        setattr(stock, name, value)
    doc.recompute()
    model_at = FreeCAD.Placement(sm.Placement)
    FreeCADGui.Selection.clearSelection()
    FreeCADGui.ActiveDocument.setEdit(sj)
    settle(30)
    panel = sj.ViewObject.Proxy.taskPanel
    form = panel.form
    for tabs in form.findChildren(QtGui.QTabWidget) + ([form] if isinstance(form, QtGui.QTabWidget) else []):
        for i in range(tabs.count()):
            if tabs.widget(i).objectName() == "tabSetup":
                tabs.setCurrentIndex(i)
    settle(10)
    vanilla = (form.centerInStock.text(), form.centerInStockXY.text())
    check("on the Model target the Center buttons are FreeCAD's own", vanilla == ("Center XYZ in Stock", "Center XY in Stock"), str(vanilla))
    form.pickTargetStock.click()
    settle(10)
    check(
        "on the Stock target they center the stock on the model, with nothing selected",
        form.centerInStock.text() == "Center Stock XYZ on Model"
        and form.centerInStockXY.text() == "Center Stock XY on Model"
        and form.centerInStock.isEnabled()
        and form.centerInStockXY.isEnabled(),
        "%s / %s" % (form.centerInStock.text(), form.centerInStockXY.text()),
    )
    FreeCADGui.Selection.addSelection(doc.Name, stock.Name, model_face(stock, stock.Shape.BoundBox.ZMax))
    settle(5)
    check("and with the stock selected", form.centerInStock.isEnabled() and form.centerInStockXY.isEnabled())
    shot(form.modelAlignGroup, "center-stock.png")
    FreeCADGui.Selection.clearSelection()
    form.centerInStockXY.click()
    settle(10)
    middle = sm.Shape.BoundBox.Center
    c = stock.Shape.BoundBox.Center
    shown = [form.findChild(QtGui.QWidget, "stockExt%s" % n).property("rawValue") for n in ("Xneg", "Xpos", "Yneg", "Ypos")]
    check(
        "Center Stock XY on Model centers it in X and Y, the model stays, the editor shows the even extents",
        abs(c.x - middle.x) < 1e-6
        and abs(c.y - middle.y) < 1e-6
        and sm.Placement.isSame(model_at, 1e-9)
        and all(abs(a - b) < 1e-9 for a, b in zip(shown, (4, 4, 2, 2))),
        "%s %s" % (c, shown),
    )
    form.centerInStock.click()
    settle(10)
    c = stock.Shape.BoundBox.Center
    check("Center Stock XYZ on Model centers it in Z too", (c - middle).Length < 1e-6 and sm.Placement.isSame(model_at, 1e-9), str(c))
    top = stock.Shape.BoundBox.ZMax
    FreeCADGui.Selection.addSelection(doc.Name, stock.Name, model_face(stock, top))
    row = panel._camWcsRow
    row.create.click()
    settle(20)
    on_stock = model.wcs_of(sj)
    check(
        "New from Selection takes a face of the stock: the WCS on it, attached to it",
        on_stock is not None
        and on_stock.AttachmentSupport[0][0] == stock
        and abs(on_stock.Placement.Base.z - top) < 1e-6
        and row.status.isHidden(),
        row.status.text(),
    )
    form.pickTargetModel.click()
    settle(10)
    check(
        "back on the Model target, FreeCAD's own buttons again",
        (form.centerInStock.text(), form.centerInStockXY.text()) == vanilla,
    )
    panel.accept()
    settle(20)
    extents = [getattr(stock, n).Value for n in ("ExtXneg", "ExtXpos", "ExtYneg", "ExtYpos", "ExtZneg", "ExtZpos")]
    check(
        "OK keeps the centered stock and its WCS; the model never moved",
        all(abs(a - b) < 1e-9 for a, b in zip(extents, (4, 4, 2, 2, 2, 2)))
        and model.wcs_of(sj) == on_stock
        and sm.Placement.isSame(model_at, 1e-9),
        str(extents),
    )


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
