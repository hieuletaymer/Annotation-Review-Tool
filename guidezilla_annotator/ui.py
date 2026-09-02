from __future__ import annotations

import csv
import math
import os
import sys
import tkinter as tk
import warnings
from functools import lru_cache
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from . import __version__
from .dataset import DatasetError, load_dataset
from .models import Dataset, DefectItem
from .related import RelatedDetectionIndex
from .return_package import (
    ReturnPackageError,
    create_return_package,
    validate_return_package,
)
from .session import DEFAULT_REVIEWER_NAME, SessionState, SessionStore
from .storage import Annotation, AnnotationStore


COLORS = {
    "window": "#11161d",
    "panel": "#18202a",
    "panel_alt": "#202a36",
    "border": "#344253",
    "text": "#edf3f8",
    "muted": "#93a4b5",
    "accent": "#22c1dc",
    "accent_dark": "#117f93",
    "system": "#f0a64a",
    "defect": "#ff5f6d",
    "not_defect": "#46d39a",
    "needs_review": "#f5d065",
    "selected": "#33ddff",
    "black": "#080b0f",
}

FILTERS = (
    "Review Queue",
    "Unannotated",
    "Annotated",
    "Uncertain / Follow-up",
)
DEFAULT_QUEUE_OPTION = "Priority"
SORT_OPTIONS = (DEFAULT_QUEUE_OPTION,)
DECISION_LABELS = {
    "defect": "Defect",
    "not_defect": "Pass / not a defect",
    "needs_taymer_review": "Uncertain / follow-up",
}

FM_CATEGORIES = ("hair", "other_fm", "uncertain", "not_fm")
EXPOSURE_KIND_ORDER = (
    "exposed_braid",
    "exposed_collar",
    "exposed_marker_band",
)
EXPOSURE_KINDS = set(EXPOSURE_KIND_ORDER)
EXPOSURE_RESELECT_KEY = "__reselect_exposure__"
SECONDARY_CATEGORIES = ("scratch", "embedded_fm", "external_fm", "other")
SEVERITY_CATEGORIES = {*EXPOSURE_KINDS, "scratch"}
SEVERITY_OPTIONS = (
    "1 — Clear pass",
    "2 — Borderline pass",
    "3 — Borderline / uncertain",
    "4 — Borderline fail",
    "5 — Clear fail",
)

CATEGORY_TITLES = {
    "fm": "FM",
    "hair": "Hair",
    "other_fm": "Other FM",
    "uncertain": "Uncertain",
    "not_fm": "Not FM",
    "exposed_braid": "Exposed braid",
    "exposed_collar": "Exposed collar",
    "exposed_marker_band": "Exposed marker band",
    "scratch": "Scratch",
    "embedded_fm": "Embedded FM",
    "external_fm": "External FM",
    "other": "Other",
}

PASS_RISK_MIN = 0.20
DIRECT_CLEAR_FAIL_MAX = 0.80
MODEL_DISAGREEMENT_CLEAR_FAIL_MAX = 0.10

MIN_ZOOM = 1.0
MAX_ZOOM = 6.0
ZOOM_STEP = 1.25
PAN_RENDER_DELAY_MS = 16
STANDARD_RENDER_DELAY_MS = 30

# Previous/Next button size settings. Change these values to resize them.
NAV_BUTTON_WIDTH = 16  # Approximate width in text characters.
NAV_BUTTON_HORIZONTAL_PADDING = 22
NAV_BUTTON_VERTICAL_PADDING = 10
NAV_BUTTON_FONT_SIZE = 13

# In-app Taymer logo size settings. Aspect ratio is always preserved.
APP_LOGO_MAX_WIDTH = 150
APP_LOGO_MAX_HEIGHT = 38

# Detection queue density settings. Smaller values show more queue content.
QUEUE_TREE_INDENT = 10  # Horizontal pixels added for each hierarchy level.
QUEUE_TREE_ROW_HEIGHT = 23
QUEUE_TREE_HEADING_PADDING = 4
QUEUE_CAMERA_COLUMN_WIDTH = 32
QUEUE_STATUS_COLUMN_WIDTH = 82


def system_box_color(item: DefectItem) -> str:
    """Match the color convention used on the inspection machine."""
    auto_color = {
        "auto_fail": COLORS["defect"],
        "review": COLORS["needs_review"],
        "auto_pass": COLORS["not_defect"],
    }.get(item.auto_decision)
    if auto_color:
        return auto_color
    return {
        "fail": COLORS["defect"],
        "review": COLORS["needs_review"],
        "pass": COLORS["not_defect"],
    }.get(item.production_decision, COLORS["system"])


def _numeric_score(value: str, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def is_customer_review_candidate(item: DefectItem) -> bool:
    """Keep only detections that need a customer judgment."""
    pass_risk = _numeric_score(item.pass_risk, float("nan"))
    clear_fail = _numeric_score(item.direct_clear_fail, float("nan"))
    if not math.isfinite(pass_risk) or not math.isfinite(clear_fail):
        return False
    if pass_risk < PASS_RISK_MIN or clear_fail > DIRECT_CLEAR_FAIL_MAX:
        return False
    if item.boundary_gate_status.strip().lower() not in {"", "none"}:
        return False
    if item.auto_decision.strip().lower() in {
        "auto_pass",
        "auto_fail",
        "boundary_gated",
        "skipped",
    }:
        return False
    return item.production_decision.strip().lower() not in {"pass", "fail"}


def review_tier(item: DefectItem) -> int:
    """Group review items by borderline and model-disagreement behavior."""
    risk = _numeric_score(item.pass_risk, float("inf"))
    clear_fail = _numeric_score(item.direct_clear_fail, float("inf"))
    if risk < 0.40:
        return 1
    if risk < 0.80:
        return 2
    if clear_fail < MODEL_DISAGREEMENT_CLEAR_FAIL_MAX:
        return 3
    return 4


def review_tier_label(tier: int) -> str:
    return {
        1: "Tier 1 — Highest priority",
        2: "Tier 2 — General uncertainty",
        3: "Tier 3 — Needs attention",
        4: "Tier 4 — Likely fail review",
    }.get(tier, f"Tier {tier}")


def category_options(item: DefectItem) -> tuple[str, ...]:
    if item.kind == "fm":
        return FM_CATEGORIES
    if item.kind in EXPOSURE_KINDS:
        ordered_exposures = (
            item.kind,
            *(kind for kind in EXPOSURE_KIND_ORDER if kind != item.kind),
        )
        return tuple(dict.fromkeys((*ordered_exposures, *SECONDARY_CATEGORIES)))
    primary = item.kind if item.kind else "other"
    return tuple(dict.fromkeys((primary, *SECONDARY_CATEGORIES)))


def category_title(category: str) -> str:
    return CATEGORY_TITLES.get(category, _friendly(category))


def category_value(title: str) -> str:
    normalized = title.strip()
    for value, display in CATEGORY_TITLES.items():
        if normalized.casefold() == display.casefold():
            return value
    return normalized.lower().replace(" ", "_")


def queue_type_options(items: list[DefectItem]) -> tuple[str, ...]:
    """Return the priority default followed by reviewable machine defect types."""
    titles = {
        category_title(item.kind)
        for item in items
        if is_customer_review_candidate(item)
    }
    return (DEFAULT_QUEUE_OPTION, *sorted(titles, key=str.casefold))


def category_requires_severity(category: str) -> bool:
    return category in SEVERITY_CATEGORIES


def customer_decision_for(category: str, severity: str = "") -> str:
    """Map customer-friendly labels onto the legacy decision field."""
    if category == "not_fm":
        return "not_defect"
    if category == "uncertain":
        return "needs_taymer_review"
    if category_requires_severity(category):
        try:
            level = int(severity)
        except (TypeError, ValueError):
            return ""
        if level <= 2:
            return "not_defect"
        if level == 3:
            return "needs_taymer_review"
    return "defect"


def sort_queue_items(
    items: list[DefectItem],
) -> list[DefectItem]:
    """Order a queue from highest-priority to lowest-priority review work."""
    ordered = list(items)
    ordered.sort(
        key=lambda item: (
            review_tier(item),
            _numeric_score(item.pass_risk, float("inf")),
            _numeric_score(item.direct_clear_fail, float("inf")),
            item.run_key,
            item.defect_id,
        )
    )
    return ordered


HitRegion = tuple[float, float, float, float, DefectItem]


def hit_test_boxes(
    regions: list[HitRegion],
    x: float,
    y: float,
    current_key: tuple[str, str] | None,
) -> tuple[DefectItem | None, int]:
    """Select the smallest hit, cycling when boxes overlap."""
    matches = [
        region
        for region in regions
        if region[0] <= x <= region[2] and region[1] <= y <= region[3]
    ]
    matches.sort(
        key=lambda region: (
            max(region[2] - region[0], 1) * max(region[3] - region[1], 1),
            region[4].defect_id,
        )
    )
    if not matches:
        return None, 0
    items = [region[4] for region in matches]
    if current_key:
        for index, item in enumerate(items):
            if item.key == current_key:
                return items[(index + 1) % len(items)], len(items)
    return items[0], len(items)


def choose_label_position(
    box: tuple[float, float, float, float],
    label_size: tuple[float, float],
    canvas_size: tuple[float, float],
    gap: float = 4,
    margin: float = 2,
) -> tuple[float, float]:
    """Place a label outside its box while keeping it on the canvas."""
    x1, y1, x2, y2 = box
    label_width, label_height = label_size
    canvas_width, canvas_height = canvas_size
    max_x = max(margin, canvas_width - label_width - margin)
    max_y = max(margin, canvas_height - label_height - margin)

    aligned_x = min(max(x1, margin), max_x)
    above_y = y1 - gap - label_height
    if above_y >= margin:
        return aligned_x, above_y

    below_y = y2 + gap
    if below_y <= max_y:
        return aligned_x, below_y

    aligned_y = min(max(y1, margin), max_y)
    right_x = x2 + gap
    if right_x <= max_x:
        return right_x, aligned_y

    left_x = x1 - gap - label_width
    if left_x >= margin:
        return left_x, aligned_y

    # Extremely large boxes may leave no fully external location. Use the
    # nearest canvas edge as a last resort while keeping the tag readable.
    distances = {
        "top": y1,
        "bottom": canvas_height - y2,
        "left": x1,
        "right": canvas_width - x2,
    }
    side = max(distances, key=distances.get)
    if side == "bottom":
        return aligned_x, max_y
    if side == "left":
        return margin, aligned_y
    if side == "right":
        return max_x, aligned_y
    return aligned_x, margin


def expand_selection_box(
    box: tuple[float, float, float, float],
    canvas_size: tuple[float, float],
    gap: float = 5,
    margin: float = 1,
) -> tuple[float, float, float, float]:
    """Create a clamped outer selection ring around a semantic box."""
    x1, y1, x2, y2 = box
    canvas_width, canvas_height = canvas_size
    return (
        max(margin, x1 - gap),
        max(margin, y1 - gap),
        min(canvas_width - margin, x2 + gap),
        min(canvas_height - margin, y2 + gap),
    )


def adjusted_zoom_factor(current: float, direction: int) -> float:
    """Return the next clamped zoom factor for a mouse-wheel direction."""
    if direction > 0:
        updated = current * ZOOM_STEP
    elif direction < 0:
        updated = current / ZOOM_STEP
    else:
        updated = current
    return round(min(MAX_ZOOM, max(MIN_ZOOM, updated)), 4)


def zoom_crop(
    base_crop: tuple[int, int, int, int],
    image_size: tuple[int, int],
    center: tuple[float, float],
    zoom_factor: float,
) -> tuple[int, int, int, int]:
    """Shrink a crop around a point while keeping it inside its base crop."""
    image_width, image_height = image_size
    base_x1, base_y1, base_x2, base_y2 = base_crop
    base_x1 = max(0, min(image_width, base_x1))
    base_y1 = max(0, min(image_height, base_y1))
    base_x2 = max(base_x1 + 1, min(image_width, base_x2))
    base_y2 = max(base_y1 + 1, min(image_height, base_y2))
    factor = max(MIN_ZOOM, zoom_factor)
    if factor <= MIN_ZOOM:
        return base_x1, base_y1, base_x2, base_y2

    base_width = base_x2 - base_x1
    base_height = base_y2 - base_y1
    crop_width = max(1, round(base_width / factor))
    crop_height = max(1, round(base_height / factor))
    center_x = min(max(center[0], base_x1), base_x2)
    center_y = min(max(center[1], base_y1), base_y2)
    left = round(center_x - crop_width / 2)
    top = round(center_y - crop_height / 2)
    left = max(base_x1, min(left, base_x2 - crop_width))
    top = max(base_y1, min(top, base_y2 - crop_height))
    return left, top, left + crop_width, top + crop_height


def clamp_pan_fraction(
    fraction: tuple[float, float],
    zoom_factor: float,
) -> tuple[float, float]:
    """Keep a normalized pan center inside the area reachable at this zoom."""
    factor = max(MIN_ZOOM, zoom_factor)
    half_visible = min(0.5, 1 / (2 * factor))
    minimum = half_visible
    maximum = 1 - half_visible
    return (
        round(min(maximum, max(minimum, fraction[0])), 6),
        round(min(maximum, max(minimum, fraction[1])), 6),
    )


def pan_fraction_after_drag(
    start_fraction: tuple[float, float],
    canvas_delta: tuple[float, float],
    rendered_scale: float,
    base_size: tuple[int, int],
    zoom_factor: float,
) -> tuple[float, float]:
    """Convert a canvas drag into a synchronized normalized pan center."""
    base_width, base_height = base_size
    if rendered_scale <= 0 or base_width <= 0 or base_height <= 0:
        return clamp_pan_fraction(start_fraction, zoom_factor)
    delta_x, delta_y = canvas_delta
    desired = (
        start_fraction[0] - delta_x / (rendered_scale * base_width),
        start_fraction[1] - delta_y / (rendered_scale * base_height),
    )
    return clamp_pan_fraction(desired, zoom_factor)


@lru_cache(maxsize=40)
def _load_image(path_text: str) -> Image.Image:
    with Path(path_text).open("rb") as handle:
        if handle.read(8) != b"\x89PNG\r\n\x1a\n":
            raise ValueError("Only PNG inspection images are supported")
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path_text) as source:
            if source.format != "PNG":
                raise ValueError("Only PNG inspection images are supported")
            return source.convert("RGB").copy()


def _friendly(value: str) -> str:
    return value.replace("_", " ").strip().title() if value else "—"


def _score_text(value: str) -> str:
    try:
        return f"{float(value):.6f}"
    except (TypeError, ValueError):
        return "—"


def _resource_path(relative_path: str) -> Path:
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))
    return bundle_root / relative_path


class AnnotatorApp:
    def __init__(
        self,
        root: tk.Tk,
        initial_folder: str | Path | None = None,
        session_store: SessionStore | None = None,
        resume_last_session: bool = True,
    ):
        self.root = root
        self.session_store = session_store or SessionStore()
        self.resume_last_session = resume_last_session
        self._restoring_session = False
        self.dataset: Dataset | None = None
        self.store: AnnotationStore | None = None
        self.related_index: RelatedDetectionIndex | None = None
        self.current_item: DefectItem | None = None
        self.filtered_items: list[DefectItem] = []
        self.related_items: list[DefectItem] = []
        self.tree_items: dict[str, DefectItem] = {}
        self.camera_cards: list[tk.Frame] = []
        self.camera_canvases: list[tk.Canvas] = []
        self.camera_headers: list[tk.Label] = []
        self.canvas_hit_regions: list[list[HitRegion]] = [
            [] for _ in range(5)
        ]
        self.camera_viewports: list[
            tuple[
                tuple[int, int, int, int],
                tuple[int, int, int, int],
                float,
            ]
            | None
        ] = [None for _ in range(5)]
        self.stitched_card: tk.Frame | None = None
        self.stitched_canvas: tk.Canvas | None = None
        self.stitched_header: tk.Label | None = None
        self.stitched_hit_regions: list[HitRegion] = []
        self.stitched_viewport: (
            tuple[
                tuple[int, int, int, int],
                tuple[int, int, int, int],
                float,
            ]
            | None
        ) = None
        self.viewer_mode = "raw"
        self.overlays_hidden = False
        self.zoom_factor = MIN_ZOOM
        self.pan_fraction: tuple[float, float] | None = None
        self.pan_drag_state: tuple[
            int,
            float,
            float,
            tuple[float, float],
            float,
            tuple[int, int],
        ] | None = None
        self.pan_dragged = False
        self.startup_job: str | None = None
        self.render_job: str | None = None
        self.search_job: str | None = None
        self.last_saved_key: tuple[str, str] | None = None
        self.queue_type_by_title: dict[str, str] = {}
        self.queue_sort_options = SORT_OPTIONS

        self.filter_var = tk.StringVar(value="Review Queue")
        self.queue_sort_var = tk.StringVar(value=DEFAULT_QUEUE_OPTION)
        self.search_var = tk.StringVar()
        self.view_var = tk.StringVar(value="Defect Focus")
        # Developer scores are deliberately hidden at every application start
        # and are never written to the customer session file.
        self.show_technical_var = tk.BooleanVar(value=False)
        self.reviewer_var = tk.StringVar(value=DEFAULT_REVIEWER_NAME)
        self.category_var = tk.StringVar()
        self.defect_type_var = self.category_var
        self.severity_var = tk.StringVar()
        self.severity_heading_var = tk.StringVar(
            value="Severity — choose 1–5"
        )
        self.selected_status_var = tk.StringVar(value="No item selected")
        self.dataset_var = tk.StringVar(value="No dataset loaded")
        self.queue_progress_var = tk.StringVar(value="0 / 0 reviewed")
        self.overlay_hint_var = tk.StringVar(value="Hold H to hide overlays")
        self.zoom_tip_var = tk.StringVar(
            value=(
                "Scroll to zoom • drag to pan when zoomed • selecting another "
                "detection resets the view"
            )
        )
        self.related_status_var = tk.StringVar(
            value="Select a detection to check related views"
        )
        self.apply_related_var = tk.BooleanVar(value=True)
        self.apply_related_text_var = tk.StringVar(
            value="Apply classification and comment to all matching views"
        )
        self.save_status_var = tk.StringVar(value="")

        self._configure_root()
        self._configure_styles()
        self._build_layout()
        self._bind_events()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

        previous_session = (
            self.session_store.load() if self.resume_last_session else None
        )
        if previous_session:
            self.reviewer_var.set(previous_session.reviewer_name)
        startup_folder = (
            Path(initial_folder)
            if initial_folder
            else (
                Path(previous_session.dataset_path)
                if previous_session
                else None
            )
        )
        restore_state = (
            previous_session
            if previous_session
            and startup_folder
            and self._session_matches_folder(previous_session, startup_folder)
            else None
        )
        if startup_folder and (initial_folder or startup_folder.is_dir()):
            if not initial_folder:
                self.save_status_var.set("Reopening the last review session…")
            self.startup_job = self.root.after(
                100,
                lambda folder=startup_folder, state=restore_state: (
                    self.open_dataset(folder, restore_state=state)
                ),
            )
        elif startup_folder and not initial_folder:
            self.dataset_var.set("Last machine-export folder is unavailable")
            self.save_status_var.set(str(startup_folder))

    def _configure_root(self) -> None:
        self.root.title(f"Annotation Review {__version__}")
        self.root.geometry("1600x940")
        self.root.minsize(1180, 720)
        self.root.configure(bg=COLORS["window"])
        try:
            self.root.state("zoomed")
        except tk.TclError:
            pass
        try:
            self._window_icon = tk.PhotoImage(
                file=_resource_path("assets/TaymerLogo.png")
            )
            self.root.iconphoto(True, self._window_icon)
        except (tk.TclError, OSError):
            self._window_icon = None

    def _configure_styles(self) -> None:
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(
            ".",
            background=COLORS["panel"],
            foreground=COLORS["text"],
            fieldbackground=COLORS["panel_alt"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["border"],
            darkcolor=COLORS["border"],
            font=("Segoe UI", 10),
        )
        style.configure("TFrame", background=COLORS["panel"])
        style.configure(
            "TLabel", background=COLORS["panel"], foreground=COLORS["text"]
        )
        style.configure(
            "Muted.TLabel",
            background=COLORS["panel"],
            foreground=COLORS["muted"],
        )
        style.configure(
            "Header.TLabel",
            background=COLORS["panel"],
            foreground=COLORS["text"],
            font=("Segoe UI Semibold", 12),
        )
        style.configure(
            "Title.TLabel",
            background=COLORS["window"],
            foreground=COLORS["text"],
            font=("Segoe UI Semibold", 17),
        )
        style.configure(
            "TButton",
            padding=(12, 7),
            background=COLORS["panel_alt"],
            foreground=COLORS["text"],
        )
        style.map(
            "TButton",
            background=[("active", COLORS["border"])],
            foreground=[("disabled", COLORS["muted"])],
        )
        style.configure(
            "Accent.TButton",
            background=COLORS["accent_dark"],
            foreground="#ffffff",
            font=("Segoe UI Semibold", 10),
        )
        style.map("Accent.TButton", background=[("active", COLORS["accent"])])
        style.configure(
            "Navigation.TButton",
            padding=(
                NAV_BUTTON_HORIZONTAL_PADDING,
                NAV_BUTTON_VERTICAL_PADDING,
            ),
            background=COLORS["panel_alt"],
            foreground=COLORS["text"],
            font=("Segoe UI Semibold", NAV_BUTTON_FONT_SIZE),
        )
        style.map(
            "Navigation.TButton",
            background=[("active", COLORS["accent_dark"])],
            foreground=[("active", "#ffffff")],
        )
        style.configure(
            "Treeview",
            background=COLORS["panel"],
            fieldbackground=COLORS["panel"],
            foreground=COLORS["text"],
            rowheight=QUEUE_TREE_ROW_HEIGHT,
            indent=QUEUE_TREE_INDENT,
            borderwidth=0,
        )
        style.map(
            "Treeview",
            background=[("selected", COLORS["accent_dark"])],
            foreground=[("selected", "#ffffff")],
        )
        style.configure(
            "Treeview.Heading",
            background=COLORS["panel_alt"],
            foreground=COLORS["muted"],
            font=("Segoe UI Semibold", 9),
            padding=QUEUE_TREE_HEADING_PADDING,
        )
        style.configure(
            "TCombobox",
            fieldbackground=COLORS["panel_alt"],
            background=COLORS["panel_alt"],
            foreground=COLORS["text"],
            arrowcolor=COLORS["text"],
            padding=5,
        )
        style.map(
            "TCombobox",
            fieldbackground=[("readonly", COLORS["panel_alt"])],
            foreground=[("readonly", COLORS["text"])],
            selectbackground=[("readonly", COLORS["panel_alt"])],
            selectforeground=[("readonly", COLORS["text"])],
        )
        style.configure(
            "TEntry",
            fieldbackground=COLORS["panel_alt"],
            foreground=COLORS["text"],
            insertcolor=COLORS["text"],
            padding=6,
        )

    def _build_layout(self) -> None:
        top = tk.Frame(
            self.root,
            bg=COLORS["window"],
            highlightbackground=COLORS["border"],
            highlightthickness=0,
            padx=16,
            pady=10,
        )
        top.pack(fill="x")
        self.header_logo_label: tk.Label | None = None
        try:
            with Image.open(
                _resource_path("assets/TaymerLogoInApp-header.png")
            ) as logo_source:
                header_logo = logo_source.convert("RGBA")
                header_logo.thumbnail(
                    (APP_LOGO_MAX_WIDTH, APP_LOGO_MAX_HEIGHT),
                    Image.Resampling.LANCZOS,
                )
                self._header_logo_image = ImageTk.PhotoImage(header_logo)
            self.header_logo_label = tk.Label(
                top,
                image=self._header_logo_image,
                bg=COLORS["window"],
                borderwidth=0,
                highlightthickness=0,
            )
            self.header_logo_label.pack(side="left", padx=(0, 12))
        except (OSError, tk.TclError):
            self._header_logo_image = None

        self.import_button = ttk.Button(
            top,
            text="Open inspection data",
            style="Accent.TButton",
            command=self.choose_dataset,
        )
        self.import_button.pack(side="left", padx=(18, 8))
        ttk.Button(
            top,
            text="Open saved reviews",
            command=self.open_annotations_folder,
        ).pack(side="left", padx=4)
        self.return_zip_button = ttk.Button(
            top,
            text="Create ZIP",
            command=self.create_return_zip,
        )
        self.return_zip_button.pack(side="left", padx=4)
        ttk.Label(
            top,
            textvariable=self.dataset_var,
            style="Muted.TLabel",
            background=COLORS["window"],
        ).pack(side="left", padx=16)
        hint = tk.Label(
            top,
            textvariable=self.overlay_hint_var,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            padx=12,
            pady=6,
            font=("Segoe UI Semibold", 10),
        )
        hint.pack(side="right")

        body = tk.PanedWindow(
            self.root,
            orient="horizontal",
            sashwidth=5,
            sashrelief="flat",
            bg=COLORS["window"],
            borderwidth=0,
        )
        body.pack(fill="both", expand=True, padx=10, pady=(0, 8))

        left = tk.Frame(
            body,
            bg=COLORS["panel"],
            width=350,
            padx=10,
            pady=10,
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        center = tk.Frame(
            body,
            bg=COLORS["window"],
            padx=8,
            pady=0,
        )
        right = tk.Frame(
            body,
            bg=COLORS["panel"],
            width=330,
            padx=13,
            pady=10,
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        body.add(left, minsize=285, width=360)
        body.add(center, minsize=580)
        body.add(right, minsize=300, width=340)

        self._build_queue(left)
        self._build_viewer(center)
        self._build_review_panel(right)

        status = tk.Frame(self.root, bg=COLORS["window"], padx=14, pady=4)
        status.pack(fill="x")
        tk.Label(
            status,
            textvariable=self.save_status_var,
            bg=COLORS["window"],
            fg=COLORS["muted"],
            anchor="w",
        ).pack(fill="x")

    def _build_queue(self, parent: tk.Frame) -> None:
        ttk.Label(parent, text="Review queue", style="Header.TLabel").pack(
            anchor="w"
        )
        ttk.Label(
            parent, textvariable=self.queue_progress_var, style="Muted.TLabel"
        ).pack(anchor="w", pady=(2, 9))
        ttk.Label(parent, text="Show", style="Muted.TLabel").pack(
            anchor="w", pady=(1, 3)
        )
        self.filter_combo = ttk.Combobox(
            parent,
            textvariable=self.filter_var,
            values=FILTERS,
            state="readonly",
        )
        self.filter_combo.pack(fill="x", pady=(0, 7))
        ttk.Label(parent, text="Defect type", style="Muted.TLabel").pack(
            anchor="w", pady=(1, 3)
        )
        sort_controls = tk.Frame(parent, bg=COLORS["panel"])
        sort_controls.pack(fill="x", pady=(0, 7))
        self.queue_sort_combo = ttk.Combobox(
            sort_controls,
            textvariable=self.queue_sort_var,
            values=self.queue_sort_options,
            state="readonly",
        )
        self.queue_sort_combo.pack(side="left", fill="x", expand=True)
        self.clear_sort_button = ttk.Button(
            sort_controls,
            text="Clear",
            command=self._clear_queue_sort,
            width=7,
            state="disabled",
        )
        self.clear_sort_button.pack(side="left", padx=(6, 0))
        ttk.Label(parent, text="Search queue", style="Muted.TLabel").pack(
            anchor="w", pady=(1, 3)
        )
        ttk.Entry(parent, textvariable=self.search_var).pack(
            fill="x", pady=(0, 9)
        )

        tree_frame = tk.Frame(parent, bg=COLORS["panel"])
        tree_frame.pack(fill="both", expand=True)
        self.queue_tree = ttk.Treeview(
            tree_frame,
            columns=("cam", "decision"),
            selectmode="browse",
        )
        self.queue_tree.heading("#0", text="Inspection / issue")
        self.queue_tree.heading("cam", text="Cam")
        self.queue_tree.heading("decision", text="Status")
        self.queue_tree.column("#0", width=195, minwidth=140, stretch=True)
        self.queue_tree.column(
            "cam",
            width=QUEUE_CAMERA_COLUMN_WIDTH,
            minwidth=QUEUE_CAMERA_COLUMN_WIDTH,
            anchor="center",
        )
        self.queue_tree.column(
            "decision",
            width=QUEUE_STATUS_COLUMN_WIDTH,
            minwidth=68,
            anchor="center",
        )
        scrollbar = ttk.Scrollbar(
            tree_frame, orient="vertical", command=self.queue_tree.yview
        )
        self.queue_tree.configure(yscrollcommand=scrollbar.set)
        self.queue_tree.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_viewer(self, parent: tk.Frame) -> None:
        viewer_header = tk.Frame(parent, bg=COLORS["window"])
        viewer_header.pack(fill="x", pady=(0, 8))
        tk.Label(
            viewer_header,
            textvariable=self.selected_status_var,
            bg=COLORS["window"],
            fg=COLORS["text"],
            font=("Segoe UI Semibold", 12),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)
        ttk.Combobox(
            viewer_header,
            textvariable=self.view_var,
            values=("Defect Focus", "Full Frame"),
            state="readonly",
            width=14,
        ).pack(side="right")

        panels = tk.Frame(parent, bg=COLORS["window"])
        panels.pack(fill="both", expand=True)
        for column in range(5):
            panels.grid_columnconfigure(column, weight=1, uniform="camera")
        panels.grid_rowconfigure(0, weight=1)

        for camera in range(1, 6):
            card = tk.Frame(
                panels,
                bg=COLORS["panel"],
                highlightbackground=COLORS["border"],
                highlightthickness=1,
            )
            card.grid(
                row=0,
                column=camera - 1,
                sticky="nsew",
                padx=(0 if camera == 1 else 3, 0 if camera == 5 else 3),
            )
            header = tk.Label(
                card,
                text=f"CAM {camera}",
                bg=COLORS["panel_alt"],
                fg=COLORS["muted"],
                pady=7,
                font=("Segoe UI Semibold", 10),
            )
            header.pack(fill="x")
            canvas = tk.Canvas(
                card,
                bg=COLORS["black"],
                highlightthickness=0,
                borderwidth=0,
            )
            canvas.pack(fill="both", expand=True)
            self.camera_cards.append(card)
            self.camera_headers.append(header)
            self.camera_canvases.append(canvas)

        self.stitched_card = tk.Frame(
            panels,
            bg=COLORS["panel"],
            highlightbackground=COLORS["border"],
            highlightthickness=1,
        )
        self.stitched_card.grid(
            row=0,
            column=0,
            columnspan=5,
            sticky="nsew",
        )
        self.stitched_header = tk.Label(
            self.stitched_card,
            text="STITCHED FM VIEW",
            bg=COLORS["panel_alt"],
            fg=COLORS["selected"],
            pady=7,
            font=("Segoe UI Semibold", 10),
        )
        self.stitched_header.pack(fill="x")
        self.stitched_canvas = tk.Canvas(
            self.stitched_card,
            bg=COLORS["black"],
            highlightthickness=0,
            borderwidth=0,
        )
        self.stitched_canvas.pack(fill="both", expand=True)
        self.stitched_card.grid_remove()

        self.navigation_row = tk.Frame(
            parent,
            bg=COLORS["window"],
            pady=7,
        )
        self.navigation_row.pack(fill="x")
        navigation_controls = tk.Frame(
            self.navigation_row,
            bg=COLORS["window"],
        )
        navigation_controls.pack(anchor="center")
        self.previous_button = ttk.Button(
            navigation_controls,
            text="←  Previous",
            command=lambda: self.navigate(-1),
            style="Navigation.TButton",
            width=NAV_BUTTON_WIDTH,
        )
        self.previous_button.pack(side="left", padx=(0, 6))
        self.next_button = ttk.Button(
            navigation_controls,
            text="Next  →",
            command=lambda: self.navigate(1),
            style="Navigation.TButton",
            width=NAV_BUTTON_WIDTH,
        )
        self.next_button.pack(side="left", padx=(6, 0))

        legend = tk.Frame(parent, bg=COLORS["window"], pady=7)
        legend.pack(fill="x")
        for color, text in (
            (COLORS["selected"], "Selected"),
            (COLORS["needs_review"], "Awaiting review"),
            (COLORS["accent"], "Customer reviewed"),
        ):
            tk.Label(
                legend,
                text=f"■ {text}",
                bg=COLORS["window"],
                fg=color,
                padx=5,
                font=("Segoe UI", 9),
            ).pack(side="left")
        tips = tk.Frame(legend, bg=COLORS["window"])
        tips.pack(side="right", padx=(10, 0))
        tk.Label(
            tips,
            text=(
                "Click a box to select • click again to cycle overlaps "
                "• ↑/↓ navigate queue"
            ),
            bg=COLORS["window"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
            anchor="e",
        ).pack(anchor="e")
        tk.Label(
            tips,
            textvariable=self.zoom_tip_var,
            bg=COLORS["window"],
            fg=COLORS["muted"],
            font=("Segoe UI", 9),
            anchor="e",
        ).pack(anchor="e")

    def _build_review_panel(self, parent: tk.Frame) -> None:
        self.review_footer = tk.Frame(parent, bg=COLORS["panel"])
        self.review_footer.pack(side="bottom", fill="x", pady=(8, 0))
        self.save_annotation_button_frame = tk.Frame(
            self.review_footer, bg=COLORS["panel"], padx=3, pady=3
        )
        self.save_annotation_button_frame.pack(fill="x", pady=1)
        self.save_annotation_button = tk.Button(
            self.save_annotation_button_frame,
            text="Save comment",
            command=self.save_annotation,
            bg=COLORS["accent_dark"],
            activebackground=COLORS["accent"],
            fg="#ffffff",
            activeforeground="#ffffff",
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            pady=8,
            font=("Segoe UI Semibold", 10),
        )
        self.save_annotation_button.pack(fill="x")

        review_scroll_shell = tk.Frame(parent, bg=COLORS["panel"])
        review_scroll_shell.pack(side="top", fill="both", expand=True)
        self.review_canvas = tk.Canvas(
            review_scroll_shell,
            bg=COLORS["panel"],
            borderwidth=0,
            highlightthickness=0,
        )
        self.review_scrollbar = ttk.Scrollbar(
            review_scroll_shell,
            orient="vertical",
            command=self.review_canvas.yview,
        )
        self.review_canvas.configure(
            yscrollcommand=self.review_scrollbar.set
        )
        self.review_scrollbar.pack(side="right", fill="y")
        self.review_canvas.pack(side="left", fill="both", expand=True)
        self.review_content = tk.Frame(
            self.review_canvas,
            bg=COLORS["panel"],
        )
        self.review_canvas_window = self.review_canvas.create_window(
            (0, 0),
            window=self.review_content,
            anchor="nw",
        )
        self.review_content.bind(
            "<Configure>", self._on_review_content_configure
        )
        self.review_canvas.bind(
            "<Configure>", self._on_review_canvas_configure
        )
        parent = self.review_content

        ttk.Label(parent, text="Your review", style="Header.TLabel").pack(
            anchor="w"
        )
        ttk.Label(parent, text="Reviewer", style="Muted.TLabel").pack(
            anchor="w", pady=(12, 3)
        )
        ttk.Entry(parent, textvariable=self.reviewer_var).pack(fill="x")

        self.detail_text = tk.Text(
            parent,
            height=6,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            padx=9,
            pady=8,
            wrap="word",
            font=("Segoe UI", 10),
            state="disabled",
        )
        self.detail_text.pack(fill="x", pady=(12, 10))

        ttk.Label(
            parent, text="Possible same issue", style="Header.TLabel"
        ).pack(anchor="w")
        ttk.Label(
            parent,
            textvariable=self.related_status_var,
            style="Muted.TLabel",
            wraplength=300,
        ).pack(anchor="w", pady=(2, 4))
        related_list_frame = tk.Frame(parent, bg=COLORS["panel"])
        related_list_frame.pack(fill="x", pady=(0, 4))
        self.related_list = tk.Listbox(
            related_list_frame,
            height=3,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            selectbackground=COLORS["accent_dark"],
            selectforeground="#ffffff",
            relief="flat",
            highlightthickness=0,
            font=("Segoe UI", 9),
            exportselection=False,
        )
        related_scrollbar = ttk.Scrollbar(
            related_list_frame,
            orient="vertical",
            command=self.related_list.yview,
        )
        self.related_list.configure(yscrollcommand=related_scrollbar.set)
        self.related_list.pack(side="left", fill="x", expand=True)
        related_scrollbar.pack(side="right", fill="y")
        self.apply_related_checkbox = ttk.Checkbutton(
            parent,
            textvariable=self.apply_related_text_var,
            variable=self.apply_related_var,
        )
        self.apply_related_checkbox.pack(anchor="w", pady=(0, 10))
        self.apply_related_checkbox.state(["disabled"])

        ttk.Label(parent, text="Classification", style="Muted.TLabel").pack(
            anchor="w", pady=(0, 3)
        )
        ttk.Label(
            parent,
            text="Click a choice or use its keyboard shortcut.",
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 5))
        self.category_choice_grid = tk.Frame(parent, bg=COLORS["panel"])
        self.category_choice_grid.pack(fill="x")
        for column in range(2):
            self.category_choice_grid.grid_columnconfigure(
                column, weight=1, uniform="category_choice"
            )
        self.category_buttons: dict[str, tk.Button] = {}
        self.category_button_frames: dict[str, tk.Frame] = {}

        self.severity_frame = tk.Frame(parent, bg=COLORS["panel"])
        self.severity_frame.pack(fill="x", pady=(10, 0))
        ttk.Label(
            self.severity_frame,
            textvariable=self.severity_heading_var,
            style="Muted.TLabel",
        ).pack(anchor="w", pady=(0, 3))
        self.severity_choice_grid = tk.Frame(
            self.severity_frame, bg=COLORS["panel"]
        )
        self.severity_choice_grid.pack(fill="x")
        for column in range(2):
            self.severity_choice_grid.grid_columnconfigure(
                column, weight=1, uniform="severity_choice"
            )
        self.severity_buttons: dict[str, tk.Button] = {}
        self.severity_button_frames: dict[str, tk.Frame] = {}
        for index, option in enumerate(SEVERITY_OPTIONS):
            severity = str(index + 1)
            frame = tk.Frame(
                self.severity_choice_grid,
                bg=COLORS["panel"],
                padx=2,
                pady=2,
            )
            frame.grid(
                row=index // 2,
                column=index % 2,
                sticky="nsew",
            )
            button = tk.Button(
                frame,
                text=option,
                command=lambda value=severity: self._choose_severity(value),
                bg=COLORS["panel_alt"],
                activebackground=COLORS["accent_dark"],
                fg=COLORS["text"],
                activeforeground="#ffffff",
                disabledforeground=COLORS["muted"],
                anchor="w",
                padx=8,
                pady=6,
                relief="flat",
                borderwidth=0,
                highlightthickness=0,
                font=("Segoe UI", 9),
            )
            button.pack(fill="both", expand=True)
            self.severity_buttons[severity] = button
            self.severity_button_frames[severity] = frame

        ttk.Label(parent, text="Optional comment", style="Muted.TLabel").pack(
            anchor="w", pady=(10, 3)
        )
        self.comment_text = tk.Text(
            parent,
            height=4,
            bg=COLORS["panel_alt"],
            fg=COLORS["text"],
            insertbackground=COLORS["text"],
            relief="flat",
            padx=7,
            pady=6,
            wrap="word",
            font=("Segoe UI", 10),
        )
        self.comment_text.pack(fill="x")
        self.comment_text.bind(
            "<Control-Return>",
            lambda _event: (self.save_annotation(), "break")[1],
        )
        self._bind_review_scroll_widgets(self.review_content)

    def _on_review_content_configure(self, _event: tk.Event) -> None:
        bounds = self.review_canvas.bbox("all")
        if bounds:
            self.review_canvas.configure(scrollregion=bounds)

    def _on_review_canvas_configure(self, event: tk.Event) -> None:
        self.review_canvas.itemconfigure(
            self.review_canvas_window,
            width=max(int(event.width), 1),
        )

    def _bind_review_scroll_widgets(self, widget: tk.Misc) -> None:
        if widget not in (
            self.comment_text,
            self.detail_text,
            self.related_list,
        ):
            widget.bind(
                "<MouseWheel>", self._on_review_mousewheel, add="+"
            )
            widget.bind("<Button-4>", self._on_review_mousewheel, add="+")
            widget.bind("<Button-5>", self._on_review_mousewheel, add="+")
        for child in widget.winfo_children():
            self._bind_review_scroll_widgets(child)

    def _on_review_mousewheel(self, event: tk.Event) -> str:
        if getattr(event, "num", None) == 4:
            units = -1
        elif getattr(event, "num", None) == 5:
            units = 1
        else:
            delta = int(getattr(event, "delta", 0))
            if not delta:
                return "break"
            units = -1 if delta > 0 else 1
        self.review_canvas.yview_scroll(units, "units")
        return "break"

    def _bind_events(self) -> None:
        self.filter_var.trace_add(
            "write",
            lambda *_: (
                None if self._restoring_session else self.refresh_queue()
            ),
        )
        self.queue_sort_var.trace_add(
            "write",
            self._on_queue_sort_changed,
        )
        self.search_var.trace_add("write", lambda *_: self._queue_search_refresh())
        self.view_var.trace_add(
            "write",
            lambda *_: (
                None if self._restoring_session else self.schedule_render()
            ),
        )
        self.queue_tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.queue_tree.bind(
            "<Up>",
            lambda event: self._on_queue_navigation_hotkey(event, -1),
        )
        self.queue_tree.bind(
            "<Down>",
            lambda event: self._on_queue_navigation_hotkey(event, 1),
        )
        self.related_list.bind(
            "<<ListboxSelect>>", self._on_related_detection_select
        )
        self.root.bind_all(
            "<KeyPress>", self._on_classification_hotkey, add="+"
        )
        self.root.bind_all(
            "<Up>",
            lambda event: self._on_queue_navigation_hotkey(event, -1),
            add="+",
        )
        self.root.bind_all(
            "<Down>",
            lambda event: self._on_queue_navigation_hotkey(event, 1),
            add="+",
        )
        self.root.bind_all("<KeyPress-h>", self._hide_overlays)
        self.root.bind_all("<KeyPress-H>", self._hide_overlays)
        self.root.bind_all("<KeyRelease-h>", self._show_overlays)
        self.root.bind_all("<KeyRelease-H>", self._show_overlays)
        self.root.bind_all(
            "<Control-Shift-KeyPress-D>",
            self._toggle_developer_scores,
            add="+",
        )
        for camera, canvas in enumerate(self.camera_canvases, start=1):
            canvas.bind("<Configure>", lambda _event: self.schedule_render())
            canvas.bind(
                "<Button-1>",
                lambda event, camera=camera: self._on_camera_button_press(
                    event, camera
                ),
            )
            canvas.bind(
                "<B1-Motion>",
                lambda event, camera=camera: self._on_camera_pan(event, camera),
            )
            canvas.bind(
                "<ButtonRelease-1>",
                lambda event, camera=camera: self._on_camera_button_release(
                    event, camera
                ),
            )
            canvas.bind(
                "<Motion>",
                lambda event, camera=camera: self._on_camera_motion(
                    event, camera
                ),
            )
            canvas.bind("<MouseWheel>", self._on_camera_mousewheel)
            canvas.bind("<Button-4>", self._on_camera_mousewheel)
            canvas.bind("<Button-5>", self._on_camera_mousewheel)
        if self.stitched_canvas is not None:
            canvas = self.stitched_canvas
            canvas.bind("<Configure>", lambda _event: self.schedule_render())
            canvas.bind(
                "<Button-1>",
                lambda event: self._on_camera_button_press(event, 0),
            )
            canvas.bind(
                "<B1-Motion>",
                lambda event: self._on_camera_pan(event, 0),
            )
            canvas.bind(
                "<ButtonRelease-1>",
                lambda event: self._on_camera_button_release(event, 0),
            )
            canvas.bind(
                "<Motion>",
                lambda event: self._on_camera_motion(event, 0),
            )
            canvas.bind("<MouseWheel>", self._on_camera_mousewheel)
            canvas.bind("<Button-4>", self._on_camera_mousewheel)
            canvas.bind("<Button-5>", self._on_camera_mousewheel)

    def choose_dataset(self) -> None:
        folder = filedialog.askdirectory(
            title="Select the inspection-data folder",
            mustexist=True,
        )
        if folder:
            self.open_dataset(folder)

    @staticmethod
    def _session_matches_folder(
        state: SessionState,
        folder: str | Path,
    ) -> bool:
        try:
            saved = os.path.normcase(str(Path(state.dataset_path).resolve()))
            requested = os.path.normcase(str(Path(folder).resolve()))
            return saved == requested
        except OSError:
            return False

    def open_dataset(
        self,
        folder: str | Path,
        restore_state: SessionState | None = None,
    ) -> None:
        self.startup_job = None
        self.save_status_var.set("Loading inspection data…")
        self.root.update_idletasks()
        try:
            dataset = load_dataset(folder)
            store = AnnotationStore(dataset.root)
            related_index = RelatedDetectionIndex.build(dataset)
        except (DatasetError, OSError, csv.Error) as exc:
            messagebox.showerror(
                "Could not open inspection data",
                str(exc),
                parent=self.root,
            )
            self.save_status_var.set("")
            return

        self.dataset = dataset
        self.store = store
        self.related_index = related_index
        self.current_item = None
        self._configure_queue_type_options(dataset.defects)
        if restore_state is None:
            candidate = self.session_store.load()
            if candidate and self._session_matches_folder(candidate, dataset.root):
                restore_state = candidate
        self._restoring_session = True
        try:
            self.queue_sort_var.set(DEFAULT_QUEUE_OPTION)
            if restore_state and restore_state.filter_name in FILTERS:
                self.filter_var.set(restore_state.filter_name)
            if restore_state:
                restored_sort = {
                    "Borderline priority": DEFAULT_QUEUE_OPTION,
                    "Unreviewed first": DEFAULT_QUEUE_OPTION,
                    "Defect type": DEFAULT_QUEUE_OPTION,
                }.get(restore_state.sort_name, restore_state.sort_name)
                if restored_sort in self.queue_sort_options:
                    self.queue_sort_var.set(restored_sort)
            if restore_state and restore_state.view_mode in (
                "Defect Focus",
                "Full Frame",
            ):
                self.view_var.set(restore_state.view_mode)
        finally:
            self._restoring_session = False
        eligible_count = sum(
            is_customer_review_candidate(item) for item in dataset.defects
        )
        self.dataset_var.set(
            f"{dataset.root.name}  •  {len(dataset.runs)} runs  •  "
            f"{eligible_count:,} items to review"
        )
        resume_key = restore_state.selected_key if restore_state else None
        self.refresh_queue(preserve_key=resume_key)
        resume_item = (
            dataset.defect_lookup.get(resume_key) if resume_key else None
        )
        if resume_item and is_customer_review_candidate(resume_item) and (
            not self.current_item or self.current_item.key != resume_item.key
        ):
            selected_rows = self.queue_tree.selection()
            if selected_rows:
                self.queue_tree.selection_remove(*selected_rows)
            self.select_item(resume_item)
        self.save_status_var.set("Ready • reviews save automatically")
        self._save_session()

    def _save_session(self) -> None:
        if not self.dataset:
            return
        selected_key = self.current_item.key if self.current_item else ("", "")
        state = SessionState(
            dataset_path=str(self.dataset.root),
            filter_name=self.filter_var.get(),
            sort_name=self.queue_sort_var.get(),
            view_mode=self.view_var.get(),
            run_key=selected_key[0],
            defect_id=selected_key[1],
            reviewer_name=(
                self.reviewer_var.get().strip() or DEFAULT_REVIEWER_NAME
            ),
        )
        try:
            self.session_store.save(state)
        except OSError:
            # Session resume is a convenience and should never block reviewing.
            pass

    def _on_close(self) -> None:
        self._save_session()
        for attribute in ("startup_job", "render_job", "search_job"):
            job = getattr(self, attribute)
            if job:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass
                setattr(self, attribute, None)
        self.root.destroy()

    def open_annotations_folder(self) -> None:
        if not self.store:
            messagebox.showinfo(
                "No inspection data",
                "Open inspection data first.",
                parent=self.root,
            )
            return
        try:
            os.startfile(self.store.project_dir)  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            messagebox.showinfo(
                "Saved reviews folder",
                str(self.store.project_dir),
                parent=self.root,
            )

    def create_return_zip(self) -> None:
        if not self.dataset or not self.store:
            messagebox.showinfo(
                "No inspection data",
                "Open the original inspection batch first.",
                parent=self.root,
            )
            return

        try:
            validate_return_package(self.dataset, self.store)
        except (ReturnPackageError, OSError, csv.Error) as exc:
            messagebox.showerror(
                "Could not create ZIP",
                str(exc),
                parent=self.root,
            )
            return

        eligible_items = [
            item
            for item in self.dataset.defects
            if is_customer_review_candidate(item)
        ]
        reviewed_count = sum(
            self.store.get(item) is not None for item in eligible_items
        )
        if reviewed_count < len(eligible_items):
            should_continue = messagebox.askyesno(
                "Review is not complete",
                f"{reviewed_count:,} of {len(eligible_items):,} review items "
                "are complete.\n\nCreate a partial return ZIP?",
                parent=self.root,
            )
            if not should_continue:
                return

        include_original = messagebox.askyesnocancel(
            "Include the original batch?",
            "Yes — include the original batch and its annotation folder as "
            "two sibling folders.\n\n"
            "No — include only the annotation folder.\n\n"
            "Cancel — do not create a ZIP.",
            parent=self.root,
        )
        if include_original is None:
            return

        self.save_status_var.set("Creating ZIP… do not close the application")
        self.root.update_idletasks()
        try:
            result = create_return_package(
                self.dataset,
                self.store,
                include_original=include_original,
            )
        except (ReturnPackageError, OSError, csv.Error) as exc:
            messagebox.showerror(
                "Could not create ZIP",
                str(exc),
                parent=self.root,
            )
            return

        self.save_status_var.set(f"ZIP created: {result.archive_path.name}")
        package_contents = (
            "the original batch and annotation folder"
            if result.includes_original
            else "the annotation folder only"
        )
        open_folder = messagebox.askyesno(
            "ZIP created",
            "The original batch and annotation folder matched successfully.\n\n"
            f"Created {result.archive_path.name} with "
            f"{result.reviewed_count:,} saved review(s). It contains "
            f"{package_contents}.\n\n"
            "Open the folder containing the ZIP?",
            parent=self.root,
        )
        if open_folder:
            try:
                os.startfile(result.archive_path.parent)  # type: ignore[attr-defined]
            except (AttributeError, OSError):
                messagebox.showinfo(
                    "Return ZIP location",
                    str(result.archive_path),
                    parent=self.root,
                )

    def _queue_search_refresh(self) -> None:
        if self.search_job:
            self.root.after_cancel(self.search_job)
        self.search_job = self.root.after(180, self.refresh_queue)

    def _configure_queue_type_options(self, items: list[DefectItem]) -> None:
        eligible_kinds = {
            item.kind for item in items if is_customer_review_candidate(item)
        }
        self.queue_type_by_title = {
            category_title(kind): kind
            for kind in sorted(
                eligible_kinds,
                key=lambda value: category_title(value).casefold(),
            )
        }
        self.queue_sort_options = queue_type_options(items)
        self.queue_sort_combo.configure(values=self.queue_sort_options)

    def _on_queue_sort_changed(self, *_args: object) -> None:
        is_default = self.queue_sort_var.get() == DEFAULT_QUEUE_OPTION
        self.clear_sort_button.configure(
            state="disabled" if is_default else "normal"
        )
        if not self._restoring_session:
            self.refresh_queue()

    def _clear_queue_sort(self) -> None:
        self.queue_sort_var.set(DEFAULT_QUEUE_OPTION)

    def _matches_filter(self, item: DefectItem, selected_filter: str) -> bool:
        assert self.store is not None
        if not is_customer_review_candidate(item):
            return False
        annotation = self.store.get(item)
        if selected_filter == "Review Queue":
            return True
        if selected_filter == "Annotated":
            return annotation is not None
        if selected_filter == "Unannotated":
            return annotation is None
        if selected_filter == "Uncertain / Follow-up":
            return bool(
                annotation
                and annotation.customer_decision == "needs_taymer_review"
            )
        return True

    def refresh_queue(
        self,
        preserve_key: tuple[str, str] | None = None,
        keep_current_if_filtered_out: bool = False,
    ) -> None:
        if not self.dataset or not self.store:
            return
        if preserve_key is None and self.current_item:
            preserve_key = self.current_item.key

        selected_filter = self.filter_var.get()
        selected_kind = self.queue_type_by_title.get(self.queue_sort_var.get())
        query = self.search_var.get().strip().lower()
        preserved_item = (
            self.dataset.defect_lookup.get(preserve_key)
            if preserve_key
            else None
        )
        self.filtered_items = [
            item
            for item in self.dataset.defects
            if self._matches_filter(item, selected_filter)
            and (selected_kind is None or item.kind == selected_kind)
            and (
                not query
                or query in item.defect_id.lower()
                or query in item.kind.lower()
                or query in item.display_run.lower()
            )
        ]
        self.filtered_items = sort_queue_items(self.filtered_items)
        annotated_count = sum(
            1 for item in self.filtered_items if self.store.get(item)
        )
        self.queue_progress_var.set(
            f"{annotated_count:,} / {len(self.filtered_items):,} reviewed"
        )

        self.queue_tree.delete(*self.queue_tree.get_children(""))
        self.tree_items.clear()
        tier_nodes: dict[tuple[object, ...], str] = {}
        run_nodes: dict[tuple[object, ...], str] = {}
        selected_iid: str | None = None
        tier_totals: dict[tuple[object, ...], int] = {}
        run_totals: dict[tuple[object, ...], int] = {}
        for item in self.filtered_items:
            tier = review_tier(item)
            tier_key = (tier,)
            tier_totals[tier_key] = tier_totals.get(tier_key, 0) + 1
            run_key = (*tier_key, item.run_key)
            run_totals[run_key] = run_totals.get(run_key, 0) + 1

        for index, item in enumerate(self.filtered_items):
            tier = review_tier(item)
            tier_key = (tier,)
            if tier_key not in tier_nodes:
                tier_iid = f"tier_{tier}"
                tier_nodes[tier_key] = tier_iid
                self.queue_tree.insert(
                    "",
                    "end",
                    iid=tier_iid,
                    text=review_tier_label(tier),
                    values=("", f"{tier_totals[tier_key]} items"),
                    open=True,
                )
            run_key = (*tier_key, item.run_key)
            if run_key not in run_nodes:
                run_iid = f"run_{len(run_nodes)}"
                run_nodes[run_key] = run_iid
                self.queue_tree.insert(
                    tier_nodes[tier_key],
                    "end",
                    iid=run_iid,
                    text=item.display_run,
                    values=("", run_totals[run_key]),
                    open=True,
                )
            annotation = self.store.get(item)
            status = "Reviewed" if annotation else "Unreviewed"
            category_text = (
                category_title(annotation.customer_defect_type)
                if annotation and annotation.customer_defect_type
                else _friendly(item.kind)
            )
            if annotation and annotation.customer_severity:
                category_text += f" • Severity {annotation.customer_severity}"
            iid = f"defect_{index}"
            self.tree_items[iid] = item
            self.queue_tree.insert(
                run_nodes[run_key],
                "end",
                iid=iid,
                text=category_text + f" • Capture {item.trigger_id}",
                values=(
                    item.camera,
                    status,
                ),
            )
            if item.key == preserve_key:
                selected_iid = iid

        if selected_iid:
            self.queue_tree.selection_set(selected_iid)
            self.queue_tree.see(selected_iid)
            self.select_item(self.tree_items[selected_iid])
        elif (
            keep_current_if_filtered_out
            and preserved_item
            and is_customer_review_candidate(preserved_item)
        ):
            self.queue_tree.selection_remove(*self.queue_tree.selection())
            self.select_item(preserved_item)
        elif self.filtered_items:
            first_iid = "defect_0"
            self.queue_tree.selection_set(first_iid)
            self.queue_tree.see(first_iid)
            self.select_item(self.tree_items[first_iid])
        else:
            self.current_item = None
            self._reset_zoom()
            self.selected_status_var.set("No detections match this filter")
            self._update_details()
            self.schedule_render()

    def _on_tree_select(self, _event: tk.Event | None = None) -> None:
        selected = self.queue_tree.selection()
        if not selected:
            return
        iid = selected[0]
        item = self.tree_items.get(iid)
        while not item:
            children = self.queue_tree.get_children(iid)
            if not children:
                return
            iid = children[0]
            item = self.tree_items.get(iid)
        if selected[0] != iid:
            self.queue_tree.selection_set(iid)
            self.queue_tree.see(iid)
            return
        self.select_item(item)

    def select_item(self, item: DefectItem) -> None:
        selection_changed = (
            self.current_item is None or self.current_item.key != item.key
        )
        self.current_item = item
        if selection_changed:
            self._reset_zoom()
        task_name = "Foreign material" if item.kind == "fm" else _friendly(item.kind)
        self.selected_status_var.set(
            f"{item.display_run}  •  Review task: {task_name}  •  "
            f"Capture {item.trigger_id}"
        )
        self._update_details()
        self.schedule_render()

    def _on_camera_click(self, event: tk.Event, camera: int) -> str | None:
        self.root.focus_set()
        current_key = self.current_item.key if self.current_item else None
        item, overlap_count = hit_test_boxes(
            self._hit_regions_for(camera),
            event.x,
            event.y,
            current_key,
        )
        if not item:
            return None

        self.select_item(item)
        matching_iid = next(
            (
                iid
                for iid, queue_item in self.tree_items.items()
                if queue_item.key == item.key
            ),
            None,
        )
        if matching_iid:
            self.queue_tree.selection_set(matching_iid)
            self.queue_tree.see(matching_iid)

        overlap_note = (
            f" • {overlap_count} overlapping boxes; click again to cycle"
            if overlap_count > 1
            else ""
        )
        filter_note = (
            ""
            if matching_iid
            else f" • outside {self.filter_var.get()} filter"
        )
        self.save_status_var.set(
            f"Selected {_friendly(item.kind)} from "
            f"{'the stitched view' if camera == 0 else f'CAM {camera}'}"
            f"{overlap_note}{filter_note}"
        )
        return "break"

    def _hit_regions_for(self, camera: int) -> list[HitRegion]:
        return (
            self.stitched_hit_regions
            if camera == 0
            else self.canvas_hit_regions[camera - 1]
        )

    def _viewport_for(
        self, camera: int
    ) -> tuple[
        tuple[int, int, int, int],
        tuple[int, int, int, int],
        float,
    ] | None:
        return (
            self.stitched_viewport
            if camera == 0
            else self.camera_viewports[camera - 1]
        )

    def _on_camera_motion(self, event: tk.Event, camera: int) -> None:
        if self.pan_drag_state and self.pan_drag_state[0] == camera:
            event.widget.configure(cursor="fleur")
            return
        regions = self._hit_regions_for(camera)
        over_box = any(
            x1 <= event.x <= x2 and y1 <= event.y <= y2
            for x1, y1, x2, y2, _item in regions
        )
        cursor = "hand2" if over_box else "fleur" if self.zoom_factor > 1 else ""
        event.widget.configure(cursor=cursor)

    def _on_camera_button_press(
        self, event: tk.Event, camera: int
    ) -> str | None:
        self.root.focus_set()
        self.pan_drag_state = None
        self.pan_dragged = False
        if self.zoom_factor <= MIN_ZOOM or not self.current_item:
            return None
        viewport = self._viewport_for(camera)
        if not viewport:
            return None
        base_crop, crop, scale = viewport
        base_width = base_crop[2] - base_crop[0]
        base_height = base_crop[3] - base_crop[1]
        if base_width <= 0 or base_height <= 0 or scale <= 0:
            return None
        crop_center = (
            (crop[0] + crop[2]) / 2,
            (crop[1] + crop[3]) / 2,
        )
        start_fraction = (
            (crop_center[0] - base_crop[0]) / base_width,
            (crop_center[1] - base_crop[1]) / base_height,
        )
        self.pan_drag_state = (
            camera,
            event.x,
            event.y,
            start_fraction,
            scale,
            (base_width, base_height),
        )
        event.widget.configure(cursor="fleur")
        return "break"

    def _on_camera_pan(self, event: tk.Event, camera: int) -> str | None:
        state = self.pan_drag_state
        if not state or state[0] != camera:
            return None
        _, start_x, start_y, start_fraction, scale, base_size = state
        delta = (event.x - start_x, event.y - start_y)
        if not self.pan_dragged and delta[0] ** 2 + delta[1] ** 2 < 16:
            return "break"
        self.pan_dragged = True
        self.pan_fraction = pan_fraction_after_drag(
            start_fraction,
            delta,
            scale,
            base_size,
            self.zoom_factor,
        )
        event.widget.configure(cursor="fleur")
        self.schedule_render()
        return "break"

    def _on_camera_button_release(
        self, event: tk.Event, camera: int
    ) -> str | None:
        was_dragged = bool(
            self.pan_drag_state
            and self.pan_drag_state[0] == camera
            and self.pan_dragged
        )
        self.pan_drag_state = None
        self.pan_dragged = False
        if was_dragged:
            # Replace the fast drag preview with a full-quality final frame.
            self.schedule_render()
            self.save_status_var.set(
                "Panned synchronized view • selecting another detection "
                "resets zoom and pan"
            )
            self._on_camera_motion(event, camera)
            return "break"
        return self._on_camera_click(event, camera)

    def _on_camera_mousewheel(self, event: tk.Event) -> str | None:
        if not self.current_item:
            return None
        delta = getattr(event, "delta", 0)
        button = getattr(event, "num", 0)
        direction = 1 if delta > 0 or button == 4 else -1
        if delta == 0 and button not in (4, 5):
            return None
        next_factor = adjusted_zoom_factor(self.zoom_factor, direction)
        if next_factor != self.zoom_factor:
            self.zoom_factor = next_factor
            if self.zoom_factor == MIN_ZOOM:
                self.pan_fraction = None
            elif self.pan_fraction is not None:
                self.pan_fraction = clamp_pan_fraction(
                    self.pan_fraction,
                    self.zoom_factor,
                )
            self._update_zoom_tip()
            self.schedule_render()
        event.widget.configure(
            cursor="fleur" if self.zoom_factor > MIN_ZOOM else ""
        )
        return "break"

    def _reset_zoom(self) -> None:
        self.zoom_factor = MIN_ZOOM
        self.pan_fraction = None
        self.pan_drag_state = None
        self.pan_dragged = False
        self._update_zoom_tip()

    def _update_zoom_tip(self) -> None:
        zoom_text = (
            ""
            if self.zoom_factor == MIN_ZOOM
            else f" • current zoom: {self.zoom_factor:.2f}×"
        )
        self.zoom_tip_var.set(
            "Scroll to zoom"
            f"{zoom_text} • drag to pan when zoomed • selecting another "
            "detection resets the view"
        )

    def _update_detail_text(self) -> None:
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.configure(height=6)
        item = self.current_item
        if not item or not self.store:
            self.detail_text.insert("1.0", "Select a detection from the queue.")
            self.detail_text.configure(state="disabled")
            return

        annotation = self.store.get(item)
        task_name = "Foreign material" if item.kind == "fm" else _friendly(item.kind)
        if item.kind == "fm":
            instructions = (
                "Review the stitched image, then choose Hair, Other FM, "
                "Uncertain, or Not FM using buttons 1–4. The choice saves "
                "automatically. Hold H to compare the five original cameras."
            )
        else:
            instructions = (
                "The detected issue is already selected. Press 1–5 to set "
                "severity and save immediately, or choose another visible "
                "category."
            )
        detail = f"Review task: {task_name}\n\n{instructions}"
        if annotation:
            saved_label = category_title(annotation.customer_defect_type)
            if annotation.customer_severity:
                saved_label += f" — Severity {annotation.customer_severity}"
            saved_source = (
                "\nApplied from a matching view"
                if annotation.review_method == "carried_over"
                else ""
            )
            detail += (
                f"\n\nSaved annotation: {saved_label}"
                f"\nRevision {annotation.revision}"
                f"{saved_source}"
            )
        self.detail_text.insert("1.0", detail)
        self.detail_text.configure(state="disabled")

    def _update_details(self) -> None:
        self._update_detail_text()
        self.comment_text.delete("1.0", "end")
        item = self.current_item
        if not item or not self.store:
            self.category_var.set("")
            self.severity_var.set("")
            self._rebuild_category_buttons(None)
            self._update_choice_button_states()
            self._update_save_button_highlight(None)
            self._refresh_related_detections()
            return

        annotation = self.store.get(item)
        self.category_var.set(
            annotation.customer_defect_type
            if annotation and annotation.customer_defect_type
            else ("" if item.kind == "fm" else item.kind)
        )
        severity = annotation.customer_severity if annotation else ""
        self.severity_var.set(severity)
        self._rebuild_category_buttons(item)
        self._update_choice_button_states()
        if annotation:
            self.comment_text.insert("1.0", annotation.comment)
        self._update_save_button_highlight(annotation)
        self._refresh_related_detections()

    @staticmethod
    def _category_shortcut(item: DefectItem, category: str) -> str:
        if item.kind == "fm":
            return {
                "hair": "1",
                "other_fm": "2",
                "uncertain": "3",
                "not_fm": "4",
            }.get(category, "")
        if category == item.kind:
            return "0"
        return {
            "scratch": "6",
            "embedded_fm": "7",
            "external_fm": "8",
            "other": "9",
        }.get(category, "")

    def _rebuild_category_buttons(self, item: DefectItem | None) -> None:
        for child in self.category_choice_grid.winfo_children():
            child.destroy()
        self.category_buttons.clear()
        self.category_button_frames.clear()
        if item is None:
            return
        options = self._allowed_categories(item)
        is_exposure_item = item.kind in EXPOSURE_KINDS
        index = 0
        if is_exposure_item:
            exposure_options = tuple(
                category for category in options if category in EXPOSURE_KINDS
            )
            self._build_exposure_reselect_button(exposure_options, index)
            index += 1
            options = tuple(
                category for category in options if category not in EXPOSURE_KINDS
            )
        for category in options:
            shortcut = self._category_shortcut(item, category)
            self._build_category_button(category, shortcut, index)
            index += 1

    def _build_category_button(
        self, category: str, shortcut: str, index: int
    ) -> None:
        frame = tk.Frame(
            self.category_choice_grid,
            bg=COLORS["panel"],
            padx=2,
            pady=2,
        )
        frame.grid(row=index // 2, column=index % 2, sticky="nsew")
        button = tk.Button(
            frame,
            text=f"{shortcut}  {category_title(category)}".strip(),
            command=lambda value=category: self._choose_category(value),
            bg=COLORS["panel_alt"],
            activebackground=COLORS["accent_dark"],
            fg=COLORS["text"],
            activeforeground="#ffffff",
            anchor="w",
            padx=8,
            pady=6,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=("Segoe UI", 9),
        )
        button.pack(fill="both", expand=True)
        self.category_buttons[category] = button
        self.category_button_frames[category] = frame

    def _build_exposure_reselect_button(
        self, exposure_options: tuple[str, ...], index: int
    ) -> None:
        frame = tk.Frame(
            self.category_choice_grid,
            bg=COLORS["panel"],
            padx=2,
            pady=2,
        )
        frame.grid(row=index // 2, column=index % 2, sticky="nsew")
        button = tk.Button(
            frame,
            text="0  Reselect classification ▾",
            command=lambda: self._open_exposure_reselect_menu(
                exposure_options
            ),
            bg=COLORS["panel_alt"],
            activebackground=COLORS["accent_dark"],
            fg=COLORS["text"],
            activeforeground="#ffffff",
            anchor="w",
            padx=8,
            pady=6,
            relief="flat",
            borderwidth=0,
            highlightthickness=0,
            font=("Segoe UI", 9),
        )
        button.pack(fill="both", expand=True)
        self.category_buttons[EXPOSURE_RESELECT_KEY] = button
        self.category_button_frames[EXPOSURE_RESELECT_KEY] = frame

    def _open_exposure_reselect_menu(
        self, exposure_options: tuple[str, ...] | None = None
    ) -> None:
        item = self.current_item
        if not item or item.kind not in EXPOSURE_KINDS:
            return
        options = exposure_options or self._exposure_reselect_options(item)
        button = self.category_buttons.get(EXPOSURE_RESELECT_KEY)
        if button is None:
            return
        menu = tk.Menu(self.root, tearoff=0)
        for kind in options:
            label = category_title(kind)
            if kind == item.kind:
                label += " (system-detected)"
            menu.add_command(
                label=label,
                command=lambda value=kind: self._choose_category(value),
            )
        x = button.winfo_rootx()
        y = button.winfo_rooty() + button.winfo_height()
        try:
            menu.tk_popup(x, y)
        finally:
            menu.grab_release()

    @staticmethod
    def _exposure_reselect_options(item: DefectItem) -> tuple[str, ...]:
        return tuple(
            category
            for category in category_options(item)
            if category in EXPOSURE_KINDS
        )

    def _allowed_categories(self, item: DefectItem) -> tuple[str, ...]:
        options = list(category_options(item))
        annotation = self.store.get(item) if self.store else None
        if (
            annotation
            and annotation.customer_defect_type
            and annotation.customer_defect_type not in options
        ):
            options.insert(0, annotation.customer_defect_type)
        return tuple(options)

    def _update_choice_button_states(self) -> None:
        category = self.category_var.get().strip()
        severity = self.severity_var.get().strip()
        reselect_button = self.category_buttons.get(EXPOSURE_RESELECT_KEY)
        if reselect_button is not None:
            label = (
                category_title(category)
                if category in EXPOSURE_KINDS
                else "Reselect classification"
            )
            reselect_button.configure(text=f"0  {label} ▾")
        for value, button in self.category_buttons.items():
            if value == EXPOSURE_RESELECT_KEY:
                selected = category in EXPOSURE_KINDS
            else:
                selected = value == category
            self.category_button_frames[value].configure(
                bg=COLORS["selected"] if selected else COLORS["panel"]
            )
            button.configure(
                bg=COLORS["accent_dark"] if selected else COLORS["panel_alt"],
                fg="#ffffff" if selected else COLORS["text"],
                relief="solid" if selected else "flat",
            )

        needs_severity = category_requires_severity(category)
        if needs_severity:
            self.severity_heading_var.set(
                "Severity — choose 1–5 (saves automatically)"
            )
        elif self.current_item and self.current_item.kind == "fm":
            self.severity_heading_var.set("Severity — not needed for FM")
        else:
            self.severity_heading_var.set(
                "Severity — select the exposure or Scratch first"
            )
        for value, button in self.severity_buttons.items():
            selected = needs_severity and value == severity
            self.severity_button_frames[value].configure(
                bg=COLORS["selected"] if selected else COLORS["panel"]
            )
            button.configure(
                state="normal" if needs_severity else "disabled",
                bg=COLORS["accent_dark"] if selected else COLORS["panel_alt"],
                fg="#ffffff" if selected else COLORS["text"],
                relief="solid" if selected else "flat",
            )

    def _choose_category(self, category: str) -> None:
        if (
            not self.current_item
            or category not in self._allowed_categories(self.current_item)
        ):
            return
        self.category_var.set(category)
        self.severity_var.set("")
        self._update_choice_button_states()
        if category_requires_severity(category):
            self.save_status_var.set(
                f"{category_title(category)} selected • choose severity 1–5"
            )
            return
        if category == "other" and not self.comment_text.get(
            "1.0", "end-1c"
        ).strip():
            self.save_status_var.set(
                "Other selected • enter a comment, then press Ctrl+Enter"
            )
            self.comment_text.focus_set()
            return
        self.save_annotation()

    def _choose_severity(self, severity: str) -> None:
        category = self.category_var.get().strip()
        if (
            severity not in {"1", "2", "3", "4", "5"}
            or not category_requires_severity(category)
        ):
            return
        self.severity_var.set(severity)
        self._update_choice_button_states()
        self.save_annotation()

    def _on_classification_hotkey(
        self, event: tk.Event | None = None
    ) -> str | None:
        if not event or self._is_text_input(event.widget) or not self.current_item:
            return None
        key = (getattr(event, "char", "") or "").strip()
        if category_requires_severity(self.category_var.get().strip()):
            if key in {"1", "2", "3", "4", "5"}:
                self._choose_severity(key)
                return "break"
        if self.current_item.kind == "fm":
            category = {
                "1": "hair",
                "2": "other_fm",
                "3": "uncertain",
                "4": "not_fm",
            }.get(key)
            if category:
                self._choose_category(category)
                return "break"
            return None
        if key in {"1", "2", "3", "4", "5"}:
            self._choose_severity(key)
            return "break"
        if key == "0":
            if self.current_item.kind in EXPOSURE_KINDS:
                self._open_exposure_reselect_menu()
            else:
                self._choose_category(self.current_item.kind)
            return "break"
        category = {
            "6": "scratch",
            "7": "embedded_fm",
            "8": "external_fm",
            "9": "other",
        }.get(key)
        if category:
            self._choose_category(category)
            return "break"
        return None

    def _refresh_related_detections(self) -> None:
        self.related_list.delete(0, "end")
        self.related_items = []
        self.apply_related_text_var.set(
            "Apply classification and comment to all matching views"
        )
        self.apply_related_checkbox.state(["disabled"])
        item = self.current_item
        if not item or not self.related_index or not self.store:
            self.related_status_var.set(
                "Select a detection to check related views"
            )
            return

        group = self.related_index.group_for(item)
        eligible_group = [
            candidate
            for candidate in group
            if is_customer_review_candidate(candidate)
        ]
        if len(eligible_group) <= 1:
            self.related_status_var.set("No repeated view was found")
            return
        self.related_items = eligible_group
        self.apply_related_text_var.set(
            "Apply classification and comment to all "
            f"{len(eligible_group)} matching views"
        )
        self.apply_related_checkbox.state(["!disabled"])

        reviewed_decisions = {
            (annotation.customer_defect_type, annotation.customer_severity)
            for candidate in group
            if is_customer_review_candidate(candidate)
            if (annotation := self.store.get(candidate)) is not None
        }
        if len(reviewed_decisions) > 1:
            self.related_status_var.set(
                f"{len(self.related_items)} matching detections • results differ"
            )
        else:
            self.related_status_var.set(
                f"{len(self.related_items)} matching detections • highlighted is open"
            )

        current_index = 0
        for index, candidate in enumerate(self.related_items):
            annotation = self.store.get(candidate)
            decision = "Unreviewed"
            if annotation:
                customer_type = (
                    annotation.customer_defect_type or candidate.kind
                )
                if customer_type == candidate.kind:
                    decision = "Reviewed"
                else:
                    decision = category_title(customer_type)
                if annotation.customer_severity:
                    severity = f"Severity {annotation.customer_severity}"
                    decision = (
                        severity
                        if customer_type == candidate.kind
                        else f"{decision} • {severity}"
                    )
                if annotation.review_method == "carried_over":
                    decision += " • Carried"
            self.related_list.insert(
                "end",
                f"Capture {candidate.trigger_id} • CAM {candidate.camera} • "
                f"{_friendly(candidate.kind)} • {decision}",
            )
            if candidate.key == item.key:
                current_index = index

        self.related_list.selection_set(current_index)
        self.related_list.activate(current_index)
        self.related_list.see(current_index)

    def _on_related_detection_select(
        self, _event: tk.Event | None = None
    ) -> None:
        selected = self.related_list.curselection()
        if not selected:
            return
        item = self.related_items[selected[0]]
        for iid, candidate in self.tree_items.items():
            if candidate.key == item.key:
                self.queue_tree.selection_set(iid)
                self.queue_tree.see(iid)
                return
        self.select_item(item)

    def _annotation_targets(
        self, source_item: DefectItem
    ) -> tuple[DefectItem, ...]:
        if not self.apply_related_var.get() or not self.related_index:
            return (source_item,)
        matching = [
            candidate
            for candidate in self.related_index.group_for(source_item)
            if candidate.run_key == source_item.run_key
            and is_customer_review_candidate(candidate)
        ]
        if len(matching) <= 1:
            return (source_item,)
        return (
            source_item,
            *(
                candidate
                for candidate in matching
                if candidate.key != source_item.key
            ),
        )

    def _update_save_button_highlight(
        self, annotation: Annotation | None
    ) -> None:
        saved = annotation is not None
        self.save_annotation_button_frame.configure(
            bg=COLORS["selected"] if saved else COLORS["panel"]
        )
        self.save_annotation_button.configure(
            text=(
                "✓ Saved — update comment"
                if saved
                else "Save comment"
            ),
            relief="solid" if saved else "flat",
        )

    def navigate(self, offset: int) -> None:
        self.root.focus_set()
        if not self.filtered_items:
            return
        if not self.current_item or self.current_item not in self.filtered_items:
            target = self.filtered_items[0]
        else:
            index = self.filtered_items.index(self.current_item)
            target = self.filtered_items[(index + offset) % len(self.filtered_items)]
        for iid, item in self.tree_items.items():
            if item.key == target.key:
                self.queue_tree.selection_set(iid)
                self.queue_tree.see(iid)
                return
        self.select_item(target)

    def _on_queue_navigation_hotkey(
        self, event: tk.Event | None, offset: int
    ) -> str | None:
        if event and self._is_text_input(event.widget):
            return None
        self.navigate(offset)
        return "break"

    def save_annotation(self) -> None:
        self.root.focus_set()
        if not self.current_item or not self.store:
            return
        reviewer = self.reviewer_var.get().strip()
        if not reviewer:
            messagebox.showwarning(
                "Reviewer required",
                "Enter the reviewer's name before classifying detections.",
                parent=self.root,
            )
            return
        category = category_value(self.category_var.get())
        if not category:
            messagebox.showwarning(
                "Category required",
                "Choose a review category before saving.",
                parent=self.root,
            )
            return
        if category not in self._allowed_categories(self.current_item):
            messagebox.showwarning(
                "Updated category required",
                "Choose one of the customer review categories before saving.",
                parent=self.root,
            )
            return
        severity = ""
        if category_requires_severity(category):
            severity = self.severity_var.get().split(" ", 1)[0].strip()
            if severity not in {"1", "2", "3", "4", "5"}:
                messagebox.showwarning(
                    "Severity required",
                    "Choose severity 1–5 before saving this category.",
                    parent=self.root,
                )
                return
        comment = self.comment_text.get("1.0", "end-1c").strip()
        if category == "other" and not comment:
            messagebox.showwarning(
                "Comment required",
                "Briefly describe the issue when choosing Other.",
                parent=self.root,
            )
            return
        decision = customer_decision_for(category, severity)

        saved_item = self.current_item
        targets = self._annotation_targets(saved_item)
        annotation: Annotation | None = None
        for target in targets:
            is_direct = target.key == saved_item.key
            saved_annotation = self.store.save(
                item=target,
                customer_decision=decision,
                customer_defect_type=category,
                customer_severity=severity,
                reviewer=reviewer,
                comment=comment,
                review_method="direct" if is_direct else "carried_over",
                carried_from_run_id="" if is_direct else saved_item.run_key,
                carried_from_defect_id=(
                    "" if is_direct else saved_item.defect_id
                ),
            )
            if is_direct:
                annotation = saved_annotation
        assert annotation is not None
        save_warning = ""
        if self.dataset is not None:
            try:
                self.store.write_reviewed_manifest(self.dataset)
            except (OSError, csv.Error):
                save_warning = " • additional export needs attention"
        self.last_saved_key = annotation.key
        saved_label = category_title(category)
        if severity:
            saved_label += f" — Severity {severity}"
        if len(targets) > 1:
            status = (
                f"Applied to {len(targets)} matching views: {saved_label}"
            )
        else:
            status = f"Saved: {saved_label}"
        self.save_status_var.set(f"{status}{save_warning}")
        self.refresh_queue(
            preserve_key=saved_item.key,
            keep_current_if_filtered_out=True,
        )
        self._save_session()
        self.schedule_render()

    @staticmethod
    def _is_text_input(widget: tk.Misc | None) -> bool:
        return isinstance(
            widget,
            (tk.Entry, tk.Text, ttk.Entry, ttk.Combobox),
        )

    def _clear_input_focus(self, event: tk.Event) -> None:
        if self._is_text_input(event.widget):
            return
        self.root.after_idle(self.root.focus_set)

    def _overlay_message(self, message: str) -> str:
        if self.show_technical_var.get():
            return f"DEV SCORES ON • {message}"
        return message

    def _toggle_developer_scores(
        self, _event: tk.Event | None = None
    ) -> str:
        self.show_technical_var.set(not self.show_technical_var.get())
        self.overlay_hint_var.set(
            self._overlay_message("Hold H to hide overlays")
        )
        self.schedule_render()
        return "break"

    def _hide_overlays(self, event: tk.Event | None = None) -> str | None:
        if event and self._is_text_input(event.widget):
            return None
        if self.overlays_hidden:
            return "break"
        self.overlays_hidden = True
        if self.current_item and self.current_item.kind == "fm":
            self.overlay_hint_var.set(
                self._overlay_message(
                    "Original cameras shown — release H for stitched view"
                )
            )
        else:
            self.overlay_hint_var.set(
                self._overlay_message(
                    "Overlays hidden — release H to restore"
                )
            )
        self.schedule_render()
        return "break"

    def _show_overlays(self, event: tk.Event | None = None) -> str | None:
        if event and self._is_text_input(event.widget):
            return None
        if not self.overlays_hidden:
            return "break"
        self.overlays_hidden = False
        self.overlay_hint_var.set(
            self._overlay_message("Hold H to hide overlays")
        )
        self.schedule_render()
        return "break"

    def schedule_render(self) -> None:
        # Throttle instead of debounce: keep the next frame scheduled while
        # mouse-move events continue arriving. Cancelling/restarting here made
        # continuous panning wait until the pointer briefly stopped.
        if self.render_job:
            return
        delay = (
            PAN_RENDER_DELAY_MS
            if self.pan_drag_state is not None
            else STANDARD_RENDER_DELAY_MS
        )
        self.render_job = self.root.after(delay, self._run_scheduled_render)

    def _run_scheduled_render(self) -> None:
        self.render_job = None
        self.render_all()

    def render_all(self) -> None:
        item = self.current_item
        if self._should_show_stitched_fm(item):
            self._set_viewer_mode("stitched")
            assert self.stitched_canvas is not None
            self._render_stitched_fm(self.stitched_canvas, item)
            for camera in range(1, 6):
                self.canvas_hit_regions[camera - 1] = []
                self.camera_viewports[camera - 1] = None
            return

        self._set_viewer_mode("raw")
        self.stitched_hit_regions = []
        self.stitched_viewport = None
        for camera, canvas in enumerate(self.camera_canvases, start=1):
            self._render_camera(canvas, camera, item)
            selected = bool(item and camera == item.camera)
            self.camera_headers[camera - 1].configure(
                text=f"CAM {camera}" + ("  • SELECTED" if selected else ""),
                fg=COLORS["selected"] if selected else COLORS["muted"],
            )

    def _should_show_stitched_fm(self, item: DefectItem | None) -> bool:
        if (
            not item
            or item.kind != "fm"
            or self.overlays_hidden
            or not self.dataset
        ):
            return False
        return self.dataset.run_for(item).processed_image_for(item) is not None

    def _set_viewer_mode(self, mode: str) -> None:
        if mode == self.viewer_mode:
            return
        self.viewer_mode = mode
        if mode == "stitched":
            for card in self.camera_cards:
                card.grid_remove()
            if self.stitched_card is not None:
                self.stitched_card.grid()
        else:
            if self.stitched_card is not None:
                self.stitched_card.grid_remove()
            for card in self.camera_cards:
                card.grid()
        self.root.after_idle(self.schedule_render)

    def _render_stitched_fm(
        self, canvas: tk.Canvas, item: DefectItem
    ) -> None:
        canvas.delete("all")
        self.stitched_hit_regions = []
        self.stitched_viewport = None
        width = max(canvas.winfo_width(), 40)
        height = max(canvas.winfo_height(), 40)
        assert self.dataset is not None
        run = self.dataset.run_for(item)
        image_path = run.processed_image_for(item)
        if not image_path:
            canvas.create_text(
                width / 2,
                height / 2,
                text="Stitched FM image unavailable",
                fill=COLORS["muted"],
            )
            return
        try:
            original = _load_image(str(image_path))
        except (
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as exc:
            canvas.create_text(
                width / 2,
                height / 2,
                text=f"Could not open stitched FM image\n{exc}",
                fill=COLORS["defect"],
                justify="center",
                width=max(width - 20, 20),
            )
            return

        base_crop = self._base_crop_for(original.size, item)
        crop = self._crop_for(original.size, item, base_crop=base_crop)
        view = original.crop(crop)
        scale = min(
            max(width - 8, 1) / view.width,
            max(height - 8, 1) / view.height,
        )
        rendered_size = (
            max(1, int(view.width * scale)),
            max(1, int(view.height * scale)),
        )
        resampling = (
            Image.Resampling.BILINEAR
            if self.pan_drag_state is not None
            else Image.Resampling.LANCZOS
        )
        resized = view.resize(rendered_size, resampling)
        photo = ImageTk.PhotoImage(resized)
        canvas._image_reference = photo  # type: ignore[attr-defined]
        origin_x = (width - rendered_size[0]) / 2
        origin_y = (height - rendered_size[1]) / 2
        self.stitched_viewport = (base_crop, crop, scale)
        canvas.create_image(origin_x, origin_y, image=photo, anchor="nw")

        for box_item in run.defects:
            if (
                box_item.kind != "fm"
                or box_item.trigger_id != item.trigger_id
                or not is_customer_review_candidate(box_item)
            ):
                continue
            region = self._draw_box(
                canvas,
                box_item,
                crop,
                scale,
                origin_x,
                origin_y,
                selected=box_item.key == item.key,
            )
            if region:
                self.stitched_hit_regions.append(region)

    def _render_camera(
        self, canvas: tk.Canvas, camera: int, item: DefectItem | None
    ) -> None:
        canvas.delete("all")
        self.canvas_hit_regions[camera - 1] = []
        self.camera_viewports[camera - 1] = None
        width = max(canvas.winfo_width(), 40)
        height = max(canvas.winfo_height(), 40)
        if not item or not self.dataset:
            canvas.create_text(
                width / 2,
                height / 2,
                text=f"CAM {camera}\nNo image selected",
                fill=COLORS["muted"],
                justify="center",
            )
            return

        run = self.dataset.run_for(item)
        image_path = run.image_for(item.trigger_id, camera)
        if not image_path:
            canvas.create_text(
                width / 2,
                height / 2,
                text=f"CAM {camera}\nImage unavailable",
                fill=COLORS["muted"],
                justify="center",
            )
            return
        try:
            original = _load_image(str(image_path))
        except (
            OSError,
            ValueError,
            Image.DecompressionBombError,
            Image.DecompressionBombWarning,
        ) as exc:
            canvas.create_text(
                width / 2,
                height / 2,
                text=f"CAM {camera}\nCould not open image\n{exc}",
                fill=COLORS["defect"],
                justify="center",
                width=max(width - 20, 20),
            )
            return

        base_crop = self._base_crop_for(original.size, item)
        crop = self._crop_for(original.size, item, base_crop=base_crop)
        view = original.crop(crop)
        available_width = max(width - 8, 1)
        available_height = max(height - 8, 1)
        scale = min(
            available_width / view.width,
            available_height / view.height,
        )
        rendered_size = (
            max(1, int(view.width * scale)),
            max(1, int(view.height * scale)),
        )
        resampling = (
            Image.Resampling.BILINEAR
            if self.pan_drag_state is not None
            else Image.Resampling.LANCZOS
        )
        resized = view.resize(rendered_size, resampling)
        photo = ImageTk.PhotoImage(resized)
        canvas._image_reference = photo  # type: ignore[attr-defined]
        origin_x = (width - rendered_size[0]) / 2
        origin_y = (height - rendered_size[1]) / 2
        self.camera_viewports[camera - 1] = (base_crop, crop, scale)
        canvas.create_image(origin_x, origin_y, image=photo, anchor="nw")

        if self.overlays_hidden:
            return
        for box_item in run.defects_by_capture.get(
            (item.trigger_id, camera), []
        ):
            if not is_customer_review_candidate(box_item):
                continue
            region = self._draw_box(
                canvas,
                box_item,
                crop,
                scale,
                origin_x,
                origin_y,
                selected=box_item.key == item.key,
            )
            if region:
                self.canvas_hit_regions[camera - 1].append(region)

    def _base_crop_for(
        self, image_size: tuple[int, int], item: DefectItem
    ) -> tuple[int, int, int, int]:
        image_width, image_height = image_size
        if self.view_var.get() == "Full Frame":
            return 0, 0, image_width, image_height
        _, y1, _, y2 = item.box
        center_y = max(0, min(image_height, (y1 + y2) // 2))
        box_height = max(abs(y2 - y1), 1)
        crop_height = min(image_height, max(520, box_height * 4))
        top = max(
            0,
            min(image_height - crop_height, center_y - crop_height // 2),
        )
        return 0, int(top), image_width, int(top + crop_height)

    def _crop_for(
        self,
        image_size: tuple[int, int],
        item: DefectItem,
        base_crop: tuple[int, int, int, int] | None = None,
    ) -> tuple[int, int, int, int]:
        base_crop = base_crop or self._base_crop_for(image_size, item)
        base_x1, base_y1, base_x2, base_y2 = base_crop
        if self.pan_fraction is None:
            x1, y1, x2, y2 = item.box
            center = ((x1 + x2) / 2, (y1 + y2) / 2)
        else:
            center = (
                base_x1 + self.pan_fraction[0] * (base_x2 - base_x1),
                base_y1 + self.pan_fraction[1] * (base_y2 - base_y1),
            )
        return zoom_crop(
            base_crop,
            image_size,
            center,
            self.zoom_factor,
        )

    def _draw_box(
        self,
        canvas: tk.Canvas,
        item: DefectItem,
        crop: tuple[int, int, int, int],
        scale: float,
        origin_x: float,
        origin_y: float,
        selected: bool,
    ) -> HitRegion | None:
        x1, y1, x2, y2 = item.box
        crop_x1, crop_y1, crop_x2, crop_y2 = crop
        if x2 < crop_x1 or x1 > crop_x2 or y2 < crop_y1 or y1 > crop_y2:
            return None
        assert self.store is not None
        annotation = self.store.get(item)
        semantic_color = system_box_color(item)
        if annotation:
            semantic_color = {
                "defect": COLORS["defect"],
                "not_defect": COLORS["not_defect"],
                "needs_taymer_review": COLORS["needs_review"],
            }.get(annotation.customer_decision, COLORS["system"])

        clipped_x1 = max(x1, crop_x1)
        clipped_y1 = max(y1, crop_y1)
        clipped_x2 = min(x2, crop_x2)
        clipped_y2 = min(y2, crop_y2)
        draw_x1 = origin_x + (clipped_x1 - crop_x1) * scale
        draw_y1 = origin_y + (clipped_y1 - crop_y1) * scale
        draw_x2 = origin_x + (clipped_x2 - crop_x1) * scale
        draw_y2 = origin_y + (clipped_y2 - crop_y1) * scale
        canvas.create_rectangle(
            draw_x1,
            draw_y1,
            draw_x2,
            draw_y2,
            outline=semantic_color,
            width=2,
            dash=(6, 3) if annotation else None,
        )
        selection_box = (draw_x1, draw_y1, draw_x2, draw_y2)
        if selected:
            selection_box = expand_selection_box(
                selection_box,
                (canvas.winfo_width(), canvas.winfo_height()),
            )
            canvas.create_rectangle(
                *selection_box,
                outline=COLORS["selected"],
                width=3,
            )
        if selected:
            label = (
                annotation.customer_defect_type
                if annotation and annotation.customer_defect_type
                else item.kind
            )
            label_text = category_title(label)
            if annotation and annotation.customer_severity:
                label_text += f" S{annotation.customer_severity}"
            if self.show_technical_var.get():
                label_text += (
                    f"\nPass risk: {_score_text(item.pass_risk)}"
                    f"\nClear fail: {_score_text(item.direct_clear_fail)}"
                )
            text_id = canvas.create_text(
                0,
                0,
                text=label_text,
                fill="#081014",
                anchor="nw",
                font=("Segoe UI Semibold", 8),
            )
            bounds = canvas.bbox(text_id)
            if bounds:
                label_width = (bounds[2] - bounds[0]) + 4
                label_height = (bounds[3] - bounds[1]) + 2
                label_x, label_y = choose_label_position(
                    selection_box,
                    (label_width, label_height),
                    (canvas.winfo_width(), canvas.winfo_height()),
                )
                canvas.coords(text_id, label_x + 2, label_y + 1)
                background = canvas.create_rectangle(
                    label_x,
                    label_y,
                    label_x + label_width,
                    label_y + label_height,
                    fill=COLORS["selected"],
                    outline=COLORS["selected"],
                )
                canvas.tag_raise(text_id, background)
        return draw_x1, draw_y1, draw_x2, draw_y2, item


def run(initial_folder: str | Path | None = None) -> None:
    root = tk.Tk()
    AnnotatorApp(root, initial_folder=initial_folder)
    root.mainloop()
