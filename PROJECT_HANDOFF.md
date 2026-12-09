# Antenna Toolkit handoff

## Setup

This Windows PySide6 app processes CST far-field `.ffs` exports and Touchstone `.s1p`/`.s2p` files. Create a `.venv`, install `requirements.txt` plus `PySide6` and `pytest`, then run `.venv\Scripts\python.exe antenna_toolkit_studio.py`. Create `Input data/Far-field/` for CST exports and `Input data/Touchstone/` for S-parameter files. Keep local Technical Data workbooks directly in `Input data/`. Git ignores `Input data/` and `Projects/`. Restore the original input files separately when transferring saved projects to a new checkout.

## Pipeline

- `antenna_toolkit_studio.py` manages projects and setup controls, `studio_desk.py` builds the Generation Desk views, and `studio_preview.py` renders PDF pages. `studio_run.py` queues stages. `pipeline/commands.py` builds CLI arguments, while `pipeline/stages.py` and `pipeline/versions.py` track which outputs need to be regenerated.
- `beamwidth_xlsx.py` builds the beam workbook and pattern exports. `adf_export.py` writes one NSMA ADF envelope per project under `radiaiton pattern files/adf/`. The Standards Compliance min/max fields select the included samples in GHz. A zero bound is unrestricted. ADF gain headers use directivity, and frequency headers report the actual included band in MHz.
- `compliance_report.py` generates ETSI/FCC results. `extract_data_xlsx.py` summarizes far-field and Touchstone metrics. `plot.py` and `plot_vswr.py` generate chart assets.
- `datasheet_pdf.py` assembles template PDFs from the Extract workbook, plot assets, and technical data. `datasheet/models.py` formats performance fields. A cut without a downward threshold crossing can leave a beamwidth blank in Extract. The datasheet shows `N/A` for that individual value and retains the other thresholds and polarizations.

## Studio settings and run readiness

- Input pickers open their matching folders. Studio resolves old flat input paths to the corresponding subfolder when the original is absent. Run freshness compares the resolved input paths and file fingerprints so a folder move alone does not require a rerun.

- **Project** saves source paths, port labels, worksheet, radiation frequencies, ADF model, effective reusable settings, and run history. **Presets** has a separate draft using the same reusable forms. **Save preset** writes to `Presets/`. **Apply preset** previews and copies the saved reusable settings into the project draft. The project records the last applied preset name for reference.
- Project schema v8 stores the effective settings. Opening a linked legacy project snapshots its embedded or shared preset. Studio also snapshots unopened legacy projects before an explicit shared preset change can affect them. Run snapshots retain their existing format.
- Run readiness, validation, and the Generate PDF, Full Pipeline, stage, and needed-output actions use common preflight checks in `pipeline/preflight.py`. A project's optional local Technical data worksheet is stored with its source. Existing projects keep automatic worksheet selection, with **Datasheet** as the Google Sheet default.

## Generation Desk UI design

The PySide6 app opens in Generation Desk with persistent **Project setup**, **Generate**, and **Output files** navigation. The first launch under this UI selects Midnight, and subsequent launches use the saved theme. The original mockups describe the visual style.

| Area | Mockups |
| --- | --- |
| Project setup | [New project](design/generation-desk/01-new-project.png), [Sources](design/generation-desk/02-sources.png), [Apply shared preset](design/generation-desk/03-apply-preset.png), [Document](design/generation-desk/04-document.png), [Processing](design/generation-desk/05-processing.png), [Plot style](design/generation-desk/06-plot-style.png) |
| Generate | [Ready and build plan](design/generation-desk/07-generate-ready.png), [Running](design/generation-desk/08-generating.png), [Failed and retry](design/generation-desk/09-generate-failed.png), [Complete](design/generation-desk/10-generate-complete.png) |
| Output files | [Output browser](design/generation-desk/11-output-files.png), [Review PDF](design/generation-desk/12-pdf-review.png) |

- **Project setup** has **Project** and **Presets** sections. **Project** contains **Sources**, **Document**, and **Overrides**. **Sources** groups far-field, Touchstone, and Technical data. **Document** uses click-to-move frequency lists. Saved unavailable selections stay with the project and are excluded from export. Defaults use the template's automatic selection, while an explicit empty selection omits radiation patterns. Only PDFs with the old empty-selection behavior require a one-time rebuild.
- **Overrides** and **Presets** share **Processing**, **Y-Axis Ranges**, **Plot style**, and **PDF settings** forms with independent values. Processing uses top-aligned columns that stack on compact windows. **Generate** uses a single readiness banner, build table, and **Show Console**. **Project actions** contains the full pipeline, standalone stages, validation, and output cleanup.
- **Generate PDF** reuses current dependencies and keeps the previous PDF accessible during regeneration or after failure. Retry resumes from the remaining steps. The build table shows Compliance when the manual run includes it.
- **Review PDF** stays inside Studio and renders the published file with thumbnails, page navigation, and zoom. It opens the PDF from memory so the file can be replaced while it is being reviewed. On compact windows the build table stacks above the output panel.

## Verification

Run `python tools/test_targeted.py` for relevant checks and `python -m pytest -m export_acceptance -q` for export changes. Generation Desk regression coverage is in `tests/test_generation_desk.py`. Keep Qt workflow tests targeted and run them sequentially. To verify recovery with the same project, use **Show Console**, fix the reported issue, then select **Retry failed step**.
