# Antenna Toolkit handoff

## Setup

This Windows PySide6 app processes CST far-field `.ffs` exports and Touchstone `.s1p`/`.s2p` files. Create a `.venv`, install `requirements.txt` plus `PySide6` and `pytest`, then run `.venv\Scripts\python.exe antenna_toolkit_studio.py`. Create `Input data/Far-field/` for CST exports and `Input data/Touchstone/` for S-parameter files. Keep local Technical Data workbooks directly in `Input data/`. Git ignores `Input data/` and `Projects/`. Restore the original input files separately when transferring saved projects to a new checkout.

## Pipeline

- `antenna_toolkit_studio.py` manages projects and setup controls, `studio_desk.py` builds the Generation Desk views, and `studio_preview.py` renders PDF pages. `studio_run.py` queues stages. `pipeline/commands.py` builds CLI arguments, while `pipeline/stages.py` and `pipeline/versions.py` track which outputs need to be regenerated.
- `beamwidth_xlsx.py` builds the beam workbook and pattern exports. `adf_export.py` writes one NSMA ADF envelope per project under `radiaiton pattern files/adf/`. The Standards Compliance min/max fields select the included samples in GHz. A zero bound is unrestricted. ADF gain headers use directivity, and frequency headers report the actual included band in MHz.
- `compliance_report.py` generates ETSI/FCC results. `extract_data_xlsx.py` summarizes far-field and Touchstone metrics. `plot.py` and `plot_vswr.py` generate chart assets.
- `datasheet_pdf.py` assembles template PDFs from the Extract workbook, plot assets, and technical data. `datasheet/models.py` formats performance fields. A cut without a downward threshold crossing can leave a beamwidth blank in Extract. The datasheet shows `N/A` for that individual value and retains the other thresholds and polarizations.
- Netqui and RFE PDF generation report the section and first row that exceeds the existing table or continuation layout, including text that would be clipped. The stage fails before publishing and Studio keeps the previous PDF available.

## Studio settings and run readiness

- Input pickers open their matching folders. Studio resolves old flat input paths to the corresponding subfolder when the original is absent. Run freshness compares the resolved input paths and file fingerprints so a folder move alone does not require a rerun.

- **Project** saves source paths, port labels, worksheet, radiation frequencies, ADF model, the linked preset name, and run history. An empty link uses built-in defaults. **Presets** owns the reusable settings. **Save preset** writes to `Presets/` and refreshes linked projects. **Duplicate preset** creates a variant. **Use preset** previews and changes the project link.
- **Duplicate Project** preserves automatic, explicitly empty, and explicit radiation selections. The project list skips unreadable or invalid project records and logs the affected file.
- In schema v9, Studio converts older projects' custom effective settings into named presets and drops the copied values from the project. It migrates unopened legacy projects linked to a preset before overwriting that preset. Project bundles include the saved preset, and imports preserve it when a local preset with the same name differs. Missing links block generation until reassigned. Run snapshots keep their existing format.
- Run readiness, validation, and the Generate PDF, Full Pipeline, stage, and needed-output actions use common preflight checks in `pipeline/preflight.py`. Technical data is optional. A PDF without a source uses the project name, measured values, and placeholders for missing specifications. Selected sources still undergo validation. The worksheet choice is stored with its source, with **Datasheet** as the Google Sheet default.
- **Extract data** accepts far-field input, Touchstone input, or both. Each shared frequency bound independently limits Extract, Plots, VSWR, and the radiation choices available for PDF export. Zero leaves that side unrestricted. Saved radiation selections outside the current window become available again when the window expands. Outputs previously generated with a one-sided window are marked out of date.
- For an empty gain plot with a successful build, compare the preset's Gain range with `max_gain_dBi` in the Extract workbook's `ffs_detail` sheet. Assigning a preset with a wider gain range rebuilds the plots and PDF.

## Generation Desk UI design

The PySide6 app opens in Generation Desk with **Project Sources**, **Project Document**, **Presets**, **Generate**, and **Output files** in the sidebar. The project dropdown contains saved projects and defaults to the first one when the previous selection is unavailable. **New Project** stays visible below it. The first launch under this UI selects Midnight, and subsequent launches use the saved theme. The original mockups describe the visual style.

| Area | Mockups |
| --- | --- |
| Project setup | [New project](design/generation-desk/01-new-project.png), [Sources](design/generation-desk/02-sources.png), [Apply shared preset](design/generation-desk/03-apply-preset.png), [Document](design/generation-desk/04-document.png), [Processing](design/generation-desk/05-processing.png), [Plot style](design/generation-desk/06-plot-style.png) |
| Generate | [Ready and build plan](design/generation-desk/07-generate-ready.png), [Running](design/generation-desk/08-generating.png), [Failed and retry](design/generation-desk/09-generate-failed.png), [Complete](design/generation-desk/10-generate-complete.png) |
| Output files | [Output browser](design/generation-desk/11-output-files.png), [Review PDF](design/generation-desk/12-pdf-review.png) |

- **Project Sources** groups far-field, Touchstone, and Technical data. **Project Document** uses click-to-move frequency lists that expand to fill the page. Both pages share the **Use preset** and **Save project** actions. Saved unavailable selections stay with the project and are excluded from export. Defaults use the template's automatic selection, while an explicit empty selection omits radiation patterns. Only PDFs with the old empty-selection behavior require a one-time rebuild.
- **Project actions** manages project names, copies, bundles, and deletion. **Presets** contains **Processing**, **Y-Axis Ranges**, **Cartesian plots**, **Polar plots**, and **PDF settings**. **Cartesian plots** holds the grid color shared by both plot types. Processing and plot pages use top-aligned columns that stack on compact windows.
- **Generate** contains the run banner, build table, **Readiness**, **Run actions**, and **Validate project**. **Run actions** contains full, standalone, and recovery runs. On compact windows the build table stacks above **Readiness**.
- **Generate PDF** reuses current dependencies and keeps the previous PDF accessible from **Output files** during regeneration or after failure. Studio checks the plot manifest against published SVGs and legends. Missing or invalid plot assets queue Plots before PDF generation. Retry resumes from the remaining steps. The build table shows Compliance when the manual run includes it.
- Generate and recovery runs reuse unchanged chart families. `plotting/reuse.py` records the workbook, rendering settings, and chart file signatures in the artifact manifest. A gain-axis edit updates the gain chart and legend. Missing or edited assets rebuild their family when Plots runs. Projects with older manifests get signatures on their next plot build. **Plots only** and **Run Full Pipeline** rebuild every chart. Plot and VSWR publishing share a lock so their updates to the manifest are preserved.
- **Other generated files** fills the available height on **Output files** and contains **Open output folder** and **Clear generated files**. **Review PDF** stays inside Studio and renders the published file with thumbnails, page navigation, and zoom. It opens the PDF from memory so the file can be replaced while it is being reviewed.
- Click an **i** button next to a control or section for a brief explanation. The buttons support keyboard focus and open local help at the control.

## Verification

Run `python tools/test_targeted.py` for relevant checks and `python -m pytest -m export_acceptance -q` for export changes. Generation Desk regression coverage is in `tests/test_generation_desk.py`. Keep Qt workflow tests targeted and run them sequentially. To verify recovery with the same project, use **Show Console**, fix the reported issue, then select **Retry failed step**.

The bundled-template visual test compares full rendered pages for Netqui and RFE with fixtures in `tests/fixtures/datasheet_pages/`. It generates its own workbooks and plots, fixes the export date, and covers automatic, explicit, and empty radiation selections, wrapped values, and RFE continuation pages. Install the reference renderer versions with `python -m pip install -r requirements.txt -r tests/fixtures/datasheet_pages/requirements.txt` for exact comparisons.

For an approved design change, set `$env:UPDATE_DATASHEET_BASELINES = '1'` and run `python -m pytest tests/test_datasheet_pdf.py::DatasheetPdfTests::test_bundled_templates_match_approved_page_images -q`. Remove the flag with `Remove-Item Env:UPDATE_DATASHEET_BASELINES`, review the changed page images, and rerun the comparison.
