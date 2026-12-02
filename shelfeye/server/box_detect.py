"""Finds which boxes were taken, box by box, for the Shelf view's red marks.

1. A box detector (YOLO-World, exported to ONNX with the words "product box",
   "medicine package", "carton box" and "purple box", so no training was needed)
   finds the boxes in the EARLIER photo.
2. The new photo is lined up with the earlier one (change_detect does this), and
   each box is checked: is the same picture still at that spot, give or take a
   little (the camera may have shifted; things at different distances move by
   different amounts)?
3. Boxes that are gone are the taken ones. Their marks are the detector's own
   outlines, so they fit the box, mapped into the new photo's coordinates.

The model runs with onnxruntime (no PyTorch) on the server's CPU.
It's looked for at BOX_MODEL_PATH (default: models/boxes.onnx next to this file);
without it, the caller falls back to plain change detection.
"""
import logging
import os
import threading

log = logging.getLogger("uvicorn.error")

MODEL_PATH = os.environ.get("BOX_MODEL_PATH", os.path.join(os.path.dirname(__file__), "models", "boxes.onnx"))
INPUT_SIZE = 640          # the model's input (it was exported at 640x640)
MIN_SCORE = 0.05          # zero-shot scores are low; a gone-from-its-spot check follows, so cast wide
NMS_OVERLAP = 0.5         # detections overlapping more than this are the same box
MIN_BOX_SHARE = 0.004     # a box smaller than 0.4% of the photo is too small to judge
MAX_BOX_SHARE = 0.45      # "boxes" bigger than this are the whole scene, not a box
INSIDE_SHARE = 0.85       # a box lying this much inside a bigger one is part of it (a label, a flap)
SEARCH = 0.06             # look for the box up to 6% of the width away from its old spot...
SCALES = (0.9, 1.0, 1.1)  # ...and at slightly different sizes (it may be nearer or further now)
STILL_THERE = 0.5         # picture at the spot matches this well (0-1): the box is still there
GONE = 0.35               # matches worse than this: it's gone. In between: unsure, marked only while
                          # fewer boxes are marked than the count says were taken...
UNSURE_CHANGED = 0.15     # ...and if at least this share of the box's spot changed (change detection)

_session = None
_session_lock = threading.Lock()
_missing_logged = False


def available():
    return os.path.exists(MODEL_PATH)


def _model():
    global _session, _missing_logged
    if _session is None:
        try:
            import onnxruntime
        except ImportError:
            onnxruntime = None
        if onnxruntime is None or not available():
            if not _missing_logged:
                log.warning("No box model (onnxruntime and %s needed), so red marks use change detection only",
                            MODEL_PATH)
                _missing_logged = True
            return None
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2  # a small server: don't take every core
        _session = onnxruntime.InferenceSession(MODEL_PATH, options, providers=["CPUExecutionProvider"])
    return _session


def detect_boxes(image):
    """Boxes in a BGR image as [x0, y0, x1, y1, score] in its pixels, best first.
    None if there's no model."""
    import cv2
    import numpy as np
    h, w = image.shape[:2]
    scale = INPUT_SIZE / max(h, w)
    nh, nw = round(h * scale), round(w * scale)
    canvas = np.full((INPUT_SIZE, INPUT_SIZE, 3), 114, np.uint8)  # letterbox: keep the shape, pad with grey
    top, left = (INPUT_SIZE - nh) // 2, (INPUT_SIZE - nw) // 2
    canvas[top:top + nh, left:left + nw] = cv2.resize(image, (nw, nh), interpolation=cv2.INTER_LINEAR)
    blob = cv2.dnn.blobFromImage(canvas, 1 / 255.0, swapRB=True)
    with _session_lock:  # loaded once; one photo at a time keeps memory low
        session = _model()
        if session is None:
            return None
        out = session.run(None, {session.get_inputs()[0].name: blob})[0]
    out = out[0].T                       # rows: cx, cy, w, h, then one score per word
    scores = out[:, 4:].max(axis=1)
    rows = out[scores >= MIN_SCORE]
    scores = scores[scores >= MIN_SCORE]
    if not len(rows):
        return []
    cx, cy, bw, bh = (rows[:, i] for i in range(4))
    x0 = ((cx - bw / 2) - left) / scale
    y0 = ((cy - bh / 2) - top) / scale
    x1 = ((cx + bw / 2) - left) / scale
    y1 = ((cy + bh / 2) - top) / scale
    rects = [[float(a), float(b), float(c - a), float(d - b)] for a, b, c, d in zip(x0, y0, x1, y1)]
    keep = cv2.dnn.NMSBoxes(rects, scores.tolist(), MIN_SCORE, NMS_OVERLAP)
    boxes = []
    for i in np.array(keep).flatten():
        a, b, c, d = max(0.0, x0[i]), max(0.0, y0[i]), min(float(w), x1[i]), min(float(h), y1[i])
        share = (c - a) * (d - b) / (w * h)
        if MIN_BOX_SHARE <= share <= MAX_BOX_SHARE:
            boxes.append([a, b, c, d, float(scores[i])])
    boxes.sort(key=lambda bx: -bx[4])
    return _drop_parts(boxes)


def _drop_parts(boxes):
    """Drop detections lying almost wholly inside a bigger box (a label or a side of it)."""
    def area(b):
        return (b[2] - b[0]) * (b[3] - b[1])
    kept = []
    for b in sorted(boxes, key=area, reverse=True):
        inside = any(max(0, min(b[2], k[2]) - max(b[0], k[0])) * max(0, min(b[3], k[3]) - max(b[1], k[1]))
                     >= INSIDE_SHARE * area(b) for k in kept)
        if not inside:
            kept.append(b)
    return sorted(kept, key=lambda b: -b[4])


def still_there(cv2, np, before, aligned, covered, box):
    """How well (0-1) the box's picture in `before` is found near the same spot in
    `aligned` (the new photo lined up with the earlier one). None if the new photo
    doesn't show that spot."""
    h, w = before.shape[:2]
    x0, y0, x1, y1 = (int(round(v)) for v in box[:4])
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
    if x1 - x0 < 8 or y1 - y0 < 8 or (covered[y0:y1, x0:x1] > 0).mean() < 0.6:
        return None
    # Edges, not raw brightness: they don't care about a change of light. A small inset
    # keeps the box's own picture (not the background around it) as the thing looked for.
    def edges(img):
        g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (3, 3), 0).astype(np.float32)
        return cv2.GaussianBlur(cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)), (5, 5), 0)
    inset_x, inset_y = (x1 - x0) // 10, (y1 - y0) // 10
    template = edges(before)[y0 + inset_y:y1 - inset_y, x0 + inset_x:x1 - inset_x]
    if template.std() < 1e-3:
        return None
    reach = int(SEARCH * w)
    sx0, sy0 = max(0, x0 - reach), max(0, y0 - reach)
    sx1, sy1 = min(w, x1 + reach), min(h, y1 + reach)
    area = edges(aligned)[sy0:sy1, sx0:sx1]
    best = 0.0
    for s in SCALES:
        t = cv2.resize(template, None, fx=s, fy=s, interpolation=cv2.INTER_LINEAR)
        if t.shape[0] >= area.shape[0] or t.shape[1] >= area.shape[1] or t.std() < 1e-3:
            continue
        best = max(best, float(cv2.matchTemplate(area, t, cv2.TM_CCOEFF_NORMED).max()))
    return best


def taken_boxes(before, aligned, covered, expected, changed):
    """Boxes from the earlier photo that are gone in the new one, as
    [x0, y0, x1, y1] in the EARLIER photo's pixels, at most `expected` of them
    (the surest first). `changed` is change detection's mask (non-zero = changed).
    Also returns every box checked, for the comparison picture.
    None (and no boxes) if there's no model."""
    import cv2
    import numpy as np
    boxes = detect_boxes(before)
    if boxes is None:
        return None, []
    checked = []
    for b in boxes:
        match = still_there(cv2, np, before, aligned, covered, b)
        x0, y0, x1, y1 = (int(v) for v in b[:4])
        spot = changed[y0:y1, x0:x1]
        checked.append({"box": b[:4], "score": b[4], "match": match,
                        "changed": float((spot > 0).mean()) if spot.size else 0.0})
    # Clearly gone boxes first; then, while fewer than the count says were taken, the
    # unsure ones (the worst match first). Boxes that clearly match are never marked.
    judged = sorted((c for c in checked if c["match"] is not None and c["match"] < STILL_THERE),
                    key=lambda c: (round(c["match"], 2), -c["score"]))
    wanted = max(1, expected or 1)
    gone = [c for c in judged if c["match"] < GONE][:wanted]
    gone += [c for c in judged if c["match"] >= GONE and c["changed"] >= UNSURE_CHANGED][:wanted - len(gone)]
    for c in gone:
        c["taken"] = True
    return [c["box"] for c in gone], checked
