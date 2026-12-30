# Antenna Toolkit

Windows desktop tool for processing CST Studio Suite exports:

- 3D far-field `.ffs` files
- Touchstone `.s1p` / `.s2p` S-parameter files

It generates:

- beamwidth and gain workbook `.xlsx`
- ETSI EN 302 217 / FCC Part 101 compliance workbook `.xlsx`
- extracted metrics workbook `.xlsx`
- datasheet `.pdf`
- Cartesian SVG plots
- polar SVG plots
- VSWR SVG plots
- `.ant` files for each frequency sample

## Project Layout

- [antenna_toolkit_studio.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/antenna_toolkit_studio.py)
  Main PySide6 Studio GUI with project management
- [studio_support.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/studio_support.py)
  Shared Studio runtime helpers for state, presets, path handling, and subprocess execution
- [project_store.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/project_store.py)
  Persistent project storage and project-scoped output paths
- [beamwidth_xlsx.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/beamwidth_xlsx.py)
  Reads `.ffs` files and generates the workbook and `.ant` files
- [compliance_report.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/compliance_report.py)
  Checks co-/cross-polar directivity against ETSI EN 302 217-4 V2.2.1 and FCC Part 101 antenna requirements
- [plot.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/plot.py)
  Generates gain, beamwidth, beam efficiency, and polar plots from the workbook
- [plot_vswr.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/plot_vswr.py)
  Generates VSWR plots from Touchstone files
- [extract_data_xlsx.py](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/extract_data_xlsx.py)
  Builds the extracted-data workbook
- [Launch Antenna Toolkit Studio.cmd](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/Launch%20Antenna%20Toolkit%20Studio.cmd)
  Double-click launcher for the Studio GUI
- `Input data/Far-field/`
  Local CST far-field exports (`.ffs`)
- `Input data/Touchstone/`
  Local Touchstone S-parameter files (`.s1p` and `.s2p`)
- `Input data/`
  Local Technical Data workbooks. Git ignores the input folder and its contents.
- `Projects/`
  Generated per-project workspaces with `project.json` and outputs

## Requirements

- Windows
- Python 3
- Packages from [requirements.txt](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/requirements.txt)
- `PySide6` for the GUI

Install dependencies:

```powershell
python -m pip install -r requirements.txt
python -m pip install PySide6
```

## Testing

Use the smallest test tier that covers the change. Avoid one broad `python -m pytest` run as the default local signal.

### Test Tiers

| Tier | Use When | Command |
| --- | --- | --- |
| Smoke | Python files changed | `python -m compileall -q <changed .py files>` |
| Targeted | Normal development loop | `python tools/test_targeted.py` |
| Quick broad | You want broad non-GUI coverage | `python -m pytest -m "not qt_slow" -q` |
| GUI targeted | Studio behavior changed | Run exact node ids or small `-k` chunks from `tools/test_targeted.py` |
| Export acceptance | Datasheet/PDF/plot-size output changed | `python -m pytest -m export_acceptance -q` |
| Release | Pre-release confidence | Split by subsystem; use `--durations=20` on slow groups |

The recommender prints commands without running them:

```powershell
python tools/test_targeted.py
python tools/test_targeted.py studio_run.py tests/test_studio_run_workflow.py
```

Studio GUI workflow tests are marked `qt_slow` and `gui_workflow`. They are valid tests, but they should usually be run by exact node id or small `-k` chunks. Do not run Qt-heavy Studio files in parallel.

For datasheet PDF export, plot sizing, and Studio size-propagation changes, use the targeted acceptance suite:

```powershell
python -m pytest -m export_acceptance -q
```

For broader release checks, run test files by subsystem instead of one long full-suite command:

```powershell
python -m pytest tests/test_datasheet_pdf.py tests/test_datasheet_visual_regression.py -q
python -m pytest tests/test_pipeline_commands.py tests/test_cartesian_plot_dimensions.py tests/test_studio_pipeline.py -q
python -m pytest tests/test_studio_dirty_state.py -q --durations=20
```

## Launching The App

The easiest way is to double-click:

- [Launch Antenna Toolkit Studio.cmd](/C:/Users/capek/OneDrive/Documents/Git/antenna-toolkit-dev/Launch%20Antenna%20Toolkit%20Studio.cmd)

You can also run the GUI from a terminal:

```powershell
python antenna_toolkit_studio.py
```

## Studio Workflow

### 1. Set up a project

- Select an existing project from **Active project** or click **New Project** below it. Choose a shared preset or use the built-in defaults.
- Open **Project Sources** to add CST far-field files, set their port labels, and select the Touchstone file. For optional technical data, Studio reads the first Excel worksheet or the **Datasheet** tab in Google Sheets by default. Use **Clear source** to generate with placeholders.
- To correct pointing, check **Automatically align farfield to boresight** under **Project Sources**. This option is saved per project and defaults to off.
- Open **Project Document** to enter the ADF model. Click frequencies to move them between **Unselected** and **Selected**. An empty selection omits radiation patterns from the PDF. **Project defaults** restores the template's automatic selection.
- **Use preset** previews a preset and links it to the active project. **Save project** stores the link and project-specific settings in `Projects\<project>\project.json`.
- Edit processing, Y-axis ranges, plot style, and PDF settings in **Presets**. Plot styles are on the **Cartesian plots** and **Polar plots** tabs. Set the shared grid color under **Cartesian plots**.
- Plot smoothing defaults to off. Existing presets keep their saved values. For unsmoothed curves, set **Workbook plots** and **VSWR trace** to **1** under **Presets → Processing → Smoothing**. The separate **Beam workbook** setting controls beam efficiency calculations.
- **Save preset** updates every project linked to that preset. To keep the original, edit its settings and click **Save as…**. Enter a new name. Studio selects the new preset and leaves all project links unchanged. To switch the active project to the copy, click **Use in project…**, confirm the preview, then click **Save project**.
- Opening **Presets** selects the active project's assigned preset. If edits are pending when you start generation, choose **Save preset and continue**, **Use saved settings** to keep the draft, or **Cancel**. A draft for a different preset stays separate from the run.

#### Boresight alignment

Studio uses the sample common to all enabled ports nearest the midpoint of the shared plot window. Open bounds use the available common range. A tie uses the lower frequency. For example, a 4.9–7.2 GHz window with samples every 0.1 GHz uses 6.0 GHz.

Studio reads the CST axes, finds each main beam from the −3 and −6 dB total-power boundaries in both planes, and rotates the mean port direction onto +Z. One rotation across the sweep preserves relative pointing differences and frequency-dependent squint. Aligned plots and beamwidths use both measured sides of each cut. The source files stay unchanged.

The correction applies to Beam, Extract, plots, PDF, ANT, LinkCalc, workbook NetSim, ADF and Compliance. ADF and Compliance retain their own evaluation ranges. Check the console or the Compliance **Methodology** sheet for the reference and offsets. Missing common frequencies, invalid axes, incomplete grids or ambiguous beams stop generation. Standalone NetSim and Touchstone processing are independent.

The Beam, Extract, ADF and Compliance CLIs accept the same optional argument `--align-boresight MIN_GHZ MAX_GHZ`. Use zero for an open bound.

### 2. Generate the PDF

- With Technical data omitted, the PDF uses the project name and measured values. Missing product fields show placeholders.
- **Generate** shows **Readiness**, lists required steps, and explains which outputs can be reused. Select **Generate PDF** to build the datasheet, or select **Validate project** to check inputs and settings.
- Generate and recovery runs keep chart families whose settings and files are unchanged. For example, changing the gain axis rebuilds the gain chart and its legend. Use **Plots only** to rebuild every chart.
- Studio shares validated far-field data across Beam, Compliance, ADF, and raw Extract runs. After an ADF-only edit, use **Build ADF envelope** in Generate or **ADF envelope only** under **Run actions**.
- Use **Show Console** to inspect a failure and **Retry failed step** to resume the build. The last successful PDF remains available in **Output files** during regeneration.
- **Run actions** in **Generate** contains the full pipeline, standalone stages including Compliance, and recovery runs for failed or out-of-date outputs.

### 3. Review the result

- Select **Review PDF** from the completed run or **Output files** to inspect the generated PDF using page thumbnails and zoom.
- **Other generated files** lists workbooks, charts, and radiation pattern exports. Use **Open output folder** to browse the project directory or **Clear generated files** to remove exports for one stage or the whole project.
- Click an **i** button beside a control for a short explanation.

### 4. Delete a project

- **Project actions → Delete project** removes its full `Projects\<project>\` directory, including generated results.

## Path Behavior

The GUI displays workspace-relative paths where possible, for example:

- `Input data\Far-field\SH60WB_Horizontal.ffs`
- `Projects\SH60WB\SH60WB.xlsx`

Internally, the app resolves these to real absolute filesystem paths before running the scripts.

## Output Structure

For a project named `SH60WB`, output is written to:

```text
Projects\SH60WB\
  project.json
  SH60WB.xlsx
  SH60WB-compliance.xlsx
  SH60WB_extracted_data.xlsx
  SH60WB_datasheet.pdf
  SH60WB_gain.svg
  SH60WB_beamwidth.svg
  SH60WB_beam_efficiency.svg
  SH60WB_vswr.svg
  radiaiton pattern files\
    ant_files\
    linkCalc\
    netsim\
    adf\
  polar_combined\
  polar_single\
```

`radiaiton pattern files\linkCalc\` contains one headerless `.ffs` file per
enabled far-field input and frequency sample. Each UTF-8 row is space-separated
`phi`, `theta`, and absolute total-field directivity in dBi, and filenames use
`<source-stem>-<frequencyGHz>.ffs`.

`radiaiton pattern files\netsim\` contains one extensionless JSON antenna file
per enabled far-field input. Each file retains its UUID across reruns and stores
every source frequency in MHz as a 361-by-181 gain matrix (phi rows 0..360
degrees, theta columns 0..180 degrees). Coarser source grids are interpolated
to one-degree spacing.

`radiaiton pattern files\adf\<project>.adf` is an NSMA WG16.99.050 envelope
from all enabled far-field inputs, generated by Workbook only and Full pipeline.
It contains azimuth H/H and H/V cuts for horizontal inputs and V/V and V/H cuts
for vertical inputs. A single polarization produces two cuts; H and V together
produce four, matching the attached ADF layout. Port labels or filenames identify
H/V; otherwise the dominant main-beam field determines it.

The ADF uses the **Frequency min** and **Frequency max** (GHz) selected in
**Standards compliance**, including both bounds. A zero bound is unrestricted.
Its envelope, gains, and beamwidths use only samples inside that range;
`LOWFRQ` and `HGHFRQ` report the lowest and highest included samples in MHz.
Changing these bounds marks Workbook for regeneration. If no samples match,
generation reports an error and preserves the previous outputs.

The envelope takes the highest relative level across the selected frequency
samples at each angle. Co- and cross-polar levels use the same co-polar peak
reference at each frequency. Actual opposite half-planes and native theta spacing
are retained to the format's 0.001-degree precision; absent azimuth phi planes
are interpolated periodically in dB. Zero field levels are limited to -300 dB.
Phase and unavailable physical antenna specifications are left blank.

Directivity is used as gain in `LWGAIN`, `MDGAIN`, and `HGGAIN`. These headers
use the source frequencies nearest the low, middle, and high band positions,
with the lowest peak directivity across inputs representing the antenna gain.
Mid-band beamwidth headers use the widest available port beamwidth. This is an
envelope of the supplied simulation samples, without an added manufacturing margin.
All enabled inputs should describe the same antenna and operating band.

Set **ADF manufacturer** in **Presets → Processing** and **ADF model** in **Project Document**.
Blank values use `UNKNOWN` for manufacturer
and the output filename stem for model. CLI equivalents are `--adf-manufacturer`,
`--adf-model`, and `--port-labels-json`; `--adf-fmin` and `--adf-fmax` set the
ADF frequency bounds in GHz. The file uses ASCII, Windows CRLF line
endings, and the example's `NOFREQ: -1.00` / blank `PATFRE` envelope convention.

## Workbook Contents

The generated `.xlsx` contains:

- one data sheet per input `.ffs`
- one `phi0` radiation sheet per input `.ffs`
- one `phi90` radiation sheet per input `.ffs`
- one global `summary` sheet

Numeric cells are written as real numbers, not strings.

## Standards Compliance

The Compliance stage evaluates every enabled `.ffs` file and every frequency
sample available in each file. The Standards compliance controls on the
**Processing** page under **Presets** can limit the calculation to an independent minimum and maximum
frequency in GHz. Its workbook contains:

- a per-frequency summary with the best ETSI RPE class, ETSI XPD category, and FCC performance standard passed
- a unified per-frequency results sheet with one row per applicable class, category, or standard, including exact limiting values and plain-language failure reasons
- an antenna rollup showing which classifications pass at every checked frequency in each applicable band
- a row for every applicable ETSI RPE class with co-/cross-polar pass state, limiting angle, margin, and a plain-language explanation for failures
- a row for every applicable FCC A/B/B1/B2 or band requirement with beamwidth, directivity, suppression, and XPD evidence
- a methodology sheet identifying the rule editions, source links, coordinate convention, and limitations

The checker uses Ludwig-3 co-/cross-polar components and treats directivity as
gain for all standards comparisons. This is an engineering pre-compliance
assessment from simulation or supplied pattern data, not an accredited
measurement report or regulatory certification.

## Command-Line Usage

Generate workbook from `.ffs`:

```powershell
python beamwidth_xlsx.py "Projects\SH60WB\SH60WB.xlsx" "Input data\Far-field\SH60WB_Horizontal.ffs" "Input data\Far-field\SH60WB_Vertical.ffs" --smooth 5 --theta-window 8
```

Generate the ETSI/FCC compliance workbook:

```powershell
python compliance_report.py "Projects\SH60WB\SH60WB-compliance.xlsx" "Input data\Far-field\SH60WB_Horizontal.ffs" "Input data\Far-field\SH60WB_Vertical.ffs"
```

The CLI still accepts `--fmin` and `--fmax` when an explicitly filtered report is needed.
Use `--omit-angle-range 179-180` to omit an inclusive boresight-angle range
from ETSI RPE and FCC suppression comparisons; pass a single angle such as
`--omit-angle-range 180` to omit only that sample.

Generate plots from workbook:

```powershell
python plot.py "Projects\SH60WB\SH60WB.xlsx" --out-dir "Projects\SH60WB" --fmin 4.8 --fmax 6.2 --x-step 0.2 --gain-legend-labels "Horizontal,Vertical" --beamwidth-legend-labels "Horizontal Azimuth,Horizontal Elevation,Vertical Azimuth,Vertical Elevation"
```

Generate VSWR plot:

```powershell
python plot_vswr.py "Input data\Touchstone\SH60WB.s2p" --output "Projects\SH60WB\SH60WB_vswr.svg" --fmin 4.8 --fmax 6.2 --x-step 0.2 --legend-labels "Port A,Port B"
```

Generate datasheet PDF:

```powershell
python datasheet_pdf.py "Projects\SH60WB\SH60WB_datasheet.pdf" --template "Datasheet.pdf" --extract-workbook "Projects\SH60WB\SH60WB_extracted_data.xlsx"
```

## Notes

- Studio project names are explicit and persistent
- Missing output directories are created automatically
- The x-axis lower bound is kept inside the selected frequency window instead of expanding below `fmin`
