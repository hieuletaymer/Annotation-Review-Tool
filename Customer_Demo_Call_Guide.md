# Annotation Review — Initial Customer Demo Guide

## Short overview

Annotation Review is an offline desktop application for reviewing borderline
inspection detections before production. It opens the inspection machine's
export without modifying it, presents the relevant camera evidence, and lets a
reviewer confirm or correct each detected box using customer-friendly labels.

The application focuses the reviewer on cases that were not confidently
auto-passed or auto-failed. Work is arranged from highest to lowest review
priority. The reviewer can filter by status or actual defect type, inspect all
five camera views, compare possible views of the same issue, zoom and pan, hide
overlays, and save a decision automatically. Review results are written to a
separate annotation folder for Taymer to cross-reference and later transform
into model-training data.

## What this demo contains

- 12 authentic review candidates copied from machine output without changing
  their inspection values.
- Exposed braid, exposed collar, exposed marker band, and FM examples.
- Examples across all four review-priority tiers.
- Seven captures with complete camera 1–5 images.
- Three stitched FM overlays.
- Two three-view groups that demonstrate **Possible same issue** comparison.
- No saved reviews initially, so the first customer decision is easy to show.

Demo folder to open:

```text
Customer_Demo_Inspection_Data
```

## Recommended 8–10 minute demonstration

### 1. Set the purpose — 1 minute

Say:

> This tool is for the small group of inspection results that need human
> judgment. It keeps the original machine output read-only and records the
> customer's decision separately, so Taymer can improve future models without
> changing production evidence.

Avoid discussing model scores unless the mentor or customer specifically asks.

### 2. Open the demo — 1 minute

1. Start Annotation Review.
2. Select **Open inspection data**.
3. Choose the `Customer_Demo_Inspection_Data` folder itself—not one of its run
   subfolders.
4. Point out that **Priority** is the default and the queue is split into four
   simple review tiers.

### 3. Demonstrate a multi-camera severity review — 3 minutes

1. In **Defect type**, choose **Exposed braid**.
2. Select **Capture 46, CAM 1** in `Demo Part A / Run 01`.
3. Show the five synchronized camera panels.
4. Point out the three entries under **Possible same issue** and click between
   them to compare nearby captures while keeping the selected entry visible.
5. Scroll over an image to zoom and drag to pan.
6. Hold **H** to temporarily hide the bounding boxes and view the original
   image; release **H** to restore them.
7. Choose a severity from 1–5. Explain that the decision saves immediately and
   the application stays on the same detection for visual confirmation.

### 4. Demonstrate FM review — 2 minutes

1. Choose **FM** in **Defect type**.
2. Select any FM capture, such as **Capture 19, CAM 3**.
3. Point out that FM uses the stitched inspection image.
4. Show the direct FM choices: **Hair**, **Other FM**, **Uncertain**, and
   **Not FM**.
5. Select one choice and note the automatic save/highlight.

### 5. Demonstrate filtering and handoff — 2 minutes

1. Select **Clear** to return to the complete Priority queue.
2. Under **Show**, select **Annotated** to display completed customer work.
3. Use the up/down arrow keys to move through the queue.
4. Select **Open saved reviews folder**.
5. Explain that `reviewed_manifest.csv` is the convenient Taymer handoff: it
   combines the original detection/image references with the latest customer
   review fields. The original inspection folder remains unchanged.

## Questions to ask the customer

- Are the four priority descriptions understandable without exposing model
  scores?
- Are the severity levels clear for braid, collar, marker band, and scratch?
- Are Hair, Other FM, Uncertain, and Not FM sufficient for FM review?
- Do the five-camera layout and stitched FM view provide enough context?
- Are the keyboard and mouse controls comfortable for a normal review shift?
- Who should be recorded as the reviewer, and where should completed review
  folders be transferred to Taymer?

## Before the call

- Use the current source version through `run_app.bat`, or rebuild the EXE if
  the customer will be shown the packaged application. An older EXE will not
  include the latest defect-type dropdown behavior.
- Close any other Annotation Review instance.
- Open the demo once and confirm the images load locally before screen sharing.
- Keep Windows File Explorer ready at the demo folder and use a readable screen
  scale.
- Do not turn on the hidden developer-score view during the normal customer
  walkthrough.

## Resetting the demo after practice

Reviews are saved beside the demo source in:

```text
Customer_Demo_Inspection_Data_annotations
```

To return to a clean demonstration, close the application and rename that
annotation folder to something such as
`Customer_Demo_Inspection_Data_annotations_previous`. Reopening the source demo
folder will create a new clean annotation project. Renaming preserves the
practice decisions for reference.

