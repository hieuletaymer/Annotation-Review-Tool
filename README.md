# Annotation Review

Offline desktop application for customer review of five-camera inspection
detections. It reads the machine export without changing it and saves customer
classifications in a separate annotation project. A compact white-and-orange
Taymer brand mark appears at the far-left of the dark application header.

This customer-focused `0.4.7` copy keeps the original Annotation Review
workflow and adapts a small set of useful ideas from Taymer's engineering
labeling tools. Model checkpoints, inference settings, training controls, and
other engineering-only options remain outside the customer interface.

## Current workflow

1. Import the parent machine-export folder, such as `FAT_samples`.
2. The **Review Queue** contains only customer-review candidates. The app
   excludes pass risk below `0.20`, direct clear-fail above `0.80`, automatic
   pass/fail records, and every boundary-gated record. Filters can narrow this
   safe queue to unannotated, annotated, or uncertain/follow-up items.
3. The queue is divided into four hidden-score priority tiers. Tier 1 contains
   pass risk from `0.20` to below `0.40`; Tier 2 contains `0.40` to below
   `0.80`; Tier 3 contains pass risk at or above `0.80` with clear fail below
   `0.10`; and Tier 4 contains the remaining high-pass-risk review cases.
   Customers see simple tier descriptions, not model scores or classifier
   results.
   The **Defect type** dropdown defaults to **Priority**, which shows every
   defect in tier and pass-risk order. Choose an actual defect type, such as
   **Exposed braid** or **Marker band**, to show only that type while preserving
   priority order. Select **Clear** to return to all defects.
4. Select one detection. Exposed braid, collar, and marker-band tasks show the
   same trigger across camera 1 through camera 5.
   You can select from the queue or click a bounding box directly in any
   camera panel. Click the same location again to cycle overlapping boxes.
5. FM tasks use the machine export's saved `processed_image` stitched overlay.
   If it is unavailable, the app falls back to the five original cameras.
6. Use **Defect Focus** to compare the same vertical region on all five
   cameras, or switch to **Full Frame**.
7. Scroll the mouse wheel over any camera image to zoom all five views around
   the selected detection. While zoomed, click and drag any image to pan all
   five views together. Scrolling down zooms out. Selecting another detection
   with the queue, **Next**, **Previous**, or a box resets zoom and pan.
   Dragging uses a responsive preview and automatically restores full image
   quality when the mouse button is released.
8. Hold `H` to temporarily hide every bounding box and see the raw images. For
   FM, `H` switches from the stitched overlay—which has its overlay baked into
   the PNG—to the five clean original camera images.
9. FM choices are always visible: `1` **Hair**, `2` **Other FM**, `3`
   **Uncertain**, and `4` **Not FM**. Clicking a choice or pressing its key
   saves immediately.
10. For exposed braid/collar/marker band, the detected exposure category is
    selected automatically. The five visible severity buttons use keys `1`–`5`
    for clear pass, borderline pass, borderline / uncertain, borderline fail,
    and clear fail. Selecting severity saves immediately.
11. To change the category manually, use the visible buttons: `0` opens
    **Reselect classification**, a short list of **Exposed braid**, **Exposed
    collar**, and **Exposed marker band** so the reviewer can correct the
    system's exposure type when it picked the wrong one of those three (for
    example the system said braid but the physical defect is actually the
    collar). If the detected type is already correct, leave it alone and go
    straight to severity. `6` selects **Scratch**, `7` selects **Embedded FM**,
    `8` selects **External FM**, and `9` selects **Other**. A reselected
    exposure type and Scratch both wait for a severity choice; Embedded/
    External FM save immediately. Other requires a comment and can be saved
    with `Ctrl+Enter` or **Save comment / update**.
12. Automatic saving never advances to another image. The current detection
    stays selected so the reviewer can verify or revise it before using the
     larger **Previous** and **Next** controls centered below CAM 3. The manual
     save button remains fixed at the bottom of the review panel for comment
     edits. At smaller window heights, the controls above it scroll vertically.
    The `Up` and `Down` arrow keys navigate the queue even when an image or
    classification button has focus. Text-entry fields retain their normal
    arrow-key behavior.
13. **Possible same issue** identifies nearby eligible detections that may show
    the same physical location in overlapping captures. The full matching group
    stays visible, with the currently open detection highlighted. By default,
    one classification, severity, and comment is applied to every matching view
    in the same run/part. Clear **Apply classification and comment to all matching
    views** to make a single-view correction. Every affected detection keeps its
    own annotation row, revision history, and direct/carried-over source record.
14. Only one Annotation Review instance can run in a Windows session. Opening
    it again displays a message, restores the existing window when possible,
    and closes the duplicate before it can write annotation data.
15. **Create ZIP** confirms that the sibling annotation folder belongs to the
    currently open original batch and refreshes the reviewed manifest. Choose
    **Yes** to include the original batch and annotation folder as two sibling
    folders, or **No** to include only the annotation folder when the next
    reviewer already has the exact original batch. The app asks for
    confirmation before exporting an unfinished review.

The customer panel shows only the review task, instructions, customer choices,
comments, and saved status. Classifier results, pass-risk values, clear-fail
values, automatic decisions, confidence, bounding-box coordinates, and tile
information are not shown.

For developer cross-checking, `Ctrl+Shift+D` toggles a hidden score view that
shows only the current detection's pass risk and clear-fail score directly
beside its selected bounding-box class label. A visible `DEV SCORES ON`
indicator appears while enabled. Developer scores always start hidden when the
application launches and are never shown by default to the customer.

Overlay colors:

- Cyan outer outline: selected detection; the inner box keeps its decision color
- Yellow: awaiting customer review
- Red/green/yellow: saved customer result
- Dashed outline: customer-reviewed classification

## Install and run

Python 3.11 or newer is recommended.

```powershell
python -m pip install -r requirements.txt
python main.py
```

To open the included sample immediately:

```powershell
python main.py FAT_samples
```

On Windows, `run_app.bat` can also be double-clicked.

## Resume after closing

When the app closes normally, it remembers the current machine-export folder,
queue filter, view mode, and selected detection. The next launch automatically
reopens that folder and returns to the same review position.

This setting does not modify the machine export or annotation files. In the
packaged Windows release it is stored next to the EXE at:

```text
<folder-containing-the-EXE>\session.json
```

The session is tied to the PC that created it. If the application folder is
copied to another PC, the copied session is ignored and the app starts with no
inspection data loaded. The EXE folder must be writable for resume to work.

## Customer Windows release

The customer can run the versioned file in `dist` directly:

```text
AnnotationReview-0.4.7.exe
```

Python and Pillow are bundled into this single file, so the customer does not
need to install them. Double-click the EXE, choose **Open inspection data**,
and select the parent machine-output folder. The first launch can take a few
seconds while Windows extracts the bundled application.

The release EXE can be copied anywhere. Review results still save beside the
selected source export in its separate `<source-name>_annotations` folder.

## Security and privacy

- The customer application is offline. It has no network client, telemetry,
  cloud upload, automatic updater, browser integration, or remote service.
- It does not request administrator access. Inspection images and annotations
  remain on the local computer or customer-managed storage selected by the
  user.
- Machine-export images must be PNG files inside their owning run folder.
  Absolute paths, `..` traversal, links outside the run, and renamed non-PNG
  files are rejected.
- The source machine export is read-only. The app writes review files only to
  the separate sibling `<source-name>_annotations` folder and stores the
  machine-bound resume state in `session.json` next to the EXE.
- The Windows EXE is unsigned unless Taymer applies an Authenticode code-signing
  certificate. IT should obtain the SHA-256 checksum directly from Taymer and
  compare it before allowing the file.
- Only open inspection exports received through the approved Taymer/BSCI
  workflow. No desktop application should treat arbitrary third-party files as
  trusted input.

## Annotation files

For an imported folder named `FAT_samples`, review data is saved beside the
source in `FAT_samples_annotations`. The source export is never edited.

- `annotations.csv` contains the latest classification for each detection.
- `annotation_history.csv` is append-only and contains every saved revision.
- `reviewed_manifest.csv` merges every original `defects.csv` row with the
  latest customer review fields. It is refreshed after every saved decision
  and is intended as the convenient Taymer handoff file.
- `project.json` identifies the source folder and annotation schema.

The initial `annotations.csv` schema is:

```text
run_id
defect_id
original_kind
original_auto_decision
original_production_decision
customer_decision
customer_defect_type
customer_severity
reviewer
comment
review_method
carried_from_run_id
carried_from_defect_id
updated_at_utc
revision
```

The reviewed manifest is still independent of the final training pipeline.
Once that contract is known, an exporter can transform it without changing
the customer workflow or the source machine export.

## Tests

```powershell
python -m unittest discover -s tests -v
```

When the clean source copy does not contain `FAT_samples`, point the tests to
an existing sample without copying it into the project:

```powershell
$env:ANNOTATION_REVIEW_SAMPLE_ROOT = "C:\path\to\FAT_samples"
python -m unittest discover -s tests -v
```

Data-dependent tests are skipped when that optional sample is unavailable;
the packaged customer application does not require `FAT_samples`.

The tests validate the supplied machine export, five-camera raw-image
resolution, stitched FM selection and raw-camera fallback, visible customer
category/severity buttons, keyboard shortcuts, immediate saving,
threshold/boundary filtering, pass-risk tiers, eligible related-view grouping,
synchronized zoom and pan, navigation reset behavior, optional matching-view
carry-over with source provenance, exposure-type reselect classification,
annotation persistence, the merged reviewed manifest, and revision history.

## Updating and rebuilding the EXE

Every code change requires a new build; an existing EXE does not update itself.

1. Make and test the source-code changes.
2. Increase `__version__` in `guidezilla_annotator/__init__.py`, for example
   from `0.4.7` to `0.4.8`.
3. Double-click `build_exe.bat`.
4. After the tests and build finish, send the newly versioned EXE from `dist`
   to the customer.
5. The customer closes the old version and uses the new EXE. Their existing
   annotation CSV files are not contained in the EXE and are not replaced.

`build_exe.bat` installs the build requirements, runs the automated tests,
regenerates the Taymer icon from `TaymerLogo.jpg` when that source is present,
or reuses the prepared PNG/ICO assets when it is not, and builds the standalone
Windows release. The generated Windows file properties and the app title also
show the application version. PyInstaller works in a fresh Windows temporary
folder on every build so OneDrive cannot lock a previous intermediate folder.
Close the current release EXE before rebuilding that same version.
