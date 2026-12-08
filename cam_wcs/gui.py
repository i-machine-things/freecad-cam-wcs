# SPDX-License-Identifier: LGPL-2.1-or-later
"""CAM WCS in the GUI: the WCS button, the WCS row in the Job editor, and the CAM Simulator
cutting a Job with a WCS as it sits on the machine."""

import FreeCAD
import FreeCADGui

from . import ICON, hooks, model

COMMAND = "CamWcs_Set"
TITLE = "WCS"


def problem(label, text=""):
    """A panel's status line: what is wrong, and hidden while nothing is."""
    label.setText(text)
    label.setVisible(bool(text))


def describe(job):
    """One line on job's WCS, for the Report view after the WCS button."""
    import Path.Base.Util as PathUtil

    wcs = model.wcs_of(job)
    if wcs is None:
        return "%s has no WCS." % job.Label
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
                "Select a work plane of the job, or a planar face of its model or stock\n"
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
        self.panel = panel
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
            "A new work plane on the selected planar face of the model or stock, made the WCS.\n"
            "Also select a point for the origin (a vertex, or a hole or boss: its round edge or\n"
            "face) and an edge for the X direction, or a point alone for a WCS parallel to the\n"
            "document's XY there."
        )
        self.status = QtGui.QLabel()
        self.status.setWordWrap(True)
        self.status.setObjectName("camWcsStatus")
        grid.addWidget(QtGui.QLabel("WCS"), 0, 0)
        grid.addWidget(self.combo, 0, 1)
        grid.addWidget(self.create, 0, 2)
        grid.addWidget(self.status, 1, 0, 1, 3)
        grid.setColumnStretch(1, 1)
        layout.insertWidget(layout.indexOf(anchor), self.group)

        self.fill()
        problem(self.status)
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
            problem(self.status)
        except model.Refusal as e:
            problem(self.status, str(e))
            self.fill()
        self.refresh_workplan()

    def make(self):
        try:
            _, plane, _ = model.wcs_from_selection(
                self.job.Document, FreeCADGui.Selection.getSelectionEx(), job=self.job
            )
            self.job.Document.recompute()
        except model.Refusal as e:
            problem(self.status, str(e))
            return
        self.fill()
        problem(self.status)
        self.refresh_workplan()
        FreeCADGui.Selection.clearSelection()

    def refresh_workplan(self):
        planes = getattr(self.panel, "_camWcsPlanes", None)
        if planes is not None:
            planes.fill()
            planes.fill_column()


class WorkplanPlanes:
    """On the Job editor's Workplan tab: a Plane column, and rows that put the selected
    operations on a plane all at once, give a plane its work offset or make it the WCS, and
    make index planes turned about the WCS's X or Y for a 4th axis."""

    def __init__(self, panel):
        from PySide import QtGui

        self.panel = panel
        self.job = panel.obj
        self.tree = panel.form.operationsList
        self.column = self.tree.columnCount()
        self.tree.setColumnCount(self.column + 1)
        self.tree.headerItem().setText(self.column, "Plane")
        self.tree.header().moveSection(self.column, 2)  # shown next to the operation's name
        self.tree.setSelectionMode(QtGui.QAbstractItemView.ExtendedSelection)

        self.row = QtGui.QWidget()
        self.row.setObjectName("camWcsPlanes")
        grid = QtGui.QGridLayout(self.row)
        grid.setContentsMargins(0, 0, 0, 0)
        self.combo = QtGui.QComboBox()
        self.combo.setObjectName("camWcsPlaneFor")
        self.apply = QtGui.QPushButton("Set for Selected")
        self.apply.setObjectName("camWcsSetPlane")
        self.apply.setToolTip("Put the operations selected above on this plane.")
        self.offset = QtGui.QComboBox()
        self.offset.setObjectName("camWcsOffset")
        self.offset.setEditable(True)
        self.offset.addItems(model.FIXTURES[:16])
        self.make = QtGui.QPushButton("Make WCS")
        self.make.setObjectName("camWcsMakeWcs")
        self.make.setToolTip(
            "Make this plane the job's WCS: its home position (B0), on the job's work offset\n"
            "(G54). Index planes turn from it."
        )
        self.angle = QtGui.QDoubleSpinBox()
        self.angle.setObjectName("camWcsTurn")
        self.angle.setRange(-360.0, 360.0)
        self.angle.setDecimals(3)
        self.angle.setSuffix("°")
        self.angle.setValue(90.0)
        self.axis = QtGui.QComboBox()
        self.axis.setObjectName("camWcsTurnAxis")
        self.axis.addItem("about X (A)", "X")
        self.axis.addItem("about Y (B)", "Y")
        self.axis.setCurrentIndex(self.axis.findData(model.index_axis(self.job)))
        self.add = QtGui.QPushButton("Add Index Plane")
        self.add.setObjectName("camWcsAddPlane")
        self.fromSelection = QtGui.QPushButton("New from Selection")
        self.fromSelection.setObjectName("camWcsPlaneFromSelection")
        self.fromSelection.setToolTip(
            "A new work plane from the selection, not made the WCS, on the next work offset the\n"
            "job does not use. Select a planar face, plus a point for the origin (a vertex, a hole\n"
            "or boss: its round edge or face, or a work plane such as the WCS, picked in the tree)\n"
            "and an edge for the X direction; or a point alone, for a plane parallel to the WCS there.\n"
            "Like an index plane, it is attached to the WCS with the turn from it as its offset,\n"
            "tilt included, and named by that turn (Front, X+30°...)."
        )
        self.atWcs = QtGui.QCheckBox("Origin at the WCS origin")
        self.atWcs.setObjectName("camWcsPlaneAtWcs")
        self.atWcs.setToolTip(
            "Put the new plane's origin on the WCS's origin (on a rotary's axis, with the WCS\n"
            "centred there) instead of at the selected face's centre: the plane Add Index Plane\n"
            "makes for that turn. A selected point (a vertex, hole, boss or work plane) still sets\n"
            "the origin."
        )
        self.status = QtGui.QLabel()
        self.status.setObjectName("camWcsPlaneStatus")
        self.status.setWordWrap(True)
        problem(self.status)
        grid.addWidget(QtGui.QLabel("Plane"), 0, 0)
        grid.addWidget(self.combo, 0, 1, 1, 2)
        grid.addWidget(self.apply, 0, 3)
        grid.addWidget(QtGui.QLabel("Work offset"), 1, 0)
        grid.addWidget(self.offset, 1, 1, 1, 2)
        grid.addWidget(self.make, 1, 3)
        grid.addWidget(QtGui.QLabel("Index plane"), 2, 0)
        grid.addWidget(self.angle, 2, 1)
        grid.addWidget(self.axis, 2, 2)
        grid.addWidget(self.add, 2, 3)
        grid.addWidget(self.atWcs, 3, 0, 1, 3)
        grid.addWidget(self.fromSelection, 3, 3)
        grid.addWidget(self.status, 4, 0, 1, 4)
        grid.setColumnStretch(1, 1)
        panel.form.tabWorkplan.layout().addWidget(self.row)

        self.fill()
        self.fill_column()
        self.show_offset()
        self.explain()
        tabs = getattr(panel.form, "currentChanged", None)
        if tabs is not None:
            tabs.connect(self.explain)  # the machine may have changed on the Output tab
        self.apply.clicked.connect(self.set_selected)
        self.add.clicked.connect(self.add_index_plane)
        self.fromSelection.clicked.connect(self.add_from_selection)
        self.combo.currentIndexChanged.connect(self.show_offset)
        self.offset.textActivated.connect(self.offset_picked)
        self.make.clicked.connect(self.make_wcs)
        self.tree.itemSelectionChanged.connect(self.follow_selection)
        self.tree.currentItemChanged.connect(self.follow_selection)
        panel._camWcsPlanes = self

    TIPS = {
        "offsets": (
            "The plane's work offset. With no rotation strategy declared in the machine\n"
            "definition, it holds the rotary's position as well as the face's zero, both set at\n"
            "the machine with that face indexed up: every index is one line, G0 G55 B0. The WCS\n"
            "is the home position (B0), on the job's work offset (G54); every other plane needs\n"
            "one of its own.",
            "A plane turned this far about the WCS's X (an A axis) or Y (a B axis), with the WCS\n"
            "origin and a work offset of its own, the next the job does not use. Move its origin\n"
            "to that face's zero. At the machine, index until the face is up and set its zero and\n"
            "the rotary's position in that work offset.",
        ),
        "programmed": (
            "The plane's work offset, set on the machine with the rotary at 0 (B0): the program\n"
            "positions the rotary, and the control moves the zero about its center of rotation\n"
            "(DWO). A turned plane without one of its own is cut from the WCS's zero. The WCS is\n"
            "on the job's work offset (G54).",
            "A plane turned this far about the WCS's X (an A axis) or Y (a B axis), with the WCS\n"
            "origin and a work offset of its own, the next the job does not use. Move its origin\n"
            "to where that work offset is set on the machine, with the rotary at 0 (B0).",
        ),
    }

    def explain(self, *_):
        """The setup the tooltips describe follows the machine's rotation strategy: with none
        declared, each work offset holds its face's rotary position and zero; with one, every
        work offset is set with the rotary at 0."""
        offset, add = self.TIPS[model.job_index_mode(self.job)]
        self.offset.setToolTip(offset)
        self.add.setToolTip(add)

    def plane(self):
        name = self.combo.currentData()
        return self.job.Document.getObject(name) if name else None

    def follow_selection(self, *_):
        """The plane of the operation picked in the list goes in the Plane box, with its work
        offset, for Set for Selected, Work offset and Make WCS to start from."""
        import Path.Base.Util as PathUtil

        item = self.tree.currentItem()
        if item is None or not item.isSelected():
            selected = self.tree.selectedItems()
            item = selected[-1] if selected else None
        op = item.data(self.panel.DataObject, 0) if item is not None else None
        if op is None:
            return
        plane = PathUtil.workplaneObjectForOp(op)
        # an operation on no plane shows none, and no work offset: an edit cannot reach the
        # plane shown before
        index = self.combo.findData(plane.Name) if plane is not None else -1
        if index != self.combo.currentIndex():
            self.combo.setCurrentIndex(index)  # its work offset follows (show_offset)

    def show_offset(self, *_):
        """The work offset of the plane picked above: the WCS's is the job's unless it names one."""
        plane = self.plane()
        word = ""
        if plane is not None:
            word = model.wcs_offset(self.job) if plane == model.wcs_of(self.job) else model.normal_word(getattr(plane, "Fixture", ""))
        self.offset.blockSignals(True)
        self.offset.setEditText(word)
        self.offset.blockSignals(False)

    def offset_picked(self, text):
        plane = self.plane()
        if plane is None:
            return
        try:
            model.set_offset(self.job, plane, text)
        except model.Refusal as e:
            problem(self.status, str(e))
            self.show_offset()
            return
        self.fill_column()
        self.show_offset()
        problem(self.status)

    def make_wcs(self):
        plane = self.plane()
        if plane is None:
            return
        if plane == model.wcs_of(self.job):
            problem(self.status)
            return
        try:
            model.make_wcs(self.job, plane)
        except model.Refusal as e:
            problem(self.status, str(e))
            return
        self.job.Document.recompute()
        self.fill(select=plane)
        self.fill_column()
        self.show_offset()
        row = getattr(self.panel, "_camWcsRow", None)
        if row is not None:
            row.fill()
            problem(row.status)
        problem(self.status)

    def fill(self, select=None):
        wcs = model.wcs_of(self.job)
        current = select.Name if select is not None else self.combo.currentData()
        self.combo.clear()
        for plane in model.workplanes_of(self.job):
            label = "%s (WCS)" % plane.Label if plane == wcs else plane.Label
            self.combo.addItem(label, plane.Name)
        index = self.combo.findData(current) if current else -1
        if index < 0 and wcs is not None:
            index = self.combo.findData(wcs.Name)
        self.combo.setCurrentIndex(max(index, 0))

    def fill_column(self):
        self.tree.blockSignals(True)
        for i in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(i)
            op = item.data(self.panel.DataObject, 0)
            if op is not None:
                item.setText(self.column, model.plane_summary(self.job, op))
        self.tree.resizeColumnToContents(self.column)
        self.tree.blockSignals(False)

    def set_selected(self):
        ops = [item.data(self.panel.DataObject, 0) for item in self.tree.selectedItems()]
        name = self.combo.currentData()
        plane = self.job.Document.getObject(name) if name else None
        if not ops or plane is None:
            problem(self.status, "Select operations in the list, and a plane.")
            return
        model.set_plane(ops, plane)
        self.job.Document.recompute()
        self.fill_column()
        problem(self.status)

    def add_index_plane(self):
        try:
            plane = model.index_plane(self.job, self.angle.value(), self.axis.currentData())
        except model.Refusal as e:
            problem(self.status, str(e))
            return
        self.fill(select=plane)
        self.show_offset()
        self.fill_column()  # a reused plane may have just been given a work offset
        row = getattr(self.panel, "_camWcsRow", None)
        if row is not None:
            row.fill()
        problem(self.status)

    def add_from_selection(self):
        try:
            _, plane = model.plane_from_selection(
                self.job.Document, FreeCADGui.Selection.getSelectionEx(), job=self.job, at_wcs=self.atWcs.isChecked()
            )
            self.job.Document.recompute()
        except model.Refusal as e:
            problem(self.status, str(e))
            return
        self.fill(select=plane)
        self.show_offset()
        self.fill_column()
        row = getattr(self.panel, "_camWcsRow", None)
        if row is not None:
            row.fill()  # the WCS box on the Setup tab lists the new plane too
        problem(self.status)
        FreeCADGui.Selection.clearSelection()


CENTER_BUTTONS = (("centerInStock", False), ("centerInStockXY", True))


def _stock_target(panel):
    """Whether the Job editor's Selection Target is the stock."""
    button = getattr(panel.form, "pickTargetStock", None)
    return button is not None and button.isChecked()


def center_buttons(panel):
    """With the Selection Target on Stock, the Center buttons center the stock on the model,
    which stays where it is. On Model they are FreeCAD's own: they move the selected model."""
    on_stock = _stock_target(panel)
    job = panel.obj
    for name, xy in CENTER_BUTTONS:
        button = getattr(panel.form, name, None)
        if button is None:
            continue
        if button.property("camWcsText") is None:
            button.setProperty("camWcsText", button.text())
            button.setProperty("camWcsTip", button.toolTip())
        if on_stock:
            button.setText("Center Stock XY on Model" if xy else "Center Stock XYZ on Model")
            button.setToolTip(
                "Moves the stock so it is centered on the model in X and Y; Z is unchanged.\n"
                "The model does not move."
                if xy
                else "Moves the stock so it is centered on the model in X, Y and Z.\nThe model does not move."
            )
            button.setEnabled(job.Stock is not None and bool(job.Model.Group))
        else:
            button.setText(button.property("camWcsText"))
            button.setToolTip(button.property("camWcsTip"))


def center_stock(panel, xy):
    """The Center button with the Selection Target on Stock (center_buttons)."""
    import Path.Main.Stock as PathStock

    row = getattr(panel, "_camWcsRow", None)
    try:
        model.center_stock(panel.obj, xy)
    except model.Refusal as e:
        if row is not None:
            problem(row.status, str(e))
        return
    if row is not None:
        problem(row.status)
    edit = getattr(panel, "stockEdit", None)
    if edit is not None and PathStock.StockType.FromStock(panel.obj.Stock) == PathStock.StockType.FromBase:
        edit.setFields(panel.obj)  # its extents, so OK does not write the old ones back


@hooks.hook("Path.Main.Gui.Job")
def _job_editor(m):
    def setup(original):
        def setupUi(self, activate):
            original(self, activate)
            for add in (JobEditorRow, WorkplanPlanes):
                try:
                    add(self)
                except Exception as e:
                    FreeCAD.Console.PrintError("CAM WCS: no %s in the Job editor: %s\n" % (add.__name__, e))

        return setupUi

    def fields(original):
        def setFields(self):
            original(self)
            planes = getattr(self, "_camWcsPlanes", None)
            if planes is not None:
                planes.fill_column()  # the list was rebuilt

        return setFields

    def centering(xy):
        def make(original):
            def center(self, *args):
                if not _stock_target(self):
                    return original(self, *args)
                return center_stock(self, xy)

            return center

        return make

    def after(original):
        def run(self, *args):
            result = original(self, *args)
            center_buttons(self)
            return result

        return run

    def target(original):
        def togglePickTarget(self, modelTarget):
            original(self, modelTarget)
            self.updateSelection()  # FreeCAD's buttons for the new target, then the Center ones

        return togglePickTarget

    hooks.replaced(m.TaskPanel, "setupUi", setup)
    hooks.replaced(m.TaskPanel, "setFields", fields)
    hooks.replaced(m.TaskPanel, "alignCenterInStock", centering(False))
    hooks.replaced(m.TaskPanel, "alignCenterInStockXY", centering(True))
    hooks.replaced(m.TaskPanel, "updateSelection", after)
    hooks.replaced(m.TaskPanel, "togglePickTarget", target)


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
