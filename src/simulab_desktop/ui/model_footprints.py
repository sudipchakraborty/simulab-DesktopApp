"""@brief Follow a model selection, show its physical footprint, and save PCB defaults."""

from dataclasses import replace
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from PySide6.QtCore import QByteArray, QThreadPool, Qt, Signal, Slot
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from ..footprints import Footprint, save_footprint
from ..footprints.catalog import catalog_footprint_for
from ..footprints.files import FOOTPRINT_DRAFT_SUFFIX, load_footprint_draft, load_footprint_snapshot
from ..footprints.geometry import installed_kicad_toolchain, load_footprint_source, save_edited_footprint
from ..footprints.kicad_library import KiCadFootprintLibrary
from ..footprints.preview_style import FootprintPreviewColors, FootprintPreviewPreferences, colorize_kicad_preview
from ..pcb.project import FootprintBinding
from ..services.tasks import BackgroundTask
from .editor_icons import set_editor_icon
from .footprint_edit_dialogs import FootprintMappingDialog, KiCadPadEditor
from .footprint_editor import FootprintEditorPanel, add_footprint_recovery_action
from .footprint_style_dialog import FootprintColorsDialog
from .kicad_footprint_browser import KiCadFootprintBrowser


def _native_mapping(document):
    mapping = {}
    for pad in document.pads:
        if pad.pin_id and pad.number and pad.kind != "mounting_hole":
            mapping.setdefault(pad.pin_id, []).append(pad.number)
    return {pin: tuple(numbers) for pin, numbers in mapping.items()}


def _footprint_digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").digest()


def _resolve_kicad_reference(source, imported_library, toolchain_loader):
    if Path(source).is_absolute():
        return source
    library, separator, name = source.partition(":")
    if not separator or source.startswith("SimuLabCatalog:"):
        return source
    candidates = tuple(entry for entry in imported_library.entries() if (entry.library, entry.name) == (library, name))
    if not candidates:
        return source
    try:
        installed = toolchain_loader().footprint_path(source)
    except (OSError, RuntimeError, ValueError):
        if len(candidates) == 1:
            return str(candidates[0].path)
        raise ValueError(f"Multiple imported copies match {source}. Choose one from the KiCad Library.") from None
    try:
        expected = _footprint_digest(installed)
        if all(_footprint_digest(entry.path) == expected for entry in candidates):
            return source
    except OSError:
        pass
    raise ValueError(f"Installed and imported copies share the reference {source}. Choose a footprint from the KiCad Library.")


class ModelFootprintEditor(QWidget):
    """@brief Compose native footprint editing and actual KiCad previews for a selected model.
    @param components Shared component catalog with physical pins and optional footprintEligible flags.
    @param directory Default footprint folder and parent of immutable saved copies.
    @param recovery_directory Optional destination for drafts awaiting confirmation.
    @param assignments Injected store for PCB default bindings.
    @param source_loader Optional real footprint resolver for another toolchain or host.
    @param toolchain_loader Optional KiCad discovery function for browsing and importing.
    @param request_selection Optional callback that applies selections through the host's editor guards.
    @param parent Optional parent widget.
    """

    follow_requested = Signal()
    saving_changed = Signal(bool)

    def __init__(self, components, *, directory, assignments, recovery_directory=None, source_loader=load_footprint_source,
                 toolchain_loader=installed_kicad_toolchain, request_selection=None, parent=None):
        super().__init__(parent)
        self.directory = Path(directory)
        self._recovery_directory = Path(recovery_directory) if recovery_directory is not None else self.directory / "drafts"
        self.assignments = assignments
        self.source_loader = source_loader
        self.toolchain_loader = toolchain_loader
        self.imported_library = KiCadFootprintLibrary(self.directory / "kicad-libraries")
        self._components = components
        self._request_selection = request_selection
        self._kind = ""
        self._source = ""
        self._descriptor = None
        self._mapping = {}
        self._request = 0
        self._busy = False
        self._saving = False
        self._tasks = set()
        self._pad_draft = None
        self._pad_recovery_task = None
        self._pad_checkpoint = None
        self.preview_preferences = FootprintPreviewPreferences(self.directory / "preview-colors")
        self._colors = FootprintPreviewColors()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.native = FootprintEditorPanel(components, directory=directory, recovery_directory=self._recovery_directory,
                                          compact=True, managed=True,
                                          component_requested=self._choose_component,
                                          appearance_requested=self._edit_preview_colors,
                                          edit_in_kicad_requested=self._edit_in_kicad)
        chooser = QHBoxLayout()
        chooser.setContentsMargins(14, 12, 14, 0)
        label = QLabel("Part")
        label.setBuddy(self.native.component)
        self.native.component.setAccessibleName("Footprint component")
        self.native.component.setToolTip("Choose a component from the shared schematic and PCB catalog.")
        chooser.addWidget(label)
        chooser.addWidget(self.native.component, 1)
        layout.addLayout(chooser)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.native)
        self.kicad_page = QWidget()
        preview_layout = QVBoxLayout(self.kicad_page)
        preview_layout.setContentsMargins(14, 12, 14, 12)
        self.source_label = QLabel()
        self.source_label.setObjectName("modelFootprintSource")
        self.source_label.setTextFormat(Qt.TextFormat.PlainText)
        self.source_label.setWordWrap(True)
        self.source_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        header = QHBoxLayout()
        header.addWidget(self.source_label, 1)
        self.edit_button = self._button(header, "Edit Pads…", "editKiCadFootprint", self._edit_geometry, icon="edit")
        self.edit_button.setToolTip("Add, move, reshape, or remove standard pads. Save the changes as a local copy.")
        self.external_edit_button = self._button(header, "KiCad Edit…", "editFootprintInKiCad", self._edit_in_kicad,
                                                 icon="external-edit")
        self.external_edit_button.setToolTip("Open any KiCad footprint in a separate project and import the saved result.")
        self.colors_button = self._button(header, "Preview Colors…", "footprintPreviewColors", self._edit_preview_colors,
                                          icon="appearance")
        preview_layout.addLayout(header)
        self.svg = QSvgWidget()
        self.svg.setObjectName("modelKiCadFootprintPreview")
        self.svg.setAccessibleName("KiCad footprint top view")
        self.svg.setMinimumSize(200, 140)
        preview_layout.addWidget(self.svg, 1)
        self.status = QLabel()
        self.status.setObjectName("modelFootprintStatus")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        preview_layout.addWidget(self.status)
        self.pages.addWidget(self.kicad_page)
        layout.addWidget(self.pages, 1)

        footer = QHBoxLayout()
        footer.setContentsMargins(14, 0, 14, 2)
        self.new_button = self._button(footer, "New", "newFootprint", self.new_design, icon="new")
        self.open_button = self._button(footer, "Open…", "openFootprint", self._choose_file, icon="open")
        add_footprint_recovery_action(self.open_button, lambda: self._choose_file(recovery=True))
        self.library_button = self._button(footer, "KiCad Library…", "browseKiCadFootprints", self._choose_library,
                                           icon="library")
        self.library_button.setToolTip("Browse installed KiCad libraries and import .pretty or .kicad_mod files.")
        self.assigned_button = self._button(footer, "Load Assigned", "loadAssignedFootprint", self.follow_requested.emit,
                                            icon="link")
        footer.addStretch(1)
        self.map_button = self._button(footer, "Update Mapping…", "updateFootprintMapping", self._update_mapping,
                                       icon="save")
        self.map_button.setToolTip("Save this footprint and pin-to-pad mapping as the component's default for PCB Design.")
        layout.addLayout(footer)
        self.native.draft_changed.connect(self._controls)
        self.select_kind("")

    @staticmethod
    def _button(layout, text, name, callback, *, icon):
        button = QPushButton(text)
        button.setObjectName(name)
        button.setAutoDefault(False)
        set_editor_icon(button, icon)
        button.clicked.connect(callback)
        layout.addWidget(button)
        return button

    def set_components(self, components) -> None:
        """@brief Refresh the catalog while retaining drafts for their current component.
        @param components Updated shared component catalog and physical footprint capabilities.
        """
        was_eligible = self.native.is_footprint_eligible(self._kind)
        self._components = components
        self.native.set_components(components)
        if was_eligible != self.native.is_footprint_eligible(self._kind):
            self.select_kind(self._kind)
        else:
            self._controls()

    def _choose_component(self, kind):
        if self._saving or kind not in self._components:
            return
        if self._request_selection is not None:
            self._request_selection(kind)
        elif self.confirm_leave():
            self.select_kind(kind)

    @property
    def component_kind(self) -> str:
        """@brief Return the component targeted by the current footprint."""
        return self._kind

    def _pins(self) -> dict[str, str]:
        return {pin["id"]: pin.get("displayLabel") or pin.get("label") or pin["id"]
                for pin in self.native.physical_pins(self._kind)}

    def _suggested_mapping(self):
        mapping = {}
        for pin in self.native.physical_pins(self._kind):
            numbers = pin.get("padNumbers") or (pin.get("padNumber"),)
            if isinstance(numbers, (tuple, list)) and all(isinstance(number, str) and number for number in numbers):
                mapping[pin["id"]] = tuple(dict.fromkeys(numbers))
        return mapping

    def has_unsaved_changes(self) -> bool:
        """@brief Check for edits to the native footprint currently displayed."""
        return self.pages.currentWidget() is self.native and self.native.has_unsaved_changes()

    def autosave(self) -> str | None:
        """@brief Checkpoint the visible editor without changing the component's PCB assignment.
        @return An error from a synchronous save, or None. KiCad copy errors appear in the status line.
        """
        if self._pad_draft is not None:
            self._autosave_kicad_pads()
        elif not self._saving and not self._busy and self.pages.currentWidget() is self.native:
            return self.native.autosave()
        return None

    def _autosave_kicad_pads(self):
        if self._pad_recovery_task is not None:
            return
        dialog, source, destination = self._pad_draft
        changes = (tuple(dialog.edits.values()), dialog.added_pads, dialog.removed_pads)
        if not any(changes) or changes == self._pad_checkpoint:
            return

        def checkpoint(_progress):
            destination.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=destination.parent) as temporary:
                stage = Path(temporary) / destination.name
                edits, additions, removals = changes
                save_edited_footprint(source.path, stage, edits, added_pads=additions, removed_pads=removals,
                                      expected_digest=source.source_digest)
                stage.replace(destination)
            return destination, changes

        task = BackgroundTask(checkpoint)
        self._pad_recovery_task = task
        task.signals.result.connect(self._pad_recovery_saved, Qt.ConnectionType.QueuedConnection)
        task.signals.error.connect(self._pad_recovery_failed, Qt.ConnectionType.QueuedConnection)
        task.signals.finished.connect(self._pad_recovery_finished, Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _pad_recovery_saved(self, result):
        destination, changes = result
        if self._pad_draft is not None and self._pad_draft[2] == destination:
            self._pad_checkpoint = changes
        self.status.setText(f"Footprint recovery saved to {destination}.")

    @Slot(str)
    def _pad_recovery_failed(self, message):
        self.status.setText(f"Footprint autosave: {message}")

    @Slot()
    def _pad_recovery_finished(self):
        self._pad_recovery_task = None

    def confirm_leave(self) -> bool:
        """@brief Confirm replacement or closing of the visible footprint draft."""
        return not self._saving and (not self.has_unsaved_changes() or self.native.confirm_leave())

    def select_kind(self, kind: str) -> None:
        """@brief Show a saved assignment or the matching catalog footprint for the selected model.
        @param kind Registered component kind accepted by the host's selector.
        """
        if self._saving:
            return
        self._kind = kind
        self._request += 1
        self._busy = False
        self._source, self._descriptor, self._mapping = "", None, {}
        self.native.show_document(Footprint("", kind))
        component = self._components.get(kind)
        eligible = self.native.is_footprint_eligible(kind)
        try:
            self._colors = self.preview_preferences.get(kind) if eligible else FootprintPreviewColors()
        except (OSError, ValueError):
            self._colors = FootprintPreviewColors()
        self.native.preview.set_colors(self._colors)
        if component is None:
            if not kind:
                self._show_message("Footprint", "Save the symbol to preview and assign its footprint.")
            else:
                self._show_message("No physical footprint", "This component has no PCB footprint.")
            return
        if not eligible:
            self._show_message(component["name"], "This component has no physical PCB footprint.")
            return
        try:
            saved = self.assignments.get(kind)
            declared = component.get("kicadFootprint")
            if saved:
                binding = saved
            elif isinstance(declared, str) and declared:
                binding = FootprintBinding(declared, self._suggested_mapping())
            else:
                profile = catalog_footprint_for(kind, component.get("model", kind), component.get("properties", {}),
                                                self._pins(), template_kind=component.get("footprintCatalogKind"))
                binding = FootprintBinding(profile.board_source, dict(profile.pins)) if profile else None
        except (OSError, ValueError) as error:
            self._show_message(component["name"], str(error))
            return
        if binding is None:
            self.pages.setCurrentWidget(self.native)
            self._controls()
            return
        self._show_message(component["name"], "Loading the assigned footprint…")
        suggested = not saved and isinstance(declared, str) and bool(declared)
        self._queue(binding.source, binding.pins, resolve_reference=suggested, validate_suggestion=suggested)

    def open_kicad_source(self, source: str | Path, mapping=None) -> bool:
        """@brief Preview a local footprint or library reference for the current component.
        @param source Absolute .kicad_mod file or a KiCad Library:Footprint reference.
        @param mapping Optional pin-to-pad proposal checked against verified footprint pads.
        @return True when the asynchronous preview was requested.
        """
        if not self.native.is_footprint_eligible(self._kind) or not self.confirm_leave():
            return False
        source = str(source)
        if mapping is None and source == self._source:
            self._queue(source, self._mapping, manual=True, resolve_reference=True)
        else:
            proposal = self._suggested_mapping() if mapping is None else mapping
            self._queue(source, proposal, manual=True, resolve_reference=True, validate_suggestion=True)
        return True

    def _show_message(self, title, message):
        self.source_label.setText(title)
        self.source_label.setToolTip("")
        self.status.setText(message)
        self.svg.hide()
        self.pages.setCurrentWidget(self.kicad_page)
        self._controls()

    def _controls(self):
        physical = self.native.is_footprint_eligible(self._kind)
        self.native.component.setEnabled(not self._saving)
        self.new_button.setEnabled(physical and not self._busy)
        self.open_button.setEnabled(physical and not self._busy)
        self.library_button.setEnabled(physical and not self._busy)
        self.colors_button.setEnabled(physical)
        self.assigned_button.setEnabled(physical and not self._busy)
        raw = self.pages.currentWidget() is self.kicad_page
        map_ready = self._descriptor is not None if raw else bool(self.native.footprint().pads)
        self.edit_button.setVisible(raw and bool(self._descriptor and
                                                 (self._descriptor.editable_pads or not self._descriptor.note)))
        self.edit_button.setEnabled(not self._busy)
        self.external_edit_button.setVisible(raw and self._descriptor is not None)
        self.external_edit_button.setEnabled(not self._busy)
        self.native.kicad_edit_button.setEnabled(physical and not self._busy and not raw and map_ready)
        self.map_button.setEnabled(physical and not self._busy and map_ready)

    def _queue(self, source, mapping, *, manual=False, operation=None, resolve_reference=False,
               validate_suggestion=False, activity="Saving edited pads…"):
        self._request += 1
        request, kind = self._request, self._kind
        loader = self.source_loader
        imported_library, toolchain_loader = self.imported_library, self.toolchain_loader
        self._busy = True
        if operation is not None:
            self._saving = True
            self.status.setText(activity)
            self.saving_changed.emit(True)
        self._controls()

        def run(_progress):
            try:
                resolved = _resolve_kicad_reference(source, imported_library, toolchain_loader) if resolve_reference else source
                descriptor, current_mapping = operation() if operation else (loader(resolved, kind, mapping), mapping)
                if validate_suggestion:
                    available = set(descriptor.pad_numbers)
                    current_mapping = {pin: numbers for pin, numbers in (current_mapping or {}).items()
                                       if numbers and available.issuperset(numbers)}
                return request, resolved, current_mapping, manual, descriptor, ""
            except Exception as error:
                detail = str(error) or type(error).__name__
                if resolve_reference and detail.startswith(("KiCad footprint not found:", "The installed KiCad footprint library")):
                    detail += " Import a custom .pretty folder from KiCad Library."
                return request, source, mapping, manual, None, detail

        task = BackgroundTask(run)
        self._tasks.add(task)
        task.signals.result.connect(self._loaded, Qt.ConnectionType.QueuedConnection)
        task.signals.finished.connect(lambda: self._tasks.discard(task), Qt.ConnectionType.QueuedConnection)
        QThreadPool.globalInstance().start(task)

    @Slot(object)
    def _loaded(self, result):
        request, source, mapping, manual, descriptor, error = result
        if request != self._request:
            return
        self._busy = False
        if self._saving:
            self._saving = False
            self.saving_changed.emit(False)
            if error:
                self._show_mapping_status()
        if error:
            if manual:
                QMessageBox.warning(self, "Footprint could not be loaded", error)
                self._controls()
            else:
                self._show_message(source, error)
            return
        self._show_descriptor(source, mapping, descriptor)

    def _show_descriptor(self, source, mapping, descriptor):
        self._source, self._descriptor = source, descriptor
        if descriptor.footprint is not None:
            self._mapping = _native_mapping(descriptor.footprint)
            # The displayed geometry may be a bundled or immutable managed file.
            # Regular Save chooses an editable destination, and Update Mapping saves a new snapshot.
            self.native.show_document(descriptor.footprint)
            self.pages.setCurrentWidget(self.native)
        else:
            self._mapping = dict(mapping or {})
            name = self._components[self._kind]["name"]
            display_source = descriptor.path.stem if Path(source).is_absolute() else source
            self.source_label.setText(f"{name} · {display_source}")
            self.source_label.setToolTip(display_source)
            self._render_kicad_preview()
            self.pages.setCurrentWidget(self.kicad_page)
            self._show_mapping_status()
        self._controls()

    def _render_kicad_preview(self):
        self.svg.load(QByteArray(colorize_kicad_preview(self._descriptor.svg, self._colors)))
        self.svg.renderer().setAspectRatioMode(Qt.AspectRatioMode.KeepAspectRatio)
        self.svg.setVisible(self.svg.renderer().isValid())

    def _edit_preview_colors(self):
        if not self.native.is_footprint_eligible(self._kind):
            return
        dialog = FootprintColorsDialog(self._colors, self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            self.preview_preferences.save(self._kind, dialog.colors)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Preview colors could not be saved", str(error))
            return
        self._colors = dialog.colors
        self.native.preview.set_colors(self._colors)
        if self._descriptor and self._descriptor.svg:
            self._render_kicad_preview()

    def _show_mapping_status(self):
        total = len(self._pins())
        rendered = self.svg.renderer().isValid()
        matched = len(set(self._mapping) & self._pins().keys())
        summary = f"{matched} of {total} symbol pins mapped"
        if self._components.get(self._kind, {}).get("kicadFootprint"):
            try:
                saved = self.assignments.get(self._kind)
            except (OSError, ValueError):
                saved = None
            if saved is None or saved.source != self._source:
                summary = f"{matched} of {total} pins suggested · Use Update Mapping to assign."
        if not rendered:
            summary += " · KiCad plot could not be displayed."
        if self._descriptor.note and not self._descriptor.editable_pads:
            summary += " · " + self._descriptor.note
        self.status.setText(summary)

    def new_design(self) -> None:
        """@brief Start an editable footprint for the current component."""
        if not self.native.is_footprint_eligible(self._kind) or not self.confirm_leave():
            return
        self._source, self._descriptor, self._mapping = "", None, {}
        self.native.show_document(Footprint("", self._kind))
        self.pages.setCurrentWidget(self.native)
        self._controls()

    def _choose_library(self):
        if not self.native.is_footprint_eligible(self._kind):
            return
        dialog = KiCadFootprintBrowser(self.imported_library, self.toolchain_loader,
                                       current_source=self._source, parent=self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.open_kicad_source(dialog.selected_path)
        dialog.deleteLater()

    def _choose_file(self, *, recovery=False):
        if not self.native.is_footprint_eligible(self._kind):
            return
        directory = self._recovery_directory if recovery else self.directory
        path, _ = QFileDialog.getOpenFileName(self, "Open Footprint", str(directory),
                                            "PCB footprints (*.simulab-footprint.json *.simulab-footprint-draft.json *.kicad_mod);;All files (*)")
        if not path:
            return
        source = str(Path(path).resolve())
        if source.casefold().endswith(".json"):
            if not self.confirm_leave():
                return
            try:
                recovered = source.casefold().endswith(FOOTPRINT_DRAFT_SUFFIX)
                document, revision = (load_footprint_draft(source), None) if recovered else load_footprint_snapshot(source)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "Footprint could not be opened", str(error))
                return
            if document.component_kind != self._kind:
                choice = QMessageBox.question(self, "Use Footprint Geometry",
                                             "Use this geometry for the selected component and clear the previous pin mapping?",
                                             QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                             QMessageBox.StandardButton.Cancel)
                if choice != QMessageBox.StandardButton.Yes:
                    return
                document = replace(document, component_kind=self._kind,
                                   pads=tuple(replace(pad, pin_id="") for pad in document.pads))
                source = ""
            if recovered:
                source = ""
            self._source, self._descriptor, self._mapping = source, None, _native_mapping(document)
            self.native.show_document(document, Path(source) if source else None, revision=revision if source else None,
                                      recovered=recovered, notice="Recovered footprint draft." if recovered else "")
            self.pages.setCurrentWidget(self.native)
            self._controls()
        else:
            self.open_kicad_source(source)

    def _copy_destination(self, filename):
        return self.directory / "model-footprints" / self._kind / uuid4().hex / filename

    def _update_mapping(self):
        if not self.native.is_footprint_eligible(self._kind):
            return
        pins = self._pins()
        native = self.pages.currentWidget() is self.native
        document = self.native.footprint() if native else None
        pads = tuple(dict.fromkeys(pad.number for pad in document.pads if pad.number and pad.kind != "mounting_hole")) if native else self._descriptor.pad_numbers
        mapping = _native_mapping(document) if native else self._mapping
        dialog = FootprintMappingDialog(pins, pads, mapping, unique_pads=native, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        target = None
        try:
            if native:
                owners = {number: pin for pin, numbers in dialog.mapping.items() for number in numbers}
                document = replace(document, pads=tuple(replace(pad, pin_id=owners.get(pad.number, "")) for pad in document.pads))
                target = self._copy_destination("footprint.simulab-footprint.json")
                save_footprint(target, document, pins)
            else:
                with self._descriptor.path.open("rb") as stream:
                    raw = stream.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ValueError("This KiCad footprint exceeds the local assignment size limit.")
                if sha256(raw).hexdigest() != self._descriptor.source_digest:
                    raise ValueError("The KiCad footprint changed. Reload it before assigning its pads.")
                managed = ((self.directory / "model-footprints").resolve(), self.imported_library.directory.resolve())
                if Path(self._source).is_absolute() and not any(self._descriptor.path.is_relative_to(root) for root in managed):
                    target = self._copy_destination(self._descriptor.path.name)
                    target.parent.mkdir(parents=True)
                    with target.open("xb") as stream:
                        stream.write(raw)
            source = str(target) if target else self._source
            self.assignments.save(self._kind, FootprintBinding(source, dialog.mapping), pin_ids=pins, pad_numbers=pads)
        except (OSError, ValueError) as error:
            if target is not None:
                target.unlink(missing_ok=True)
            QMessageBox.warning(self, "Mapping could not be saved", str(error))
            return
        self._source, self._mapping = source, dialog.mapping
        if native:
            self.native.show_document(document, notice="Saved the assigned footprint and its mapping for PCB Design.")
        else:
            if target is not None:
                self._descriptor = replace(self._descriptor, path=target)
            self._show_mapping_status()
            self.status.setText(self.status.text() + " · Saved for PCB Design.")
        self._controls()

    def _edit_geometry(self):
        source = self._descriptor
        dialog = KiCadPadEditor(source.editable_pads, self, note=source.note, reserved_numbers=source.pad_numbers,
                               preview_svg=colorize_kicad_preview(source.svg, self._colors),
                               source_name=source.path.stem, outlines=source.outlines, colors=self._colors)
        destination = self._recovery_directory / f"kicad-footprint-{uuid4().hex}.kicad_mod"
        self._pad_draft = (dialog, source, destination)
        self._pad_checkpoint = None
        try:
            accepted = dialog.exec() == QDialog.DialogCode.Accepted
        finally:
            self._pad_draft = self._pad_checkpoint = None
        if not accepted:
            return
        edits, additions, removals = tuple(dialog.edits.values()), dialog.added_pads, dialog.removed_pads
        if not (edits or additions or removals):
            return
        target = self._copy_destination(source.path.name)
        kind, pins, mapping = self._kind, self._pins(), dict(self._mapping)
        loader, assignments = self.source_loader, self.assignments

        def save_copy():
            save_edited_footprint(source.path, target, edits, added_pads=additions, removed_pads=removals,
                                  expected_digest=source.source_digest)
            try:
                descriptor = loader(str(target), kind, mapping)
                available = set(descriptor.pad_numbers)
                remaining = {pin: kept for pin, numbers in mapping.items()
                             if (kept := tuple(number for number in numbers if number in available))}
                assignments.save(kind, FootprintBinding(str(target), remaining), pin_ids=pins, pad_numbers=available)
                return descriptor, remaining
            except (OSError, ValueError, RuntimeError):
                target.unlink(missing_ok=True)
                raise

        self._queue(str(target), mapping, manual=True, operation=save_copy)

    def _edit_in_kicad(self):
        from ..services.kicad_roundtrip import stage_footprint_edit
        from .kicad_edit_dialog import KiCadEditDialog

        if self._busy or not self.native.is_footprint_eligible(self._kind):
            return
        source = self._descriptor if self.pages.currentWidget() is self.kicad_page else None
        directory = self.directory / ".kicad-edits"
        try:
            toolchain = self.toolchain_loader()
            if source is not None:
                edit = stage_footprint_edit(directory, source=source.path, source_digest=source.source_digest)
                mapping = dict(self._mapping)
            else:
                draft = self.native.footprint()
                edit = stage_footprint_edit(directory, footprint=replace(draft, name=draft.name or "Current Footprint"))
                mapping = _native_mapping(draft)
        except (OSError, RuntimeError, ValueError) as error:
            QMessageBox.warning(self, "KiCad edit could not be opened", str(error))
            return

        originating_request = self._request
        dialog = KiCadEditDialog(edit, toolchain, edit.read_changes, self)
        dialog.open_editor()
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        saved_bytes = dialog.value
        dialog.deleteLater()
        if not accepted or self._request != originating_request:
            return

        target = self._copy_destination(edit.item_file.name)
        kind, load_source = self._kind, self.source_loader

        def verify_copy():
            target.parent.mkdir(parents=True, exist_ok=True)
            created = False
            try:
                with target.open("xb") as stream:
                    created = True
                    stream.write(saved_bytes)
                descriptor = load_source(str(target), kind, mapping)
            except (OSError, RuntimeError, ValueError):
                if created:
                    target.unlink(missing_ok=True)
                raise
            available = set(descriptor.pad_numbers)
            return descriptor, {pin: numbers for pin, numbers in mapping.items() if available.issuperset(numbers)}

        self._queue(str(target), mapping, manual=True, operation=verify_copy, activity="Importing saved KiCad footprint…")
