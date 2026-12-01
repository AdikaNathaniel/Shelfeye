"""Finds where boxes were taken by comparing two shelf photos with OpenCV.

Used for the red marks on the Shelf view page. Compared with the camera's own
coarse change grid, this works on the full photos and copes with the two things
that defeat a plain comparison:

  - a slightly moved camera: the photos are lined up first;
  - a change in lighting or exposure: brightness is evened out first, and colour
    differences count for more than brightness ones, which also keeps shadows small.

It's still change detection: it finds what disappeared or moved, not what a
medicine box is. Returns nothing when it can't tell (photos unreadable, camera
moved a lot, most of the picture changed), and the caller falls back to the grid.
"""
import logging

log = logging.getLogger("uvicorn.error")

WORK_WIDTH = 640          # photos are compared at this width (faster, and evens out noise)
MAX_SHIFT = 0.08          # camera moved more than 8% of the width: don't guess
MAX_CHANGED_SHARE = 0.5   # more of the picture changed than this: don't guess
MIN_AREA_SHARE = 0.002    # changed areas smaller than 0.2% of the picture are noise
STRONG_DIFF = 30          # 0-255: a change this big starts an area...
WEAK_DIFF = 14            # ...and smaller changes touching it are added to it (so a plain box is caught whole)
MERGE_GAP = 0.01          # areas closer than 1% of the width are one (boxes usually stand further apart)
SHADOW_EDGE_MATCH = 0.6   # an area that only got darker/lighter and kept this much of its edges is a shadow
SHADOW_MAX_COLOUR = 8     # ...and changed colour by less than this on average
SAME_EDGE_MATCH = 0.85    # an area that kept this much of its edges is still there, just lit differently
                          # (in tests: taken boxes ~0.2, boxes washed out by brighter light ~0.98)


def _decode(cv2, np, jpeg):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    h, w = image.shape[:2]
    return cv2.resize(image, (WORK_WIDTH, round(h * WORK_WIDTH / w)), interpolation=cv2.INTER_AREA)


def _align(cv2, np, before, after):
    """`after` moved/rotated to line up with `before`. None if the camera moved too much."""
    g1 = cv2.GaussianBlur(cv2.cvtColor(before, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    g2 = cv2.GaussianBlur(cv2.cvtColor(after, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    warp = np.eye(2, 3, dtype=np.float32)
    try:
        _, warp = cv2.findTransformECC(g1, g2, warp, cv2.MOTION_EUCLIDEAN,
                                       (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-4), None, 5)
    except cv2.error:
        return after  # couldn't line up (e.g. a very plain picture): compare as they are
    if max(abs(warp[0, 2]), abs(warp[1, 2])) > MAX_SHIFT * WORK_WIDTH:
        return None
    h, w = before.shape[:2]
    return cv2.warpAffine(after, warp, (w, h), flags=cv2.INTER_LINEAR + cv2.WARP_INVERSE_MAP,
                          borderMode=cv2.BORDER_REPLICATE)


def taken_areas(before_jpeg, after_jpeg):
    """Areas that changed between two photos, biggest first, as [x0, y0, x1, y1] on a 0-1000 scale.

    Returns None if OpenCV isn't available or the photos can't be compared (so the
    caller should fall back), and [] if they were compared but nothing usable changed."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        log.warning("OpenCV isn't installed, so red marks use the camera's coarse grid")
        return None

    before, after = _decode(cv2, np, before_jpeg), _decode(cv2, np, after_jpeg)
    if before is None or after is None:
        return None
    if after.shape != before.shape:  # the camera's photo size setting changed
        after = cv2.resize(after, (before.shape[1], before.shape[0]), interpolation=cv2.INTER_AREA)
    after = _align(cv2, np, before, after)
    if after is None:
        return []

    # Compare in Lab: L is brightness, a/b are colour. Even out overall brightness first.
    lab1 = cv2.cvtColor(cv2.GaussianBlur(before, (3, 3), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    lab2 = cv2.cvtColor(cv2.GaussianBlur(after, (3, 3), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    l1, l2 = lab1[..., 0], lab2[..., 0]
    l2 = (l2 - l2.mean()) * (l1.std() / max(l2.std(), 1e-3)) + l1.mean()
    d_light = np.abs(l1 - l2)
    d_colour = np.sqrt(((lab1[..., 1:] - lab2[..., 1:]) ** 2).sum(axis=2))
    diff = np.maximum(d_light, d_colour * 1.6)

    # Hysteresis: keep weak changes only where they touch a strong one. Noise rarely
    # reaches the strong level; a taken box usually does somewhere (label, edge, colour).
    strong = cv2.morphologyEx((diff > STRONG_DIFF).astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, labels = cv2.connectedComponents((diff > WEAK_DIFF).astype(np.uint8), connectivity=8)
    keep = np.zeros(count, bool)
    keep[np.unique(labels[strong > 0])] = True
    keep[0] = False
    mask = keep[labels].astype(np.uint8) * 255
    if cv2.countNonZero(mask) > MAX_CHANGED_SHARE * mask.size:
        return []
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7)))

    # Edges, to tell a shadow (edges kept, just darker) from a taken box (edges gone).
    def edges(l):
        return cv2.magnitude(cv2.Sobel(l, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(l, cv2.CV_32F, 0, 1, ksize=3))
    e1, e2 = edges(l1), edges(l2)

    h, w = mask.shape
    rects = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        if cv2.contourArea(contour) < MIN_AREA_SHARE * w * h:
            continue
        x, y, cw, ch = cv2.boundingRect(contour)
        if _still_there(np, e1[y:y + ch, x:x + cw], e2[y:y + ch, x:x + cw], d_colour[y:y + ch, x:x + cw]):
            continue
        rects.append([x, y, x + cw, y + ch])
    rects = _merge_close(rects, MERGE_GAP * w)
    rects.sort(key=lambda r: -(r[2] - r[0]) * (r[3] - r[1]))
    return [[r[0] * 1000 // w, r[1] * 1000 // h, -(-r[2] * 1000 // w), -(-r[3] * 1000 // h)] for r in rects]


def _still_there(np, edges_before, edges_after, colour_change):
    """True if whatever was in an area is still there, only lit differently or in shadow.

    A taken box takes its edges (outline, label text) with it; a shadow or a change
    of light leaves them where they were."""
    a, b = edges_before.ravel(), edges_after.ravel()
    if a.std() < 1e-3 or b.std() < 1e-3:
        return False  # a plain area: nothing to go on, so treat it as a real change
    match = float(np.corrcoef(a, b)[0, 1])
    return match >= SAME_EDGE_MATCH or (match >= SHADOW_EDGE_MATCH and colour_change.mean() < SHADOW_MAX_COLOUR)


def _merge_close(rects, gap):
    """Joins rectangles that overlap or nearly touch (one box's outline can break into pieces)."""
    merged = True
    while merged:
        merged = False
        for i in range(len(rects)):
            for j in range(i + 1, len(rects)):
                a, b = rects[i], rects[j]
                if a[0] - gap <= b[2] and b[0] - gap <= a[2] and a[1] - gap <= b[3] and b[1] - gap <= a[3]:
                    rects[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                    del rects[j]
                    merged = True
                    break
            if merged:
                break
    return rects
