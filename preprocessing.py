import math

import cv2
import numpy as np
from PIL import Image, ImageDraw


MAX_PIXELS = 25_000_000
PREPARATION_VERSION = "crop-first-4"


def _rgb(image):
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("Image trop grande pour la préparation (25 millions de pixels maximum).")
    return np.asarray(image.convert("RGB"))


def _binary(rgb):
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    return cv2.adaptiveThreshold(gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                 cv2.THRESH_BINARY_INV, 31, 12)


def _ordered(points):
    points = np.asarray(points, dtype=np.float32).reshape(4, 2)
    centre = points.mean(axis=0)
    order = np.argsort(np.arctan2(points[:, 1] - centre[1], points[:, 0] - centre[0]))
    points = points[order]
    return np.roll(points, -int(np.argmin(points.sum(axis=1))), axis=0)


def suggest_corners(image):
    """Propose une enveloppe de feuille/grilles ; retourne None si incertaine."""
    rgb = _rgb(image)
    scale = min(1, 1400 / max(image.size))
    work = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else rgb
    height, width = work.shape[:2]
    contours, _ = cv2.findContours(_binary(work), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    sheets, grids = [], []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < width * height * .08:
            continue
        hull = cv2.convexHull(contour)
        polygon = cv2.approxPolyDP(hull, .02 * cv2.arcLength(hull, True), True)
        if len(polygon) != 4 or not cv2.isContourConvex(polygon):
            continue
        x, y, w, h = cv2.boundingRect(polygon)
        if w < width * .2 or h < height * .3:
            continue
        grids.append(polygon)
        if area > width * height * .65:
            sheets.append((area, polygon))
    selected = max(sheets, key=lambda item: item[0])[1] if sheets else None
    if selected is None and len(grids) >= 2:
        hull = cv2.convexHull(np.concatenate(grids))
        candidate = cv2.approxPolyDP(hull, .025 * cv2.arcLength(hull, True), True)
        if len(candidate) == 4 and cv2.contourArea(candidate) > width * height * .5:
            selected = candidate
    if selected is None:
        return None
    points = _ordered(selected)
    # Une petite marge protège les bordures des grilles détectées.
    centre = points.mean(axis=0)
    points = centre + (points - centre) * 1.015
    points[:, 0] = np.clip(points[:, 0], 0, width - 1)
    points[:, 1] = np.clip(points[:, 1], 0, height - 1)
    return [(round(float(x) * 100 / (width - 1), 2),
             round(float(y) * 100 / (height - 1), 2)) for x, y in points]


def rectify(image, corners, *, crop_to_corners=False):
    """Redresse les coins HG, HD, BD, BG ; découpe uniquement si demandée."""
    rgb = _rgb(image)
    points = np.asarray(corners, dtype=np.float32)
    if points.shape != (4, 2) or not np.isfinite(points).all() or np.any(points < 0) or np.any(points > 100):
        raise ValueError("Les quatre coins doivent avoir des coordonnées comprises entre 0 et 100 %.")
    points *= np.array([image.width - 1, image.height - 1], dtype=np.float32) / 100
    contour = points.reshape(-1, 1, 2)
    signed_area = cv2.contourArea(contour, oriented=True)
    if not cv2.isContourConvex(contour) or signed_area < image.width * image.height * .03:
        raise ValueError("Coins invalides : utilisez l'ordre haut gauche, haut droit, bas droit, bas gauche, sans croisement.")
    width = int(round(max(np.linalg.norm(points[1] - points[0]), np.linalg.norm(points[2] - points[3])))) + 1
    height = int(round(max(np.linalg.norm(points[3] - points[0]), np.linalg.norm(points[2] - points[1])))) + 1
    if min(width, height) < 32 or width * height > MAX_PIXELS:
        raise ValueError("Dimensions de redressement invalides ou trop grandes.")
    target = np.float32([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]])
    matrix = cv2.getPerspectiveTransform(points, target)
    if crop_to_corners:
        result = cv2.warpPerspective(rgb, matrix, (width, height), flags=cv2.INTER_CUBIC,
                                     borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
        return Image.fromarray(result)
    # Le contour proposé guide la perspective, mais ne doit pas devenir une
    # découpe : une grille peut dépasser son enveloppe quadrilatérale approchée.
    source_frame = np.float32([[0, 0], [image.width - 1, 0],
                              [image.width - 1, image.height - 1], [0, image.height - 1]])
    denominators = source_frame @ matrix[2, :2] + matrix[2, 2]
    if np.any(np.abs(denominators) < 1e-6) or denominators.min() * denominators.max() <= 0:
        raise ValueError("Redressement trop extrême pour conserver la photo entière : ajustez les coins.")
    transformed = cv2.perspectiveTransform(source_frame.reshape(-1, 1, 2), matrix).reshape(-1, 2)
    if not np.isfinite(transformed).all():
        raise ValueError("Redressement invalide : ajustez les coins.")
    left, top = np.floor(transformed.min(axis=0)) - 2
    right, bottom = np.ceil(transformed.max(axis=0)) + 2
    width, height = int(right - left + 1), int(bottom - top + 1)
    if min(width, height) < 32 or width * height > MAX_PIXELS or max(width, height) > 25000:
        raise ValueError("La photo redressée serait trop grande : ajustez les coins.")
    translation = np.array([[1, 0, -left], [0, 1, -top], [0, 0, 1]], dtype=float)
    result = cv2.warpPerspective(rgb, translation @ matrix, (width, height), flags=cv2.INTER_CUBIC,
                                 borderMode=cv2.BORDER_CONSTANT, borderValue=(255, 255, 255))
    return Image.fromarray(result)


def suggest_local_masks(image):
    """Propositions géométriques pour une grille libellé/U.M/LOCAL/QUANTITÉ.

    Cette fonction ne lit pas les en-têtes : les propositions doivent être
    vérifiées. Elle ne découpe ni ne réassemble les tableaux.
    """
    rgb = _rgb(image)
    height, width = rgb.shape[:2]
    binary = _binary(rgb)
    lines = cv2.HoughLinesP(binary, 1, np.pi / 1800, threshold=max(30, height // 10),
                            minLineLength=max(30, height // 4), maxLineGap=max(6, height // 25))
    if lines is None:
        return []
    segments = []
    for x1, y1, x2, y2 in lines.reshape(-1, 4):
        if abs(y2 - y1) >= height * .25 and abs(x2 - x1) <= abs(y2 - y1) * .10:
            ys = np.arange(min(y1, y2), max(y1, y2) + 1)
            xs = np.rint(x1 + (ys - y1) * (x2 - x1) / (y2 - y1)).astype(int)
            valid = (xs >= 0) & (xs < width)
            ys, xs = ys[valid], xs[valid]
            if not len(xs):
                continue
            support = np.maximum.reduce([binary[ys, np.clip(xs + delta, 0, width - 1)] for delta in (-1, 0, 1)])
            # Les lettres répétées de U.M ne doivent pas devenir de fausses bordures.
            if np.mean(support > 0) < .85:
                continue
            centre_x = x1 + (height / 2 - y1) * (x2 - x1) / (y2 - y1)
            segments.append((float(centre_x), int(min(y1, y2)), int(max(y1, y2))))
    groups = []
    for x, top, bottom in sorted(segments):
        if groups and x - groups[-1][0] < max(3, width * .006):
            old_x, old_top, old_bottom, count = groups[-1]
            groups[-1] = ((old_x * count + x) / (count + 1), min(old_top, top), max(old_bottom, bottom), count + 1)
        else:
            groups.append((x, top, bottom, 1))
    masks = []
    for i in range(1, len(groups) - 3):
        label_left, unit_left, local_left, quantity_left, table_right = groups[i - 1:i + 4]
        gaps = [local_left[0] - unit_left[0], quantity_left[0] - local_left[0], table_right[0] - quantity_left[0]]
        if min(gaps) < max(8, width * .018) or max(gaps) > width * .15 or max(gaps) > min(gaps) * 4:
            continue
        if unit_left[0] - label_left[0] < max(gaps) * 2:
            continue
        top = max(group[1] for group in [unit_left, local_left, quantity_left, table_right])
        bottom = min(group[2] for group in [unit_left, local_left, quantity_left, table_right])
        if bottom - top < height * .3:
            continue
        top = min(local_left[1], quantity_left[1])
        bottom = max(local_left[2], quantity_left[2])
        masks.append({"Gauche (%)": round((local_left[0] + 2) * 100 / width, 2),
                      "Droite (%)": round((quantity_left[0] - 2) * 100 / width, 2),
                      "Haut (%)": round(top * 100 / height, 2),
                      "Bas (%)": round(bottom * 100 / height, 2)})
    return masks[:4]


def mask_local_columns(image, masks):
    """Blanchit les zones sélectionnées en conservant les longues lignes de grille."""
    rgb = _rgb(image).copy()
    height, width = rgb.shape[:2]
    binary = _binary(rgb)
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN,
                                  cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, width // 20), 1)))
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN,
                                cv2.getStructuringElement(cv2.MORPH_RECT, (1, max(15, height // 15))))
    grid = cv2.dilate(cv2.bitwise_or(horizontal, vertical), np.ones((3, 3), np.uint8)) > 0
    selected = np.zeros((height, width), dtype=bool)
    for mask in masks:
        try:
            left, right, top, bottom = [float(mask[key]) for key in ("Gauche (%)", "Droite (%)", "Haut (%)", "Bas (%)")]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError("Renseignez les quatre limites de chaque zone de masquage.") from exc
        if not all(math.isfinite(value) for value in (left, right, top, bottom)) or not (0 <= left < right <= 100 and 0 <= top < bottom <= 100):
            raise ValueError("Chaque masque doit avoir des limites ordonnées entre 0 et 100 %.")
        x1, x2 = round(left * width / 100), round(right * width / 100)
        y1, y2 = round(top * height / 100), round(bottom * height / 100)
        if x2 <= x1 or y2 <= y1:
            raise ValueError("Une zone de masquage est trop petite.")
        selected[y1:y2, x1:x2] = True
    rgb[selected & ~grid] = 255
    return Image.fromarray(rgb)


def draw_guides(image, corners=None, masks=None):
    """Aperçu de réglage uniquement : les guides ne sont jamais envoyés à l'IA."""
    result = image.convert("RGB").copy()
    draw = ImageDraw.Draw(result)
    if corners is not None:
        points = [(round(x * (image.width - 1) / 100), round(y * (image.height - 1) / 100)) for x, y in corners]
        draw.line(points + points[:1], fill="#e8751a", width=max(2, image.width // 400))
        for number, (x, y) in enumerate(points, 1):
            draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill="#e8751a")
            draw.text((x + 5, y + 4), str(number), fill="#d34e00")
    for mask in masks or []:
        draw.rectangle((mask["Gauche (%)"] * image.width / 100, mask["Haut (%)"] * image.height / 100,
                        mask["Droite (%)"] * image.width / 100, mask["Bas (%)"] * image.height / 100),
                       outline="#e34a42", width=max(2, image.width // 400))
    return result
