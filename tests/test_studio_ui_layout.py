from __future__ import annotations

import pytest
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea

from studio_dirty_state_base import *
from studio_desk import DeskPage
from studio_help import InfoButton
from studio_run import DATASHEET_STAGES


pytestmark = [pytest.mark.qt_slow, pytest.mark.gui_workflow]


class StudioUiLayoutTests(StudioDirtyStateBase):
    def test_workspace_shows_explicit_preset_actions_and_project_save_status(self) -> None:
        self.assertEqual(self.window.project_save_state_indicator.text(), "Project saved")
        self.assertFalse(self.window.preset_apply_button.isEnabled())
        self.assertFalse(self.window.preset_save_button.isEnabled())
        self.window.global_presets["Preset A"] = {"smooth": 9}
        self.window.refresh_preset_list(select_name="Preset A")

        self.assertTrue(self.window.preset_apply_button.isEnabled())
        self.assertFalse(self.window.preset_save_button.isEnabled())
        self.window.preset_editor.beam_smooth.setValue(8)
        self.assertTrue(self.window.preset_save_button.isEnabled())
        self.assertIn("Unsaved preset", self.window.preset_state_label.text())
        self.assertFalse(self.window.has_unsaved_project_changes())
        self.window._assign_project_preset("Preset A")
        self.window.flush_derived_paths_refresh()
        self.assertEqual(self.window.project_save_state_indicator.text(), "Project has unsaved changes")

    def test_processing_columns_align_and_stack_without_large_gaps(self) -> None:
        self.window.show()
        self.window.desk_nav.button(DeskPage.PRESETS).click()
        editor = self.window.preset_editor
        panel = editor.processing_panel
        left, right = panel._cards
        frequency = left.layout().itemAt(0).widget()
        smoothing = left.layout().itemAt(1).widget()
        for width, columns in ((1500, 2), (960, 1)):
            self.window.resize(width, 800)
            self.app.processEvents()
            self.assertEqual(panel._columns, columns)
            self.assertEqual(smoothing.y() - frequency.geometry().bottom() - 1, left.layout().spacing())
            if columns == 2:
                self.assertEqual(left.y(), right.y())
            else:
                self.assertLess(left.y(), right.y())
                self.assertEqual(left.width(), panel.width())
                self.assertEqual(right.width(), panel.width())
            self.assertEqual(editor.currentWidget().horizontalScrollBar().maximum(), 0)

    def test_readiness_routes_from_presets_to_project_fields(self) -> None:
        self.assign_preset(datasheet_template="Missing template.pdf")
        self.window._focus_desk_issue("missing_template")
        self.assertTrue(self.window.desk_nav.button(DeskPage.PRESETS).isChecked())
        self.assertEqual(self.window.preset_editor.tabText(self.window.preset_editor.currentIndex()), "PDF settings")
        self.assertEqual(self.window.store.get("desk_preset_tab_name"), "PDF settings")

        self.window._focus_desk_issue("invalid_technical_data_sheet")
        document = self.window.desk_pages.currentWidget()
        self.assertEqual(self.window.desk_pages.currentIndex(), DeskPage.PROJECT_DOCUMENT)
        self.assertTrue(document.isAncestorOf(self.window.technical_sheet_combo))
        self.assertNotIn("Datasheet output", [label.text() for label in document.findChildren(QLabel)])

    def test_setup_restores_legacy_preset_page(self) -> None:
        self.window.store.set("desk_setup_tab_name", "Overrides")
        self.window.store.set("desk_override_tab_name", "Plot style")
        self.window.store.set("desk_setup_section", "Presets")
        root = Path(self.temp_dir.name)
        with (
            mock.patch.object(studio_module, "STATE_FILE", root / "studio-state.json"),
            mock.patch.object(studio_module, "ProjectStore", return_value=self.window.project_store),
            mock.patch.object(studio_module, "preset_storage_dir", return_value=root / "Presets"),
            mock.patch.object(studio_module, "legacy_preset_storage_dirs", return_value=[]),
        ):
            reopened = ModernMainWindow()
        try:
            self.assertEqual(reopened.desk_pages.currentIndex(), DeskPage.PRESETS)
            self.assertTrue(reopened.desk_nav.button(DeskPage.PRESETS).isChecked())
            reopened.desk_nav.button(DeskPage.PROJECT_DOCUMENT).click()
            self.assertEqual(reopened.desk_pages.currentIndex(), DeskPage.PROJECT_DOCUMENT)
            self.assertEqual(reopened.store.get("desk_setup_tab_name"), "Document")
            self.assertEqual(reopened.preset_editor.tabText(reopened.preset_editor.currentIndex()), "Cartesian plots")
            self.assertEqual(reopened.store.get("desk_setup_section"), "Project")
            reopened.desk_nav.button(DeskPage.PRESETS).click()
            reopened._select_tab(reopened.preset_editor, "Polar plots")
            self.assertEqual(reopened.store.get("desk_setup_section"), "Presets")
            self.assertEqual(reopened.store.get("desk_preset_tab_name"), "Polar plots")
        finally:
            reopened.close()
            reopened.deleteLater()
            self.app.sendPostedEvents(reopened, QEvent.Type.DeferredDelete)

    def test_plot_style_tabs_group_controls_and_reset_independently(self) -> None:
        self.assign_preset(cartesian_figure_width=14.0, polar_figure_size=11.0, grid_color="#112233")
        editor = self.window.preset_editor
        self.assertEqual(
            [editor.tabText(index) for index in range(editor.count())],
            ["Processing", "Y-Axis Ranges", "Cartesian plots", "Polar plots", "PDF settings"],
        )
        self.window._select_tab(editor, "Polar plots")
        polar = editor.currentWidget()
        self.assertTrue(polar.isAncestorOf(editor.polar_azimuth_line1))
        self.assertTrue(polar.isAncestorOf(editor.rings))
        reset_polar = next(button for button in polar.findChildren(QPushButton) if button.text() == "Reset polar style")
        reset_polar.click()
        self.assertEqual(editor.polar_figure_size.value(), 9.0)
        self.assertEqual(editor.cartesian_figure_width.value(), 14.0)
        self.assertEqual(editor.plot_grid.color(), "#112233")

        editor.polar_figure_size.setValue(11.0)
        self.window._select_tab(editor, "Cartesian plots")
        cartesian = editor.currentWidget()
        self.assertTrue(cartesian.isAncestorOf(editor.plot_grid))
        self.assertTrue(cartesian.isAncestorOf(editor.beamwidth_3db_color))
        self.assertTrue(cartesian.isAncestorOf(editor.vswr_legend_labels))
        reset_cartesian = next(
            button for button in cartesian.findChildren(QPushButton) if button.text() == "Reset Cartesian style"
        )
        reset_cartesian.click()
        self.assertEqual(editor.cartesian_figure_width.value(), 12.0)
        self.assertEqual(editor.polar_figure_size.value(), 11.0)
        self.assertEqual(self.window.current_preset_settings().cartesian_figure_width, 14.0)

    def test_project_unsaved_indicator_lists_added_far_field_file(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.app.processEvents()

        diff_items = self.window.project_save_state_indicator.diff_items()

        self.assertTrue(any(item.startswith("Far-field file added:") and item.endswith("a.ffs") for item in diff_items))

    def test_project_unsaved_indicator_diff_clears_after_save(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.app.processEvents()

        self.assertTrue(self.window.project_save_state_indicator.diff_items())

        self.window.save_project_changes()
        self.app.processEvents()

        self.assertEqual(self.window.project_save_state_indicator.diff_items(), [])

    def test_project_unsaved_indicator_lists_changed_setting(self) -> None:
        self.assign_preset(smooth=11)
        self.window.flush_derived_paths_refresh()

        diff_items = self.window.project_save_state_indicator.diff_items()
        self.assertTrue(any(item.startswith("Assigned preset:") for item in diff_items))

    def test_style_color_selectors_share_palette_with_previews(self) -> None:
        selectors = [
            self.window.preset_editor.plot_grid,
            self.window.preset_editor.plot_line1,
            self.window.preset_editor.plot_line2,
            self.window.preset_editor.polar_azimuth_line1.color_selector,
            self.window.preset_editor.polar_azimuth_line2.color_selector,
            self.window.preset_editor.polar_elevation_line1.color_selector,
            self.window.preset_editor.polar_elevation_line2.color_selector,
            self.window.preset_editor.beamwidth_3db_color,
            self.window.preset_editor.beamwidth_6db_color,
            self.window.preset_editor.beamwidth_10db_color,
        ]
        expected_colors = [color for _name, color in DEFAULT_COLOR_OPTIONS]

        for selector in selectors:
            combo = selector.combo
            self.assertEqual([combo.itemData(i) for i in range(combo.count() - 1)], expected_colors)
            self.assertTrue(all(not combo.itemIcon(i).isNull() for i in range(combo.count())))

    def test_generation_desk_navigation_opens_five_sidebar_pages(self) -> None:
        self.window._compact_layout = False
        self.window._apply_layout_metrics()

        self.assertEqual(self.window.desk_rail.width(), 218)
        self.assertEqual(
            [button.text() for button in self.window.desk_nav.buttons()],
            ["Project Sources", "Project Document", "Presets", "Generate", "Output files"],
        )
        for page in DeskPage:
            button = self.window.desk_nav.button(page)
            button.click()
            self.assertTrue(button.isChecked())
            self.assertEqual(self.window.desk_pages.currentIndex(), page)
        self.assertTrue(self.window.desk_pages.widget(DeskPage.PROJECT_SOURCES).isAncestorOf(self.window.desk_sources))
        self.assertTrue(self.window.desk_pages.widget(DeskPage.PROJECT_DOCUMENT).isAncestorOf(self.window.adf_model))
        self.assertTrue(self.window.desk_pages.widget(DeskPage.PRESETS).isAncestorOf(self.window.preset_editor))
        icons = [
            self.window.desk_nav.button(page).icon().pixmap(16, 16).toImage()
            for page in (DeskPage.PROJECT_SOURCES, DeskPage.PROJECT_DOCUMENT, DeskPage.PRESETS)
        ]
        self.assertTrue(all(not icon.isNull() for icon in icons))
        self.assertEqual(len({bytes(icon.constBits()) for icon in icons}), 3)

    def test_project_picker_contains_projects_and_keeps_new_project_button_visible(self) -> None:
        window = self.window
        window.show()
        self.assertEqual([window.project_combo.itemText(i) for i in range(window.project_combo.count())], [self.project.name])
        self.assertEqual(window.desk_new_project.text(), "New Project")
        for page in DeskPage:
            window.desk_nav.button(page).click()
            self.assertTrue(window.desk_new_project.isVisible())
        self.assertGreater(window.desk_new_project.y(), window.project_combo.y())

        with mock.patch.object(window.project_store, "list_projects", return_value=[]):
            window.refresh_project_list()
        self.assertEqual(window.project_combo.count(), 0)
        self.assertEqual(window.project_combo.currentIndex(), -1)
        self.assertTrue(window.desk_new_project.isVisible())
        with mock.patch.object(studio_module, "ProjectDialog") as project_dialog:
            dialog = project_dialog.return_value
            dialog.exec.return_value = QDialog.Accepted
            dialog.project_name.return_value = "New antenna"
            dialog.preset_name.return_value = ""
            window.desk_new_project.click()
        self.assertEqual(window.active_project_name, "New antenna")
        self.assertEqual(window.desk_pages.currentIndex(), DeskPage.PROJECT_SOURCES)

    def test_outputs_table_grows_with_window_and_owns_folder_action(self) -> None:
        window = self.window
        window.show()
        window.desk_nav.button(DeskPage.OUTPUTS).click()
        self.assertTrue(window.desk_other_files.isAncestorOf(window.desk_open_folder))
        heights = []
        for height in (620, 840):
            window.resize(1150, height)
            self.app.processEvents()
            self.assertTrue(window.desk_open_folder.isVisible())
            heights.append(window.desk_file_grid.height())
        self.assertGreaterEqual(heights[1] - heights[0], 200)

    def test_radiation_lists_fill_document_page_as_window_grows(self) -> None:
        window = self.window
        window.show()
        window.desk_nav.button(DeskPage.PROJECT_DOCUMENT).click()
        heights = []
        for height in (760, 1020):
            window.resize(1150, height)
            self.app.processEvents()
            self.assertTrue(window.radiation_clear_button.isVisible())
            self.assertEqual(window.radiation_unselected.height(), window.radiation_selected.height())
            heights.append(window.radiation_selected.height())
        self.assertGreater(heights[1], 330)
        self.assertGreaterEqual(heights[1] - heights[0], 240)

    def test_action_buttons_fit_in_the_minimum_window(self) -> None:
        if self.app.platformName() != "windows":
            self.skipTest("Requires native Windows font metrics")
        window = self.window
        window.resize(window.minimumSize())
        window.show()
        for page, buttons in (
            (DeskPage.GENERATE, (window.desk_validate_project, window.desk_run_actions)),
            (DeskPage.OUTPUTS, (window.desk_open_folder, window.desk_clear_outputs, window.desk_open_selected)),
        ):
            window.desk_nav.button(page).click()
            self.app.processEvents()
            page_widget = window.desk_pages.currentWidget()
            scroll = page_widget if isinstance(page_widget, QScrollArea) else page_widget.findChild(QScrollArea)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            for button in buttons:
                viewport = scroll.viewport()
                corner = button.mapTo(viewport, button.rect().bottomRight())
                self.assertTrue(viewport.rect().contains(corner), button.text())

    def test_contextual_help_explains_controls_without_triggering_them(self) -> None:
        window = self.window
        window.desk_nav.button(DeskPage.PROJECT_DOCUMENT).click()
        pane_help = window.radiation_frequency_card.findChild(InfoButton)
        self.assertEqual(pane_help.accessibleName(), "Help for Radiation pattern frequencies")
        self.assertIn("Clear selection omits the patterns", pane_help.accessibleDescription())
        with mock.patch("studio_help.QWhatsThis.showText") as show:
            pane_help.click()
        self.assertIn("Project defaults", show.call_args.args[1])
        self.assertIs(show.call_args.args[2], pane_help)
        self.assertEqual(window.desk_pages.currentIndex(), DeskPage.PROJECT_DOCUMENT)
        self.assertTrue(any(
            hint.accessibleName() == "Help for ADF model"
            for hint in window.desk_pages.currentWidget().findChildren(InfoButton)
        ))
        self.assertTrue(window.preset_editor.findChildren(InfoButton))

    def test_configuration_changes_debounce_refresh_work(self) -> None:
        with mock.patch.object(self.window, "refresh_derived_paths") as refresh:
            for _index in range(5):
                self.window.on_project_configuration_changed()

            self.assertEqual(refresh.call_count, 0)

            self.window.flush_derived_paths_refresh()

        self.assertEqual(refresh.call_count, 1)

    def test_progress_updates_debounce_refresh_work(self) -> None:
        with mock.patch.object(self.window, "refresh_derived_paths") as refresh:
            for index in range(5):
                self.window.on_proc_progress(
                    {"stage": "beam", "current": index + 1, "total": 5, "label": "Processing sample.ffs"}
                )

            self.assertEqual(refresh.call_count, 0)

            self.window.flush_derived_paths_refresh()

        self.assertEqual(refresh.call_count, 1)

    def test_helper_buttons_are_not_tab_stops(self) -> None:
        beam_field = next(field for field in self.window.findChildren(StepperField) if field.spinbox is self.window.preset_editor.beam_smooth)
        self.assertEqual(beam_field.minus.focusPolicy(), Qt.NoFocus)
        self.assertEqual(beam_field.plus.focusPolicy(), Qt.NoFocus)
        self.assertIs(beam_field.focusProxy(), beam_field.spinbox)

        self.assertEqual(self.window.preset_editor.plot_grid.prev_btn.focusPolicy(), Qt.NoFocus)
        self.assertEqual(self.window.preset_editor.plot_grid.next_btn.focusPolicy(), Qt.NoFocus)
        self.assertIs(self.window.preset_editor.plot_grid.focusProxy(), self.window.preset_editor.plot_grid.combo)

    def test_restore_geometry_uses_saved_window_size(self) -> None:
        self.window.store.set("window_width", 1234)
        self.window.store.set("window_height", 777)
        self.window.resize(900, 900)

        self.window._restore_geometry()
        self.app.processEvents()

        self.assertEqual(self.window.width(), 1234)
        self.assertEqual(self.window.height(), 777)

    def test_theme_selector_supports_additional_themes_and_persists_selection(self) -> None:
        self.assertEqual(self.window.theme_selector.count(), 5)
        theme_index = self.window.theme_selector.findData("sage")

        self.assertGreaterEqual(theme_index, 0)

        self.window.theme_selector.setCurrentIndex(theme_index)
        self.app.processEvents()

        self.assertEqual(self.window.theme, "sage")
        self.assertEqual(self.window.store.get("theme"), "sage")
        self.assertEqual(self.window.theme_selector.currentText(), "Sage")
        self.assertGreaterEqual(QApplication.font().pointSizeF(), 10.0)

    def test_generate_keeps_one_build_table_and_console_across_layouts(self) -> None:
        self.window._show_desk_page(DeskPage.GENERATE)
        generate = self.window.desk_pages.currentWidget()
        self.assertTrue(generate.isAncestorOf(self.window.desk_readiness))
        self.assertTrue(generate.isAncestorOf(self.window.desk_source_checks[0]))
        self.assertEqual(self.window.desk_readiness.findChild(QLabel, "deskSection").text(), "Readiness")
        self.assertNotIn("Output", [label.text() for label in generate.findChildren(QLabel)])
        for widths, compact, rail in (((1200, 1300), True, 208), ((1440, 1600), False, 218)):
            with (
                mock.patch.object(self.window, "_screen_available_height", return_value=widths[0]),
                mock.patch.object(self.window, "_available_window_width", return_value=widths[1]),
            ):
                self.window._update_layout_mode(force=True)
            self.assertEqual(self.window._compact_layout, compact)
            self.assertEqual(self.window.desk_rail.width(), rail)
            self.assertEqual(self.window.desk_build_grid.rowCount(), len(DATASHEET_STAGES))
            self.assertEqual(self.window.console_toggle.text(), "Show Console")
            self.assertGreaterEqual(QApplication.font().pointSizeF(), 10.0)

    def test_build_states_use_distinct_colors(self) -> None:
        states = ("ready", "warning", "error", "active")
        colors = {self.window.desk_state_color(state).name() for state in states}
        self.assertEqual(len(colors), len(states))
