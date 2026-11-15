import base64
from io import BytesIO
from pathlib import Path

import streamlit as st


_ASSETS = Path(__file__).parent / "ui"
_EDITOR = st.components.v2.component(
    "document_image_editor",
    html='''<div class="toolbar"><button data-tool="add">Ajouter une zone</button>
    <button data-tool="delete">Supprimer la zone sélectionnée</button>
    <button data-tool="reset">Réinitialiser</button><span class="spacer"></span>
    <button data-tool="out" aria-label="Réduire le zoom">−</button>
    <span class="zoom">100 %</span><button data-tool="in" aria-label="Agrandir le zoom">+</button></div>
    <p class="instructions" aria-live="polite"></p>
    <div class="viewport"><svg role="group" aria-label="Éditeur de l'image" tabindex="0"
      viewBox="0 0 100 100" preserveAspectRatio="none"><image x="0" y="0" width="100" height="100" preserveAspectRatio="none"/>
      <g class="overlay"></g></svg></div>''',
    css=(_ASSETS / "image_editor.css").read_text(encoding="utf-8"),
    js=(_ASSETS / "image_editor.js").read_text(encoding="utf-8"),
)


def edit_regions(image, regions, *, mode, key):
    """Renvoie des coins ou des rectangles en pourcentages, après interaction."""
    output = BytesIO()
    thumbnail = image.copy()
    thumbnail.thumbnail((1400, 1400))
    thumbnail.save(output, format="PNG")
    stored = st.session_state.get(key, {})
    current = stored.get("regions", regions)
    result = _EDITOR(
        data={"image": "data:image/png;base64," + base64.b64encode(output.getvalue()).decode("ascii"),
              "ratio": thumbnail.width / thumbnail.height, "mode": mode,
              "regions": current, "initial": regions, "editor_id": key},
        default={"regions": regions}, key=key, on_regions_change=lambda: None,
    )
    value = result.get("regions", regions)
    if not isinstance(value, list) or len(value) > 8:
        raise ValueError("Réglage d'image invalide.")
    return value


def edit_corners(image, corners, *, key):
    return edit_regions(image, [list(point) for point in corners], mode="corners", key=key)


def edit_masks(image, masks, *, key):
    regions = [[mask["Gauche (%)"], mask["Haut (%)"], mask["Droite (%)"], mask["Bas (%)"]] for mask in masks]
    edited = edit_regions(image, regions, mode="masks", key=key)
    try:
        return [{"Gauche (%)": left, "Droite (%)": right, "Haut (%)": top, "Bas (%)": bottom}
                for left, top, right, bottom in edited]
    except (TypeError, ValueError) as exc:
        raise ValueError("Zone de masquage invalide.") from exc
