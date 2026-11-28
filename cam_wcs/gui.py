# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAM WCS in the GUI: the WCS button, the WCS row in the Job editor, and the CAM Simulator
cutting a Job with a WCS as it sits on the machine."""

import FreeCAD
import FreeCADGui

from . import ICON, hooks, model

COMMAND = "CamWcs_Set"
TITLE = "WCS"


def describe(job):
    """One line on job's WCS, for the Job editor."""
    import Path.Base.Util as PathUtil

    wcs = model.wcs_of(job)
    if wcs is None:
        return "No WCS: the job is posted from the document's origin, as FreeCAD does."
    ops = [
        item
        for item in job.Operations.Group
        if getattr(PathUtil.baseOp(item), "Workplane", None) == wcs
    ]
    fixture = (getattr(wcs, "Fixture", "") or "").strip()
    offset = fixture if fixture else "%s (the job's)" % ", ".join(job.Fixtures)
    return "%s is the WCS: %d operation%s on it, work offset %s." % (
        wcs.Label,
        len(ops),
        "" if len(ops) == 1 else "s",
        offset,
    )


class SetWcs:
    def GetResources(self):
        return {
            "Pixmap": ICON,
            "MenuText": "WCS",
            "ToolTip": (
                "Set the job's WCS (work coordinate system) without moving the part.\n"
                "Select a work plane of the job, or a planar face of its model\n"
                "(plus a vertex for the origin and an edge for X), or a vertex alone."
            ),
        }

    def IsActive(self):
        doc = FreeCAD.ActiveDocument
        return doc is not None and FreeCADGui.Control.activeDialog() is False and bool(model.jobs_of(doc))

    def Activated(self):
        from PySide import QtGui

        doc = FreeCAD.ActiveDocument
        doc.openTransaction("Set WCS")
        try:
            job, plane, _ = model.wcs_from_selection(doc, FreeCADGui.Selection.getSelectionEx())
            doc.recompute()
        except model.Refusal as e:
            doc.abortTransaction()
            QtGui.QMessageBox.information(FreeCADGui.getMainWindow(), TITLE, str(e))
            return
        doc.commitTransaction()
        FreeCAD.Console.PrintMessage("CAM WCS: %s\n" % describe(job))
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(plane)


class _Manipulator:
    """The WCS button goes next to CAM's own Work Plane button (CAM_Sanity, which follows
    it, exists only in the CAM workbench, so other workbenches are untouched)."""

    def modifyToolBars(self):
        return [{"insert": COMMAND, "toolItem": "CAM_Sanity"}]

    def modifyMenuBar(self):
        return [{"insert": COMMAND, "menuItem": "CAM_Sanity"}]


def register():
    FreeCADGui.addCommand(COMMAND, SetWcs())
    if not getattr(FreeCADGui, "_CamWcsManipulator", None):
        FreeCADGui._CamWcsManipulator = _Manipulator()
        FreeCADGui.addWorkbenchManipulator(FreeCADGui._CamWcsManipulator)


# --- the Job editor ------------------------------------------------------------------------


class JobEditorRow:
    """The WCS group on the Job editor's Setup > Layout page, above Origin & Alignment."""

    def __init__(self, panel):
        from PySide import QtGui

        self.job = panel.obj
        form = panel.form
        anchor = form.modelAlignGroup
        layout = anchor.parentWidget().layout()

        self.group = QtGui.QGroupBox("Work Coordinate System (WCS)")
        self.group.setObjectName("camWcsGroup")
        grid = QtGui.QGridLayout(self.group)
        self.combo = QtGui.QComboBox()
        self.combo.setObjectName("camWcsPlane")
        self.combo.setToolTip(
            "The work plane the job is set up on: its origin is program zero and its +Z the "
            "machine's Z. The part does not move."
        )
        self.create = QtGui.QPushButton("New from Selection")
        self.create.setObjectName("camWcsCreate")
        self.create.setToolTip(
            "A new work plane on the selected planar face, made the WCS.\n"
            "Also select a vertex for the origin and an edge for the X direction,\n"
            "or a vertex alone for a WCS parallel to the document's XY there."
        )
        hint = QtGui.QLabel(
            "Program zero is the WCS origin and the machine's Z its +Z; the part stays where it "
            "is. Operations on the WCS, or on work planes parallel to it, post as 3-axis code."
        )
        hint.setWordWrap(True)
        hint.setObjectName("camWcsHint")
        self.status = QtGui.QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("camWcsStatus")
        grid.addWidget(QtGui.QLabel("WCS"), 0, 0)
        grid.addWidget(self.combo, 0, 1)
        grid.addWidget(self.create, 0, 2)
        grid.addWidget(hint, 1, 0, 1, 3)
        grid.addWidget(self.status, 2, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        layout.insertWidget(layout.indexOf(anchor), self.group)

        self.fill()
        self.status.setText(describe(self.job))
        self.combo.currentIndexChanged.connect(self.picked)
        self.create.clicked.connect(self.make)
        panel._camWcsRow = self  # keep the widgets' Python side alive with the panel

    def fill(self):
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("None (document origin)", "")
        for plane in model.workplanes_of(self.job):
            self.combo.addItem(plane.Label, plane.Name)
        wcs = model.wcs_of(self.job)
        index = self.combo.findData(wcs.Name if wcs is not None else "")
        self.combo.setCurrentIndex(max(index, 0))
        self.combo.blockSignals(False)

    def picked(self, index):
        name = self.combo.itemData(index)
        plane = self.job.Document.getObject(name) if name else None
        try:
            model.set_wcs(self.job, plane)
            self.job.Document.recompute()
            self.status.setText(describe(self.job))
        except model.Refusal as e:
            self.status.setText(str(e))
            self.fill()

    def make(self):
        try:
            _, plane, _ = model.wcs_from_selection(
                self.job.Document, FreeCADGui.Selection.getSelectionEx(), job=self.job
            )
            self.job.Document.recompute()
        except model.Refusal as e:
            self.status.setText(str(e))
            return
        self.fill()
        self.status.setText(describe(self.job))
        FreeCADGui.Selection.clearSelection()


@hooks.hook("Path.Main.Gui.Job")
def _job_editor(m):
    def setup(original):
        def setupUi(self, activate):
            original(self, activate)
            try:
                JobEditorRow(self)
            except Exception as e:
                FreeCAD.Console.PrintError("CAM WCS: no WCS row in the Job editor: %s\n" % e)

        return setupUi

    hooks.replaced(m.TaskPanel, "setupUi", setup)


# --- the CAM Simulator ---------------------------------------------------------------------


@hooks.hook("Path.Main.Gui.SimulatorGL")
def _simulator(m):
    def play(original):
        def SimPlay(self):
            wcs = model.wcs_of(getattr(self, "job", None))
            if wcs is None:
                return original(self)
            return _play_in_wcs(m, self, wcs)

        return SimPlay

    hooks.replaced(m.CAMSimulation, "SimPlay", play)


def poses(wcs, ops):
    """ops grouped by the way the machine holds the part for them, in order: [(turn, [op])].
    turn is the rotation of the first one's plane from the WCS: none for the WCS and planes
    parallel to it, an index position otherwise. Planes with one tool axis (+Z) share an
    index position whichever way their X points: the path of each is turned into the
    group's frame when it is played."""
    groups = []
    for op in ops:
        rel = model.relative(wcs, op.Placement)
        turn = FreeCAD.Rotation() if model.is_parallel(rel) else rel.Rotation
        axis = turn.multVec(model.Z)
        for rotation, members in groups:
            if rotation.multVec(model.Z).isEqual(axis, model.TILT_TOLERANCE):
                members.append(op)
                break
        else:
            groups.append((turn, [op]))
    return groups


def _play_in_wcs(m, sim, wcs):
    """FreeCAD's SimPlay with the stock, the model and every path expressed in the frame the
    machine holds the part in: the WCS, or for an indexed job the WCS turned to one index
    position. The simulator cuts along its own Z only, so it shows the part as it sits on the
    machine, one index position at a time; the document's model does not move."""
    sim.SetupSimulation()  # the operations checked in the panel: sim.activeOps
    groups = poses(wcs, sim.activeOps)
    turn, ops = groups[0] if groups else (FreeCAD.Rotation(), [])
    if len(groups) > 1:
        skipped = [op.Label for _, members in groups[1:] for op in members]
        FreeCAD.Console.PrintWarning(
            "CAM WCS: the simulator cuts straight down only, so it shows one index position at a "
            "time: %s. Uncheck operations to see another; not shown: %s.\n"
            % (", ".join(op.Label for op in ops), ", ".join(skipped))
        )
    to_frame = wcs.Placement.multiply(FreeCAD.Placement(FreeCAD.Vector(), turn)).inverse()
    sim.millSim.ResetSimulation(FreeCADGui.getDocument(sim.job.Document))
    for op in ops:
        controller = m.PathDressup.toolController(op)
        tool = controller.Tool
        profile = sim.GetToolProfile(tool, 0.5)
        sim.millSim.AddTool(profile, controller.ToolNumber, tool.Diameter, 1)
        rel = to_frame.multiply(op.Placement)
        path = op.Path if rel.isIdentity(1e-9) else m.PathUtil.applyPlacementToPath(rel, op.Path)
        for cmd in m.PostUtils.cannedCycleTerminator(path).Commands:
            sim.millSim.AddCommand(cmd)
    sim.millSim.BeginSimulation(model.moved(sim.stock, to_frame), sim.quality)
    if sim.baseShape is not None:
        sim.millSim.SetBaseShape(model.moved(sim.baseShape, to_frame), 1)
