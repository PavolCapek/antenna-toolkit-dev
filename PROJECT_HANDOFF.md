# Antenna Toolkit handoff

Windows PySide6 Studio. See README.md for setup and workflow, AGENTS.md for targeted checks. Restore ignored Input data/, Projects/ and Presets/ separately on a new computer. Studio resolves older flat input paths under Far-field/ and Touchstone/. Moving a file alone should not invalidate the run.

## Studio and pipeline

- antenna_toolkit_studio.py owns project state, studio_desk.py the Generation Desk, studio_run.py the queue and studio_preview.py the in-memory PDF viewer. UI references live in design/generation-desk/. All run actions share pipeline/preflight.py. Check pipeline/commands.py for CLI arguments and pipeline/stages.py and versions.py for freshness.
- Schema v9 stores sources, port labels, worksheet override, ADF model, radiation selection, run history and a preset link on the project. Empty links use built-in defaults. Missing named presets block generation. Duplicate the preset for project-specific changes. Preserve legacy effective settings before overwriting shared presets. Bundles carry the linked preset.
- Opening Presets follows the project link, including on startup. Generation must resolve pending preset edits before planning or preflight. Using saved settings preserves the draft. Only the assigned preset can be saved through the run prompt.
- Plot smoothing defaults to 1 (off). Saved presets override it. Local SH30WB uses RFE-WB - SH30WB so the shared RFE-WB stays unchanged. Beam smoothing affects efficiency independently. Unsmoothed SVGs preserve dense samples. Polar curves still use per-curve peak normalization and a dB floor. For an empty gain plot compare the gain axis with ffs_detail in Extract.
- Generate PDF reuses fresh stages and chart families. plotting/reuse.py tracks workbook, options and file signatures. Missing or edited assets invalidate their family. Plots only and Full Pipeline rebuild all charts. Plot and VSWR share a manifest lock. Technical data is optional. Automatic and explicitly empty radiation selections differ. One-sided frequency limits work independently and preserve hidden selections.
- far_field.py shares a content-validated cache across Beam, ADF, Compliance and Extract, preserving CST row order. Extract prefers a fresh Beam workbook. Studio runs ADF independently after PDF under the literal radiaiton pattern files/adf/ path. The Beam CLI still includes ADF unless --skip-adf is set. Two older tests in test_studio_pipeline.py still expect Beam to own ADF.
- Standalone NetSim accepts individually queued FFS files only. It maps x′ = +Z, y′ = +Y, z′ = −X and exports extensionless JSON on a 361 × 181 grid with stable UUIDs. Beam keeps native orientation. netsim_boresight.py uses −3/−6 dB centers and adaptive tolerances. Aligned and Review export without recentering. Misaligned skips the file.
- A missing downward crossing gives N/A for that threshold. PDF overflow stops publication and preserves the previous file. Use the pinned renderer in tests/fixtures/datasheet_pages/ for approved page comparisons. Only refresh baselines for approved visual changes.

## Standalone SH comparisons

For SH20WB, SH30WB, SH60WB and SH90WB use separate H and V plots over 4.9–7.2 GHz with model-only legends and Studio Pine, Coral, Amber and Sky in that order. Use max_gain_dBi at φ = 0° and beamwidth_6dB_2sided_deg at φ = 0° (solid azimuth) and 90° (dashed elevation). Only SH-WB-Beamwidth-adjusted.svg lowers SH30WB H azimuth by 3° at 6.9, 7.0 and 7.1 GHz. Keep original values in all other exports. Comparison SVGs and workbooks stay outside Git.
