# Antenna Toolkit handoff

## Setup

This Windows PySide6 app processes CST far-field `.ffs` exports and Touchstone `.s1p`/`.s2p` files. Create a `.venv`, install `requirements.txt` plus `PySide6` and `pytest`, then run `.venv\Scripts\python.exe antenna_toolkit_studio.py`. Keep CST exports in `Input data/Far-field/`, Touchstone files in `Input data/Touchstone/`, and local Technical Data workbooks in `Input data/`. Project outputs are under `Projects/`. Local inputs and projects may need to be supplied separately on a new machine.

## Pipeline

- `antenna_toolkit_studio.py` and `studio_run.py` manage projects and queue stages. `pipeline/commands.py` builds CLI arguments, while `pipeline/stages.py` and `pipeline/versions.py` track which outputs need to be regenerated.
- `beamwidth_xlsx.py` builds the beam workbook and pattern exports. `adf_export.py` writes one NSMA ADF envelope per project under `radiaiton pattern files/adf/`. The Standards Compliance min/max fields select the included samples in GHz. A zero bound is unrestricted. ADF gain headers use directivity, and frequency headers report the actual included band in MHz.
- `compliance_report.py` generates ETSI/FCC results. `extract_data_xlsx.py` summarizes far-field and Touchstone metrics. `plot.py` and `plot_vswr.py` generate chart assets.
- `datasheet_pdf.py` assembles template PDFs from the Extract workbook, plot assets, and technical data. `datasheet/models.py` formats performance fields. A cut without a downward threshold crossing can leave a beamwidth blank in Extract. The datasheet shows `N/A` for that individual value and retains the other thresholds and polarizations.

## Studio settings and run readiness

- Input pickers open their matching folders. Studio resolves old flat input paths to the corresponding subfolder when the original is absent. Run freshness compares the resolved input paths and file fingerprints so a folder move alone does not require a rerun.

- Projects save their own input paths, port labels, radiation frequency selections, processing, plot and PDF settings, and run history. **Preview and apply** copies values from a shared preset into the active project. The ADF model stays with the project. **Save as preset** and **Update shared preset** write reusable settings to `Presets/`. The project records the last applied preset name for reference.
- Project schema v8 stores the effective settings. Opening a linked legacy project snapshots its embedded or shared preset. Studio also snapshots unopened legacy projects before an explicit shared preset change can affect them. Run snapshots retain their existing format.
- Run readiness, validation, and the Full Pipeline, stage, and needed-output actions use common preflight checks in `pipeline/preflight.py`.

## Generation Desk UI design

The selected design is the dark Generation Desk with an orange primary action and persistent **Project setup**, **Generate**, and **Output files** navigation. The following are design references for the PySide6 UI.

| Area | Mockups |
| --- | --- |
| Project setup | [New project](design/generation-desk/01-new-project.png), [Sources](design/generation-desk/02-sources.png), [Apply shared preset](design/generation-desk/03-apply-preset.png), [Document](design/generation-desk/04-document.png), [Processing](design/generation-desk/05-processing.png), [Plot style](design/generation-desk/06-plot-style.png) |
| Generate | [Ready and build plan](design/generation-desk/07-generate-ready.png), [Running](design/generation-desk/08-generating.png), [Failed and retry](design/generation-desk/09-generate-failed.png), [Complete](design/generation-desk/10-generate-complete.png) |
| Output files | [Output browser](design/generation-desk/11-output-files.png), [Review PDF](design/generation-desk/12-pdf-review.png) |

- Start new projects from the project picker. Show blockers beside the affected input, Google sign-in when a Google Sheet is selected, and the settings change list before a preset is applied. Use enable checkboxes for far-field inputs and editable text fields for ADF manufacturer and model.
- Use shared preflight and output freshness to explain the build plan, reuse valid prerequisites, and leave the last successful PDF accessible while updating or after a failure. Keep the full pipeline and individual stages under **Other run options**. Stay on **Generate** after completion and offer **Review PDF**. Render the actual generated PDF and derive page labels from its contents when available.

## Verification

Run `python tools/test_targeted.py` for relevant checks and `python -m pytest -m export_acceptance -q` for export changes. Keep Qt workflow tests targeted and run them sequentially. Use Studio’s Run tab and console to identify the failed stage, then **Run Failed Stage** to verify a fix against the same project inputs.
