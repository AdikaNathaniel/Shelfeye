"""Finds where boxes were taken by comparing two shelf photos with OpenCV.

Used for the red marks on the Shelf view page. Compared with the camera's own
coarse change grid, this works on the full photos and copes with what defeats a
plain comparison:

  - a moved, turned or zoomed camera: distinctive details (pattern, label text,
    corners) are matched between the photos and the new one is lined up with the
    old one; parts only one photo shows, and thin outlines left by objects at
    different distances, are ignored;
  - automatic white balance and exposure, which differ from shot to shot: each
    colour channel is matched to the earlier photo first;
  - dim, grainy photos: the thresholds rise with the graininess;
  - shadows and changes of light: areas that kept their edges are skipped.

When the box model is on the server (box_detect.py), the boxes themselves are
found in the earlier photo and each is checked for still being at its spot, so a
mark is the outline of the box that was taken. Without it, or when no box is
clearly gone, it falls back to change detection: what disappeared or moved,
not what a medicine box is.

Marks are returned in the NEW photo's coordinates, because that's the photo the
dashboard draws them on. Returns nothing when it can't tell (including when the
two photos don't show the same view), and the caller falls back to the camera's grid.
"""
import logging
from functools import lru_cache

log = logging.getLogger("uvicorn.error")

WORK_WIDTH = 640          # photos are compared at this width (faster, and evens out noise)
MAX_SHIFT = 0.08          # without matching details to go on, a shift beyond 8% of the width is too much
MIN_MATCHES = 25          # matching details needed to line up a moved, turned or zoomed camera
MIN_EDGE_FIT = 0.3        # edges must overlap at least this well (correlation) once lined up, or no marks
MIN_AGREE = 0.45          # ...and this share of the picture's areas (8x6 tiles) must match by themselves.
                          # In tests: the same scene with the camera moved 0.97-1.00, a real move forward
                          # and to the side with two boxes gone 0.60. Below this the view changed: no marks.
MAX_CHANGED_SHARE = 0.5   # more of the picture changed than this: don't guess
MIN_AREA_SHARE = 0.002    # changed areas smaller than 0.2% of the picture are noise
MAX_AREA_SHARE = 0.25     # an area bigger than a quarter of the picture isn't one taken box: no mark
MAX_TOTAL_SHARE = 0.6     # ...even with several boxes taken together, never more than this
SPLIT_EDGE = 20           # how strong a full-height vertical line must be to split an area at it
STRONG_DIFF = 30          # 0-255: a change this big starts an area...
WEAK_DIFF = 14            # ...and smaller changes near it are added to it (so a plain box is caught whole).
                          # Both are raised automatically for grainy (dim-light) photos.
GROW_REACH = 0.04         # weak changes are only added within 4% of the width of a strong one
THIN_CHANGE = 0.012       # changes thinner than ~1% of the width are outlines left by a camera move
MERGE_GAP = 0.01          # areas closer than 1% of the width are one (boxes usually stand further apart)
PIECE_GAP = 0.06          # with more pieces than boxes taken, pieces up to 6% of the width apart are joined
CONTINUES_DIFF = 18       # Lab colour difference under which the picture "carries on" across a mark's border
NEW_EDGE_STRENGTH = 12    # how much stronger a horizontal edge must be in the new photo to count as new
SHADOW_EDGE_MATCH = 0.6   # an area that only got darker/lighter and kept this much of its edges is a shadow
SHADOW_MAX_COLOUR = 8     # ...and changed colour by less than this on average
SAME_EDGE_MATCH = 0.85    # an area that kept this much of its edges is still there, just lit differently
                          # (in tests: taken boxes ~0.2, boxes washed out by brighter light ~0.98)


def taken_areas(before_jpeg, after_jpeg, expected=None):
    """Areas that changed between two photos, biggest first, as [x0, y0, x1, y1] on a
    0-1000 scale of the NEW photo.

    `expected` is how many boxes were taken, if known: one box's spot often comes out
    in a few nearby pieces, and those are then joined until there are no more pieces
    than boxes (only pieces close together; distant ones stay separate).

    Returns None if OpenCV isn't available or the photos can't be compared (so the
    caller should fall back), and [] if they were compared but nothing usable changed."""
    return _detect(before_jpeg, after_jpeg, expected)["areas"]


def carry_boxes(before_jpeg, after_jpeg, boxes):
    """Return each outline on the newer photo, or None for an unplaceable outline."""
    boxes = tuple(tuple(box) for box in boxes)
    if before_jpeg == after_jpeg:
        return boxes
    # Cache the small camera frames normally used by the dashboard's polling.
    # Larger uploads bypass the cache to keep its memory use bounded.
    compare = _cached_carried_boxes if max(len(before_jpeg), len(after_jpeg)) <= 256 * 1024 else _carry_boxes
    return compare(before_jpeg, after_jpeg, boxes)


def _carry_boxes(before_jpeg, after_jpeg, boxes):
    unplaceable = (None,) * len(boxes)
    try:
        import cv2
        import numpy as np
    except ImportError:
        return unplaceable
    try:
        before, after = _decode(cv2, np, before_jpeg), _decode(cv2, np, after_jpeg)
        if before is None or after is None:
            return unplaceable
        comparison = _align(cv2, np, before, after)
        if comparison is None:
            return unplaceable
        aligned, covered, transform, _ = comparison
        if _agreement(cv2, np, before, aligned, covered) < MIN_AGREE:
            return unplaceable
        h, w = before.shape[:2]
        rects = [(x0 * w / 1000, y0 * h / 1000, x1 * w / 1000, y1 * h / 1000)
                 for x0, y0, x1, y1 in boxes]
        return tuple(tuple(areas[0]) if areas else None for areas in
                     (_to_after(cv2, np, [rect], transform, after) for rect in rects))
    except (cv2.error, np.linalg.LinAlgError):
        return unplaceable


_cached_carried_boxes = lru_cache(maxsize=32)(_carry_boxes)


def comparison_image(before_jpeg, after_jpeg, expected=None):
    """A JPEG showing how two photos were compared, for checking a red mark by eye:
    the earlier photo, the new one lined up with it, what changed, and the marks on
    the new photo as the dashboard shows it. None if OpenCV isn't available."""
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    r = _detect(before_jpeg, after_jpeg, expected)
    if r["before"] is None:
        return None
    before = r["before"]
    h, w = before.shape[:2]
    aligned = r["aligned"] if r["aligned"] is not None else np.zeros_like(before)
    changes = before.copy() // 3
    if r["mask"] is not None:
        changes[r["mask"] > 0] = (60, 60, 255)
    for b in r["boxes"]:  # the boxes the model found: red = taken, green = not, grey = not in the new photo
        x0, y0, x1, y1 = (int(v) for v in b["box"])
        m = b["match"]
        colour = (150, 150, 150) if m is None else (60, 60, 255) if b.get("taken") else (80, 200, 80)
        cv2.rectangle(changes, (x0, y0), (x1, y1), colour, 2)
        cv2.putText(changes, "?" if m is None else f"{m:.2f}", (x0 + 4, y0 + 18), cv2.FONT_HERSHEY_SIMPLEX,
                    0.55, colour, 2, cv2.LINE_AA)
    marked = cv2.resize(r["after"], (w, h)) if r["after"] is not None else np.zeros_like(before)
    for x0, y0, x1, y1 in r["areas"] or []:
        cv2.rectangle(marked, (x0 * w // 1000, y0 * h // 1000), (x1 * w // 1000, y1 * h // 1000), (40, 40, 255), 3)

    def label(img, text):
        img = img.copy()
        cv2.rectangle(img, (0, 0), (w, 30), (0, 0, 0), -1)
        cv2.putText(img, text, (8, 21), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA)
        return img
    summary = r["note"] or f"{len(r['areas'] or [])} found" + (" (by box)" if r["method"] == "boxes" else "")
    grid = np.vstack([
        np.hstack([label(before, "1. Earlier photo"), label(aligned, f"2. New photo lined up ({r['alignment']})")]),
        np.hstack([label(changes, "3. Changed (red); boxes found: gone/still there"),
                   label(marked, f"4. Marks on the new photo: {summary}")]),
    ])
    ok, jpeg = cv2.imencode(".jpg", grid, [cv2.IMWRITE_JPEG_QUALITY, 85])
    return jpeg.tobytes() if ok else None


def _decode(cv2, np, jpeg):
    image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    h, w = image.shape[:2]
    return cv2.resize(image, (WORK_WIDTH, round(h * WORK_WIDTH / w)), interpolation=cv2.INTER_AREA)


def _feature_homography(cv2, np, g1, g2):
    """How to map `after` pixels onto `before` (3x3), from matching distinctive points
    (pattern details, label text, corners). Handles a camera that was moved, turned or
    zoomed. None if there aren't enough reliable matches."""
    orb = cv2.ORB_create(nfeatures=4000)
    k1, d1 = orb.detectAndCompute(g1, None)
    k2, d2 = orb.detectAndCompute(g2, None)
    if d1 is None or d2 is None or len(k1) < MIN_MATCHES or len(k2) < MIN_MATCHES:
        return None
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d2, d1, k=2)
    good = [p[0] for p in pairs if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < MIN_MATCHES:
        return None
    src = np.float32([k2[m.queryIdx].pt for m in good])
    dst = np.float32([k1[m.trainIdx].pt for m in good])
    H, inliers = cv2.findHomography(src, dst, cv2.RANSAC, 3.0)
    if H is None or int(inliers.sum()) < MIN_MATCHES or inliers.mean() < 0.25:
        return None
    # Sanity: the new photo's outline, mapped onto the old one, must still be a
    # sensible four-sided shape of a similar size (not flipped, folded or tiny).
    h, w = g2.shape
    quad = cv2.perspectiveTransform(np.float32([[[0, 0], [w, 0], [w, h], [0, h]]]), H)[0]
    if not cv2.isContourConvex(quad) or not 0.4 <= cv2.contourArea(quad) / (w * h) <= 2.5:
        return None
    return H


def _align(cv2, np, before, after):
    """Lines `after` up with `before`.

    Returns (after warped onto before, mask of where the new photo has picture,
    3x3 map from after to before, how it was done), or None if it can't be done."""
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))  # helps find details in dim photos
    g1 = clahe.apply(cv2.cvtColor(before, cv2.COLOR_BGR2GRAY))
    g2 = clahe.apply(cv2.cvtColor(after, cv2.COLOR_BGR2GRAY))
    h, w = before.shape[:2]

    # Candidates: matched details (handles big moves and zoom, but rows of identical
    # boxes can mislead it), a small shift/tilt (precise for small moves), and none.
    candidates = [(np.eye(3), "as taken")]
    H = _feature_homography(cv2, np, g1, g2)
    if H is not None:
        candidates.append((H, "matched details"))
    warp = np.eye(2, 3, dtype=np.float32)
    try:
        _, warp = cv2.findTransformECC(cv2.GaussianBlur(g1, (5, 5), 0), cv2.GaussianBlur(g2, (5, 5), 0), warp,
                                       cv2.MOTION_EUCLIDEAN,
                                       (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-4), None, 5)
        if max(abs(warp[0, 2]), abs(warp[1, 2])) <= MAX_SHIFT * WORK_WIDTH:
            # ECC's warp maps before -> after; we want after -> before.
            candidates.append((np.linalg.inv(np.vstack([warp, [0, 0, 1]]).astype(np.float64)), "small shift"))
    except cv2.error:
        pass

    # Keep whichever lines the photos up best, judged by how well their edges (box
    # outlines, labels, shelf lines) fall on top of each other. Plain wall looks the
    # same however the photos are placed, so it's the edges that tell; and edges
    # don't care about a change of light.
    def edges(g):
        g = cv2.GaussianBlur(g, (3, 3), 0).astype(np.float32)
        e = cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1))
        return cv2.GaussianBlur(e, (5, 5), 0)  # a little blur, so near-misses still score
    e1 = edges(g1)

    def fit(M):
        warped = cv2.warpPerspective(g2, M, (w, h), flags=cv2.INTER_LINEAR)
        inside = cv2.warpPerspective(np.full(g2.shape, 255, np.uint8), M, (w, h), flags=cv2.INTER_NEAREST) > 0
        inside = cv2.erode(inside.astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
        if inside.mean() < 0.5:
            return -1.0
        a, b = e1[inside], edges(warped)[inside]
        if a.std() < 1e-3 or b.std() < 1e-3:
            return -1.0
        return float(np.corrcoef(a, b)[0, 1])
    scored = sorted(((fit(M), -i, M, how) for i, (M, how) in enumerate(candidates)), key=lambda c: (c[0], c[1]), reverse=True)
    best_fit, _, H, how = scored[0]
    if best_fit < MIN_EDGE_FIT:
        return None  # nothing lines the photos up: the camera moved too much (or the view changed)
    aligned = cv2.warpPerspective(after, H, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    covered = cv2.warpPerspective(np.full(after.shape[:2], 255, np.uint8), H, (w, h), flags=cv2.INTER_NEAREST)
    covered = cv2.erode(covered, np.ones((9, 9), np.uint8))  # ignore a thin strip along the new photo's edge
    return aligned, covered, H, how


def _detect(before_jpeg, after_jpeg, expected=None):
    """The comparison itself. Returns areas (as for taken_areas), the working images,
    the change mask, how the photos were lined up, and a short note when it gave up."""
    result = {"areas": None, "before": None, "after": None, "aligned": None, "mask": None,
              "alignment": "", "note": "", "method": "", "boxes": []}
    try:
        import cv2
        import numpy as np
    except ImportError:
        log.warning("OpenCV isn't installed, so red marks use the camera's coarse grid")
        result["note"] = "OpenCV isn't installed"
        return result

    before, after = _decode(cv2, np, before_jpeg), _decode(cv2, np, after_jpeg)
    if before is None or after is None:
        result["note"] = "a photo couldn't be read"
        return result
    result.update(before=before, after=after)
    lined_up = _align(cv2, np, before, after)
    if lined_up is None:
        result.update(areas=[], note="the camera moved too much to compare")
        return result
    aligned, covered, H, how = lined_up
    result["alignment"] = how
    agree = _agreement(cv2, np, before, aligned, covered)
    if agree < MIN_AGREE:
        result.update(areas=[], note=f"the camera's view changed too much to compare ({agree:.0%} matched)")
        return result

    # Undo the camera's automatic white balance and exposure, which differ from shot
    # to shot: scale each colour channel so its median matches the earlier photo.
    # (The median ignores the small part of the picture that really changed.)
    seen = covered > 0
    aligned = _match_colours(np, before, aligned, seen)
    result["aligned"] = aligned

    # Compare in Lab: L is brightness, a/b are colour.
    lab1 = cv2.cvtColor(cv2.GaussianBlur(before, (3, 3), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    lab2 = cv2.cvtColor(cv2.GaussianBlur(aligned, (3, 3), 0), cv2.COLOR_BGR2LAB).astype(np.float32)
    for c in range(3):  # whatever overall shift is left, per channel
        lab2[..., c] += np.median(lab1[..., c][seen]) - np.median(lab2[..., c][seen])
    l1, l2 = lab1[..., 0], lab2[..., 0]
    d_light = np.abs(l1 - l2)
    d_colour = np.sqrt(((lab1[..., 1:] - lab2[..., 1:]) ** 2).sum(axis=2))
    diff = np.maximum(d_light, d_colour * 1.6)
    diff[~seen] = 0  # parts only the earlier photo shows can't be compared

    # How grainy the photos are: most pixels didn't change, so the typical difference
    # is noise. Grainy (dim) photos need bigger differences before anything counts.
    middle = float(np.median(diff[seen]))
    spread = 1.4826 * float(np.median(np.abs(diff[seen] - middle)))
    strong_level = max(STRONG_DIFF, middle + 4.5 * spread)
    weak_level = max(WEAK_DIFF, middle + 2.2 * spread)

    # Strong changes start an area. Thin ones are dropped: after a camera move, objects
    # at different distances never line up exactly and leave outlines, while a taken
    # box leaves a solid patch. Weak changes are added only close to a strong one, so
    # noise can't link up across the picture.
    h, w = diff.shape
    thin = max(3, int(THIN_CHANGE * w)) | 1
    strong = cv2.morphologyEx((diff > strong_level).astype(np.uint8), cv2.MORPH_OPEN,
                              cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (thin, thin)))
    reach = max(3, int(GROW_REACH * w)) | 1
    near_strong = cv2.dilate(strong, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (reach, reach)))
    weak = ((diff > weak_level) & (near_strong > 0)).astype(np.uint8)
    count, labels = cv2.connectedComponents(weak | strong, connectivity=8)
    keep = np.zeros(count, bool)
    keep[np.unique(labels[strong > 0])] = True
    keep[0] = False
    mask = keep[labels].astype(np.uint8) * 255
    result["mask"] = mask

    # With the box model: the boxes in the earlier photo that are gone from their spot.
    if expected:
        import box_detect
        gone, checked = box_detect.taken_boxes(before, aligned, covered, expected, mask)
        result["boxes"] = checked
        if gone:
            result["method"] = "boxes"
            result["areas"] = _to_after(cv2, np, gone, H, after)
            return result
    if cv2.countNonZero(mask) > MAX_CHANGED_SHARE * cv2.countNonZero(covered):
        result.update(areas=[], note="most of the picture changed (lighting?), so no marks")
        return result
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (7, 7)))

    # Edges, to tell a shadow (edges kept, just darker) from a taken box (edges gone).
    def edges(l):
        return cv2.magnitude(cv2.Sobel(l, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(l, cv2.CV_32F, 0, 1, ksize=3))
    e1, e2 = edges(l1), edges(l2)

    rects = []
    for contour in cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]:
        if cv2.contourArea(contour) < MIN_AREA_SHARE * w * h:
            continue
        x, y, cw, ch = cv2.boundingRect(contour)
        if _still_there(np, e1[y:y + ch, x:x + cw], e2[y:y + ch, x:x + cw], d_colour[y:y + ch, x:x + cw]):
            continue
        rects.append([x, y, x + cw, y + ch])
    rects = _merge_close(rects, MERGE_GAP * w)
    g_before = cv2.cvtColor(before, cv2.COLOR_BGR2GRAY).astype(np.float32)
    g_after = cv2.cvtColor(aligned, cv2.COLOR_BGR2GRAY).astype(np.float32)
    if expected:
        rects = _join_pieces(rects, expected, PIECE_GAP * w)
        # Boxes taken side by side leave one joined area: split it where the boxes met.
        rects = _split_at_box_sides(cv2, np, g_before, mask, rects, expected)
    # A box that rested on another hid part of it; once taken, that part shows and
    # counts as changed. Cut it off so the mark covers only the emptied spot.
    rects = [_cut_box_underneath(cv2, np, g_before, g_after, lab2, r) for r in rects]
    # One taken box is never this big; several taken together can be.
    biggest = min(MAX_TOTAL_SHARE, MAX_AREA_SHARE * max(1, expected or 1)) * w * h
    rects = [r for r in rects if (r[2] - r[0]) * (r[3] - r[1]) <= biggest]
    rects.sort(key=lambda r: -(r[2] - r[0]) * (r[3] - r[1]))

    result["method"] = "changes"
    result["areas"] = _to_after(cv2, np, rects, H, after)
    return result


def _to_after(cv2, np, rects, H, after):
    """Rectangles in the earlier photo's pixels, as 0-1000 boxes on the NEW photo
    (the one the dashboard draws marks on)."""
    to_after = np.linalg.inv(H)
    ah, aw = after.shape[:2]
    areas = []
    for x0, y0, x1, y1 in rects:
        pts = cv2.perspectiveTransform(np.float32([[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]]), to_after)[0]
        ax0, ay0 = max(0.0, pts[:, 0].min()), max(0.0, pts[:, 1].min())
        ax1, ay1 = min(float(aw), pts[:, 0].max()), min(float(ah), pts[:, 1].max())
        if ax1 - ax0 >= 2 and ay1 - ay0 >= 2:
            areas.append([int(ax0 * 1000 / aw), int(ay0 * 1000 / ah), -int(-ax1 * 1000 // aw), -int(-ay1 * 1000 // ah)])
    return areas


def _agreement(cv2, np, before, aligned, covered):
    """Share (0-1) of the picture's detailed areas that look the same in both photos
    once lined up. Lining up only needs part of the picture to fit; this checks the
    rest does too, so a different view (or a badly lined-up one) isn't compared."""
    def edges(img):
        g = cv2.GaussianBlur(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (3, 3), 0).astype(np.float32)
        return cv2.GaussianBlur(cv2.magnitude(cv2.Sobel(g, cv2.CV_32F, 1, 0), cv2.Sobel(g, cv2.CV_32F, 0, 1)), (7, 7), 0)
    e1, e2 = edges(before), edges(aligned)
    h, w = e1.shape
    scores = []
    for ty in range(6):
        for tx in range(8):
            ys, xs = slice(ty * h // 6, (ty + 1) * h // 6), slice(tx * w // 8, (tx + 1) * w // 8)
            a, b = e1[ys, xs], e2[ys, xs]
            if (covered[ys, xs] > 0).mean() < 0.9 or a.std() < 4 or b.std() < 1e-3:
                continue  # not in the new photo, or plain (a wall tells nothing)
            scores.append(float(np.corrcoef(a.ravel(), b.ravel())[0, 1]))
    if len(scores) < 6:
        return 1.0  # too few detailed areas to judge: let the other checks decide
    return sum(s > 0.3 for s in scores) / len(scores)


def _match_colours(np, before, after, region):
    """`after` with each colour channel scaled so its median (within `region`) matches `before`'s."""
    out = after.astype(np.float32)
    for c in range(3):
        ref, cur = float(np.median(before[..., c][region])), float(np.median(after[..., c][region]))
        if cur >= 4:  # a nearly black channel can't be scaled sensibly
            out[..., c] *= ref / cur
    return np.clip(out, 0, 255).astype(np.uint8)


def _still_there(np, edges_before, edges_after, colour_change):
    """True if whatever was in an area is still there, only lit differently or in shadow.

    A taken box takes its edges (outline, label text) with it; a shadow or a change
    of light leaves them where they were."""
    a, b = edges_before.ravel(), edges_after.ravel()
    if a.std() < 1e-3 or b.std() < 1e-3:
        return False  # a plain area: nothing to go on, so treat it as a real change
    match = float(np.corrcoef(a, b)[0, 1])
    return match >= SAME_EDGE_MATCH or (match >= SHADOW_EDGE_MATCH and colour_change.mean() < SHADOW_MAX_COLOUR)


def _cut_box_underneath(cv2, np, g_before, g_after, lab_after, rect):
    """Trims the bottom of a mark that covers part of a box the taken one rested on.

    Two things must both hold, in the new photo:
      - a horizontal edge runs across the mark that wasn't there before (the top
        edge of the box underneath, which the taken box hid), and
      - below that edge, the picture carries on smoothly across the mark's bottom
        border into what's under the mark (the same box continues).
    Then the mark ends at that edge. Otherwise it's left as it is."""
    x0, y0, x1, y1 = rect
    h = g_after.shape[0]
    height = y1 - y0
    band = max(3, height // 15)
    if height < 20 or x1 - x0 < 10 or y1 + band > h:
        return rect
    # Does the picture carry on across the bottom border? Compare the colour just
    # inside the mark with just below it, in the new photo.
    inside = lab_after[y1 - band:y1, x0:x1].reshape(-1, 3).mean(axis=0)
    below = lab_after[y1:y1 + band, x0:x1].reshape(-1, 3).mean(axis=0)
    if float(np.linalg.norm(inside - below)) > CONTINUES_DIFF:
        return rect
    # The strongest horizontal edge in the new photo that the old photo didn't have,
    # in the lower part of the mark (the emptied spot is always above it).
    def row_edges(g):
        sobel = np.abs(cv2.Sobel(g[y0:y1, x0:x1], cv2.CV_32F, 0, 1, ksize=3))
        # an edge across the mark, not a single spot: the median along the row
        return cv2.blur(np.median(sobel, axis=1).reshape(-1, 1), (1, 3)).ravel()
    new_edges = row_edges(g_after) - row_edges(g_before)
    start = int(height * 0.25)  # keep at least the top quarter
    search = new_edges[start:height - band]
    if search.size == 0:
        return rect
    cut = start + int(np.argmax(search))
    if search.max() < NEW_EDGE_STRENGTH:
        return rect
    return [x0, y0, x1, y0 + cut]


def _split_at_box_sides(cv2, np, g_before, mask, rects, expected):
    """While there are fewer areas than boxes taken, splits the widest area at the
    strongest vertical line running its full height in the EARLIER photo: the sides
    of two boxes that stood next to each other. Each part is then shrunk to the
    changed pixels inside it. Stops when no such line is clear."""
    rects = [list(r) for r in rects]
    while 0 < len(rects) < expected:
        rects.sort(key=lambda r: -(r[2] - r[0]))
        x0, y0, x1, y1 = rects[0]
        width = x1 - x0
        if width < 30 or y1 - y0 < 15:
            break
        sobel = np.abs(cv2.Sobel(g_before[y0:y1, x0:x1], cv2.CV_32F, 1, 0, ksize=3))
        # a box side runs the whole height; letters and pictures don't, so take the median down each column
        profile = cv2.blur(np.median(sobel, axis=0).reshape(1, -1), (3, 1)).ravel()
        lo, hi = int(width * 0.2), int(width * 0.8)
        col = lo + int(np.argmax(profile[lo:hi]))
        if profile[col] < SPLIT_EDGE or profile[col] < 2.5 * max(float(np.median(profile)), 1.0):
            break
        parts = []
        for px0, px1 in ((x0, x0 + col), (x0 + col, x1)):
            ys, xs = np.nonzero(mask[y0:y1, px0:px1])
            if len(xs) == 0:
                continue
            parts.append([px0 + int(xs.min()), y0 + int(ys.min()), px0 + int(xs.max()) + 1, y0 + int(ys.max()) + 1])
        if len(parts) < 2:
            break
        rects = parts + rects[1:]
    return rects


def _join_pieces(rects, expected, max_gap):
    """Joins the closest pair of rectangles, again and again, while there are more than
    `expected` and the closest pair is at most `max_gap` apart."""
    def gap(a, b):
        dx = max(0, max(a[0], b[0]) - min(a[2], b[2]))
        dy = max(0, max(a[1], b[1]) - min(a[3], b[3]))
        return max(dx, dy)
    rects = [list(r) for r in rects]
    while len(rects) > expected:
        pairs = [(gap(rects[i], rects[j]), i, j) for i in range(len(rects)) for j in range(i + 1, len(rects))]
        g, i, j = min(pairs)
        if g > max_gap:
            break
        a, b = rects[i], rects[j]
        rects[i] = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
        del rects[j]
    return rects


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
