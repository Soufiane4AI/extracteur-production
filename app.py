from io import BytesIO, StringIO
from copy import deepcopy
from decimal import Decimal
import csv
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4
import warnings

from PIL import Image, ImageOps, UnidentifiedImageError
import pandas as pd
import pypdfium2 as pdfium
import streamlit as st

from vision import ExtractionError, extract_products, validate_extraction
from calculations import calculate_product
from preprocessing import PREPARATION_VERSION, suggest_corners, rectify, suggest_local_masks, mask_local_columns
from image_editor import edit_corners, edit_masks


MAX_FILE_BYTES = 20 * 1024 * 1024
FORMATS = {"JPEG": ("image/jpeg", {".jpg", ".jpeg"}), "PNG": ("image/png", {".png"})}


def make_row(row):
    quantity = deepcopy(row["quantity"])
    return {"id": uuid4().hex, "label": row["label"], "quantity": quantity,
            "raw": quantity["raw"] or "", "status": quantity["status"], "changed": False,
            "label_changed": False}


def make_product(product):
    return {"id": uuid4().hex, "product_name": product["product_name"], "unit": product["unit"],
            "total": make_row(product["total"]),
            "categories": [make_row(row) for row in product["categories"]],
            "loss": make_row(product["loss"]) if product["loss"] is not None else None,
            "warnings": deepcopy(product["warnings"]), "revision": 0,
            "name_changed": False, "unit_changed": False}


def empty_row():
    return {"label": "", "quantity": {"raw": None, "value": None, "status": "unreadable"}}


def make_draft(data):
    products, hidden = [], []
    for product in data["products"]:
        def is_dash(row):
            if row is None:
                return False
            quantity = row["quantity"]
            return quantity["value"] is None and (quantity["raw"] or "").strip() in {"-", "–", "—", "−"}
        (hidden if is_dash(product["total"]) and is_dash(product["loss"]) else products).append(make_product(product))
    return {"products": products, "hidden_products": hidden, "warnings": deepcopy(data["warnings"])}


def parse_quantity(raw):
    """Convertit un nombre simple dont le point ou la virgule est décimal."""
    text = raw.strip()
    if not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", text):
        raise ValueError("Saisissez un nombre simple avec une virgule ou un point décimal.")
    if "." not in text and "," not in text:
        return int(text)
    number = float(text.replace(",", "."))
    if not math.isfinite(number):
        raise ValueError("La quantité doit être un nombre fini.")
    return int(number) if number.is_integer() else number


def row_result(row):
    if not row["changed"]:
        quantity = deepcopy(row["quantity"])
    elif row["status"] == "blank":
        quantity = {"raw": None, "value": None, "status": "blank"}
    elif row["status"] == "unreadable":
        quantity = {"raw": row["raw"] or None, "value": None, "status": "unreadable"}
    else:
        try:
            value = parse_quantity(row["raw"])
        except ValueError as exc:
            raise ValueError(f"Ligne {row['label'] or 'sans libellé'} : {exc}") from exc
        quantity = {"raw": row["raw"], "value": value, "status": "readable"}
    return {"label": row["label"], "quantity": quantity}


def total_percentages(ratios):
    """Additionne les pourcentages affichés, en signalant les valeurs manquantes."""
    values = [Decimal(f"{ratio:.3f}") * 100 for ratio in ratios if ratio is not None]
    complete = len(values) == len(ratios)
    return (sum(values, Decimal(0)) if values or complete else None), complete


def draft_result(draft):
    products = []
    for product in draft["products"]:
        warnings = deepcopy(product["warnings"])
        if product["loss"] is None and not any("incomplet" in w.lower() for w in warnings):
            warnings.append("Groupe incomplet : aucune ligne PERTE identifiable.")
        result = {"product_name": product["product_name"], "unit": product["unit"],
                  "total": row_result(product["total"]),
                  "categories": [row_result(row) for row in product["categories"]],
                  "loss": row_result(product["loss"]) if product["loss"] is not None else None,
                  "warnings": warnings}
        for row in [result["total"], *result["categories"], *([result["loss"]] if result["loss"] else [])]:
            if row["quantity"]["status"] == "unreadable":
                warning = f"Quantité illisible à vérifier : {row['label'] or 'ligne sans libellé'}."
                if warning not in warnings:
                    warnings.append(warning)
        products.append(result)
    data = validate_extraction({"products": products, "warnings": deepcopy(draft["warnings"])})
    for original, result in zip(draft["products"], data["products"]):
        calculation = original.get("calculation")
        if calculation is None:
            result["calculation"] = None
            continue
        gross = calculation["gross"]
        gross_value = int(gross) if gross.as_tuple().exponent >= 0 else float(gross)
        ratios = [float(f"{ratio:.3f}") if ratio is not None else None
                  for ratio in calculation["category_ratios"]]
        if not all(isinstance(value, int) or math.isfinite(value)
                   for value in [gross_value, *[ratio for ratio in ratios if ratio is not None]]):
            raise ValueError("Le résultat du calcul est trop grand pour être exporté.")
        percent_total, complete = total_percentages(calculation["category_ratios"])
        result["calculation"] = {"brut": gross_value, "ratios_categories": ratios,
                                 "pourcentages_categories": [round(ratio * 100, 2) if ratio is not None else None for ratio in ratios],
                                 "total_pourcentages": float(percent_total) if percent_total is not None else None,
                                 "total_pourcentages_complet": complete}
    return data


def make_csv(data):
    """Crée un tableau CSV à partir des groupes validés, dans leur ordre."""
    output = StringIO(newline="")
    writer = csv.writer(output, delimiter=";", lineterminator="\r\n")
    writer.writerow(["Type", "Libellé", "Quantité", "Résultat", "Pourcentage"])
    for product in data["products"]:
        calculation = product["calculation"]
        ratios = calculation["ratios_categories"] if calculation is not None else [None] * len(product["categories"])
        writer.writerow(["TOTAL", product["total"]["label"], product["total"]["quantity"]["raw"], "", ""])
        for row, ratio in zip(product["categories"], ratios):
            writer.writerow(["CATÉGORIE", row["label"], row["quantity"]["raw"],
                             f"{ratio:.3f}".replace(".", ",") if ratio is not None else "",
                             f"{ratio * 100:.2f}".replace(".", ",") if ratio is not None else ""])
        if product["loss"] is not None:
            writer.writerow(["PERTE", product["loss"]["label"], product["loss"]["quantity"]["raw"], "", ""])
        if calculation is not None:
            writer.writerow(["NET", "NET", str(calculation["brut"]).replace(".", ","), "", ""])
            total = calculation["total_pourcentages"]
            label = "TOTAL POURCENTAGES" if calculation["total_pourcentages_complet"] else "TOTAL POURCENTAGES (partiel)"
            writer.writerow(["TOTAL POURCENTAGES", label, "", "", f"{total:.2f}".replace(".", ",") if total is not None else ""])
    return output.getvalue().encode("utf-8-sig")


def prepare_document(file_bytes: bytes, filename: str):
    """Prépare une image ou la page unique d'un PDF pour l'extraction."""
    if Path(filename).suffix.lower() != ".pdf":
        return prepare_image(file_bytes, filename)
    if not file_bytes:
        raise ValueError("Le fichier PDF est vide. Choisissez un document valide.")
    if len(file_bytes) > MAX_FILE_BYTES:
        raise ValueError("Le fichier PDF dépasse la limite de 20 Mo.")
    try:
        with pdfium.PdfDocument(file_bytes) as document:
            if len(document) != 1:
                raise ValueError("Le PDF doit contenir une seule page.")
            page = document[0]
            try:
                width, height = page.get_size()
                scale = 2.5
                if not (math.isfinite(width) and math.isfinite(height) and width > 0 and height > 0):
                    raise ValueError("Les dimensions de la page PDF sont invalides.")
                if math.ceil(width * scale) * math.ceil(height * scale) > 25_000_000:
                    raise ValueError("La page PDF est trop grande pour être traitée. Réduisez ses dimensions.")
                bitmap = page.render(scale=scale)
                try:
                    preview = bitmap.to_pil().convert("RGB")
                    output = BytesIO()
                    preview.save(output, format="PNG")
                finally:
                    bitmap.close()
            finally:
                page.close()
    except (pdfium.PdfiumError, OSError) as exc:
        raise ValueError("Impossible de lire ce PDF : il est invalide, corrompu ou protégé par un mot de passe.") from exc
    return preview, output.getvalue(), "image/png"


def prepare_image(image_bytes: bytes, filename: str):
    """Vérifie l'image et prépare une copie orientée pour l'étape Vision."""
    if not image_bytes:
        raise ValueError("Le fichier est vide. Choisissez une photo valide.")
    if len(image_bytes) > MAX_FILE_BYTES:
        raise ValueError("La photo dépasse la limite de 20 Mo.")

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(image_bytes)) as source:
                image_format = source.format
                if image_format not in FORMATS or Path(filename).suffix.lower() not in FORMATS[image_format][1]:
                    raise ValueError("Le fichier doit être une image JPEG ou PNG correspondant à son extension.")
                source.verify()
            with Image.open(BytesIO(image_bytes)) as source:
                source.load()
                orientation = source.getexif().get(274, 1)
                preview = ImageOps.exif_transpose(source)
                width, height = preview.size
                if width < 1 or height < 1:
                    raise ValueError("Les dimensions de la photo sont invalides.")
                prepared_bytes = image_bytes
                if orientation != 1:
                    output = BytesIO()
                    options = {"quality": 95} if image_format == "JPEG" else {}
                    preview.save(output, format=image_format, **options)
                    prepared_bytes = output.getvalue()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise ValueError("Impossible de lire cette photo : le fichier est invalide, corrompu ou trop grand.") from exc

    return preview, prepared_bytes, FORMATS[image_format][0]


def preparation_controls(image, source_hash):
    """Cadrage puis masquage sur la même image ; aucune extraction à ce stade."""
    state = st.session_state.get("preparation_work", {})
    if state.get("source") != source_hash:
        with st.spinner("Repérage des contours et des grilles..."):
            state = {"source": source_hash, "corners": suggest_corners(image)}
        st.session_state["preparation_work"] = state
    corners = None
    crop_to_corners = False
    if st.checkbox("Cadrer et redresser la perspective", value=True, key=f"perspective_{source_hash}"):
        suggested = state["corners"]
        if suggested is None:
            st.info("Aucun contour fiable détecté. Ajustez les quatre coins ci-dessous, ou désactivez le redressement.")
        with st.expander("Vérifier ou ajuster les quatre coins"):
            base = suggested or [(0, 0), (100, 0), (100, 100), (0, 100)]
            corners = edit_corners(image, base, key=f"corner_canvas_{source_hash}")
        crop_to_corners = not st.checkbox("Conserver aussi l'extérieur du cadre orange", value=False, key=f"keep_outside_{source_hash}")
        if crop_to_corners:
            st.caption("Seul l'intérieur du cadre orange sera préparé et extrait. Incluez l'en-tête et toutes les lignes du tableau souhaité.")
        else:
            st.caption("Toute la photo est conservée : ses bords peuvent rester inclinés autour des tableaux redressés.")
        rectified = rectify(image, corners, crop_to_corners=crop_to_corners)
    else:
        rectified = image.copy()
    st.caption(f"Image utilisée pour le masquage : {rectified.width} × {rectified.height} pixels")
    geometry_hash = hashlib.sha256(json.dumps([PREPARATION_VERSION, source_hash, corners, crop_to_corners]).encode("utf-8")).hexdigest()
    if state.get("geometry") != geometry_hash:
        with st.spinner("Repérage des colonnes candidates..."):
            state["geometry"] = geometry_hash
            state["masks"] = suggest_local_masks(rectified)
    masks = []
    if st.checkbox("Masquer les colonnes LOCAL", value=True, key=f"mask_enabled_{source_hash}"):
        st.caption("Les zones LOCAL sont proposées uniquement sur l'image cadrée ci-dessous. Ajustez les zones rouges à la souris pour couvrir LOCAL et jamais QUANTITÉ.")
        masks = edit_masks(rectified, state["masks"], key=f"mask_canvas_{geometry_hash}")
        if not masks:
            raise ValueError("Aucune zone LOCAL sélectionnée. Tracez une zone sur l'image ou désactivez le masquage.")
    prepared = mask_local_columns(rectified, masks)
    st.image(prepared, caption="Image finale envoyée à l'extracteur — zone cadrée et masquée" if crop_to_corners
             else "Image finale envoyée à l'extracteur — photo complète préparée")
    output = BytesIO()
    prepared.save(output, format="PNG")
    prepared_bytes = output.getvalue()
    identity = hashlib.sha256(json.dumps([PREPARATION_VERSION, source_hash, corners, crop_to_corners, masks], sort_keys=True).encode("utf-8")).hexdigest()
    checked = st.checkbox("J'ai vérifié l'image préparée : toutes les quantités sont visibles", key=f"checked_{identity}")
    st.caption("Modifier ces réglages efface les résultats et les corrections de l'extraction précédente. La préparation ne lit ni ne réécrit les chiffres.")
    return prepared_bytes, identity, checked


st.set_page_config(page_title="Extracteur de production", page_icon="📋", layout="wide")
st.markdown("""
<style>
    .stApp { background: #f5f6f2; color: #20342e; }
    [data-testid="stHeader"] { background: rgba(245, 246, 242, .92); }
    [data-testid="stMainBlockContainer"] { max-width: 1120px; padding-top: 6rem; padding-bottom: 5rem; }
    h1, h2, h3 { color: #18372f !important; letter-spacing: -.035em; }
    h1 { font-weight: 750 !important; line-height: 1.08 !important; }
    h2, h3 { margin-top: .3rem !important; }
    .brand-bar { display: flex; align-items: center; gap: .8rem; margin-bottom: 1.9rem;
        background: #163f33; border-radius: 14px; padding: .75rem 1rem; width: fit-content; }
    .brand-icon { display: grid; place-items: center; width: 34px; height: 34px;
        border-radius: 11px; color: white; background: #1a5948; font-size: 17px; font-weight: 700; }
    .brand-name { color: #fff !important; font-size: 1rem; font-weight: 800; letter-spacing: .06em; }
    .hero-kicker { display: inline-block; color: #28715b; background: #e1eee6;
        border: 1px solid #cee3d5; border-radius: 999px; padding: .35rem .75rem;
        font-size: .72rem; font-weight: 750; letter-spacing: .08em; text-transform: uppercase; }
    .hero-copy { max-width: 660px; color: #607169; font-size: 1.04rem; line-height: 1.65; margin: -.2rem 0 1.5rem; }
    .steps { display: flex; flex-wrap: wrap; gap: .6rem; margin: .2rem 0 1.65rem; }
    .step { color: #426358; background: #fff; border: 1px solid #dfe8df; border-radius: 999px;
        padding: .45rem .8rem; font-size: .78rem; font-weight: 650; }
    .step b { color: #27755b; margin-right: .35rem; }
    [data-testid="stFileUploader"] { padding: 1rem; background: #fff; border: 1px solid #dfe8df;
        border-radius: 18px; box-shadow: 0 8px 30px rgba(25, 58, 43, .04); }
    [data-testid="stFileUploaderDropzone"] { background: #f8fbf8; border: 1px dashed #a9c7b6;
        border-radius: 12px; }
    [data-testid="stImage"] img { border-radius: 14px; border: 1px solid #dfe8df; }
    [data-testid="stTextInput"] input { border-radius: 9px; }
    [data-testid="stDataFrame"] { border-radius: 12px; overflow: hidden; }
    [data-testid="stButton"] button, [data-testid="stDownloadButton"] button {
        border-radius: 10px; font-weight: 650; min-height: 2.65rem; }
    [data-testid="stBaseButton-primary"] { background: #1c644f; border-color: #1c644f; color: #fff; }
    [data-testid="stBaseButton-primary"]:hover { background: #144d3d; border-color: #144d3d; color: #fff; }
    [data-testid="stAlert"] { border-radius: 12px; }
    [data-testid="stExpander"] { border-radius: 12px; border-color: #dfe8df; }
    [data-testid="stVerticalBlockBorderWrapper"] > div { background: #fff; border: 1px solid #dfe8df;
        border-radius: 18px; padding: 1.2rem 1.4rem; box-shadow: 0 8px 26px rgba(25, 58, 43, .04); }
    hr { border-color: #dce7dd; }
    @media (max-width: 640px) {
        [data-testid="stMainBlockContainer"] { padding-top: 5.25rem; padding-left: 1rem; padding-right: 1rem; }
        .brand-bar { margin-bottom: 1.2rem; }
        .step { font-size: .72rem; }
    }
</style>
<div class="brand-bar"><span class="brand-icon">✳</span><span class="brand-name">EXTRACTEUR · PRODUCTION</span></div>
<span class="hero-kicker">Fiches de production</span>
""", unsafe_allow_html=True)
st.title("Vos fiches, prêtes à être exploitées.")
st.markdown("""
<p class="hero-copy">Importez une photo ou un PDF d'une page, vérifiez les données reconnues et téléchargez vos corrections.</p>
<div class="steps"><span class="step"><b>01</b> Importer</span><span class="step"><b>02</b> Vérifier &amp; corriger</span><span class="step"><b>03</b> Télécharger</span></div>
""", unsafe_allow_html=True)
st.subheader("Importer une fiche")
st.caption("Formats JPG, PNG ou PDF d'une page · un fichier à la fois · 20 Mo maximum")

uploaded_file = st.file_uploader("Choisir une photo ou un PDF (20 Mo maximum)", type=["jpg", "jpeg", "png", "pdf"])
valid_image = False
image_hash = None

if uploaded_file is not None:
    image_bytes = uploaded_file.getvalue()
    try:
        preview, prepared_bytes, mime_type = prepare_document(image_bytes, uploaded_file.name)
    except ValueError as exc:
        st.error(str(exc))
    else:
        valid_image = True
        image_hash = hashlib.sha256(image_bytes).hexdigest()
        st.image(preview, caption="Aperçu du document")
        width, height = preview.size
        st.caption(f"{uploaded_file.name} · {width} × {height} pixels · {len(image_bytes) / (1024 * 1024):.2f} Mo")
        if min(width, height) < 600:
            st.warning("La résolution est faible : les petits chiffres peuvent être difficiles à lire.")
        with st.expander("Préparer la photo : redressement et colonnes LOCAL"):
            if st.checkbox("Activer la préparation avant extraction", key=f"prepare_{image_hash}"):
                try:
                    prepared_bytes, image_hash, checked = preparation_controls(preview, image_hash)
                except ValueError as exc:
                    valid_image = False
                    image_hash = None
                    st.error(str(exc))
                else:
                    mime_type = "image/png"
                    valid_image = checked

if st.session_state.get("uploaded_image_hash") != image_hash:
    for key in ("extraction", "draft", "validated_data"):
        st.session_state.pop(key, None)
    st.session_state["uploaded_image_hash"] = image_hash

if st.button("Extraire les données", disabled=not valid_image, type="primary") and valid_image:
    for key in ("extraction", "draft", "validated_data"):
        st.session_state.pop(key, None)
    try:
        with st.spinner("Extraction des données en cours..."):
            st.session_state["extraction"] = extract_products(prepared_bytes, mime_type)
    except ExtractionError as exc:
        st.error(str(exc))

if "extraction" in st.session_state:
    extraction = st.session_state["extraction"]
    if "draft" not in st.session_state:
        st.session_state["draft"] = make_draft(extraction)
    draft = st.session_state["draft"]
    products = draft["products"]
    st.divider()
    st.subheader("Vérification et correction")
    st.write(f"{len(products)} groupe(s) à vérifier")
    st.caption("Pour chaque produit, vérifiez le nom et les lignes. Cliquez dans une cellule pour la corriger.")
    if draft["hidden_products"]:
        st.info(f"{len(draft['hidden_products'])} groupe(s) masqué(s) : les quantités TOTAL et PERTE portent toutes les deux un tiret. Vous pouvez les restaurer pour vérification.")
        if st.button("Restaurer les groupes masqués"):
            products.extend(draft["hidden_products"])
            draft["hidden_products"] = []
            st.session_state.pop("validated_data", None)
            st.rerun()
    for warning_index, warning in enumerate(draft["warnings"]):
        st.warning(warning)
        if st.button("Marquer cet avertissement général comme résolu", key=f"resolve_global_{warning_index}"):
            draft["warnings"].pop(warning_index)
            st.session_state.pop("validated_data", None)
            st.rerun()
    if not products:
        st.info("Aucun groupe dans le brouillon. Vous pouvez ajouter un produit.")

    for index, product in enumerate(products, start=1):
        with st.container(border=True):
            product_id = product["id"]
            st.subheader(f"Produit {index} — {product['product_name'] or 'Nom à vérifier'}")
            name_column, unit_column = st.columns([3, 1])
            name = name_column.text_input("Nom du produit", value=product["product_name"] or "", key=f"name_{product_id}")
            unit = unit_column.text_input("Unité du groupe", value=product["unit"] or "", key=f"unit_{product_id}")
            if name != (product["product_name"] or ""):
                product["product_name"] = name or None
                product["name_changed"] = True
                product.pop("calculation", None)
                st.session_state.pop("validated_data", None)
            if unit != (product["unit"] or ""):
                product["unit"] = unit or None
                product["unit_changed"] = True
                product.pop("calculation", None)
                st.session_state.pop("validated_data", None)
            rows = [("TOTAL", product["total"])]
            rows.extend(("CATÉGORIE", category) for category in product["categories"])
            if product["loss"] is not None:
                rows.append(("PERTE", product["loss"]))
            else:
                st.warning("Groupe incomplet : aucune ligne PERTE identifiable.")
            statuses = {"readable": "Lisible", "blank": "Vide", "unreadable": "Illisible"}
            if "editor_base" not in product:
                product["editor_base"] = pd.DataFrame([
                    {"Type": kind, "Libellé": row["label"], "Quantité": row["raw"], "État": statuses[row["status"]]}
                    for kind, row in rows
                ], dtype=str)
            st.caption("Modifiez les libellés, les quantités et leur état directement dans le tableau.")
            edited = st.data_editor(
                product["editor_base"], key=f"editor_{product_id}_{product['revision']}",
                hide_index=True, width="stretch", disabled=["Type"], num_rows="fixed",
                column_config={"État": st.column_config.SelectboxColumn("État", options=list(statuses.values()), required=True)},
            )
            reverse_status = {value: key for key, value in statuses.items()}
            editor_changed = False
            for position, (_, row) in enumerate(rows):
                edited_label = edited.iloc[position]["Libellé"]
                edited_raw = edited.iloc[position]["Quantité"]
                edited_label = "" if pd.isna(edited_label) else str(edited_label)
                edited_raw = "" if pd.isna(edited_raw) else str(edited_raw)
                edited_status = reverse_status.get(edited.iloc[position]["État"], row["status"])
                if edited_label != row["label"]:
                    row["label"] = edited_label
                    row["label_changed"] = True
                    editor_changed = True
                    st.session_state.pop("validated_data", None)
                if edited_raw != row["raw"]:
                    row["raw"] = edited_raw
                    row["status"] = "readable" if edited_raw.strip() else "blank"
                    row["changed"] = True
                    editor_changed = True
                    st.session_state.pop("validated_data", None)
                elif edited_status != row["status"]:
                    row["status"] = edited_status
                    if edited_status == "blank":
                        row["raw"] = ""
                    row["changed"] = True
                    editor_changed = True
                    st.session_state.pop("validated_data", None)
            if editor_changed:
                product.pop("calculation", None)
                product["revision"] += 1
                product.pop("editor_base", None)
                st.rerun()
            corrected = [row["label"] or kind for kind, row in rows if row["changed"] or row["label_changed"]]
            if product["name_changed"] or product["unit_changed"] or corrected:
                st.caption("Corrections effectuées : " + ", ".join(
                    (["nom"] if product["name_changed"] else []) + (["unité"] if product["unit_changed"] else []) + corrected))
            if st.button("Calculer", key=f"calculate_{product_id}"):
                product.pop("calculation", None)
                st.session_state.pop("validated_data", None)
                try:
                    corrected_product = {
                        "total": row_result(product["total"]),
                        "categories": [row_result(row) for row in product["categories"]],
                        "loss": row_result(product["loss"]) if product["loss"] is not None else None,
                    }
                    product["calculation"] = calculate_product(corrected_product)
                except ValueError as exc:
                    st.error(f"Calcul impossible : {exc}")
            if "calculation" in product:
                calculation = product["calculation"]
                result_rows = [{"Type": "TOTAL", "Libellé": product["total"]["label"],
                                "Quantité": product["total"]["raw"] or "—", "Résultat": "—", "Pourcentage": "—"}]
                for category, ratio in zip(product["categories"], calculation["category_ratios"]):
                    result_rows.append({"Type": "CATÉGORIE", "Libellé": category["label"],
                                        "Quantité": category["raw"] or "—",
                                        "Résultat": f"{ratio:.3f}".replace(".", ",") if ratio is not None else "À vérifier",
                                        "Pourcentage": f"{float(f'{ratio:.3f}') * 100:.2f}".replace(".", ",") + " %" if ratio is not None else "À vérifier"})
                if product["loss"] is not None:
                    result_rows.append({"Type": "PERTE", "Libellé": product["loss"]["label"],
                                        "Quantité": product["loss"]["raw"] or "—", "Résultat": "—", "Pourcentage": "—"})
                result_rows.append({"Type": "NET", "Libellé": "NET",
                                    "Quantité": str(calculation["gross"]).replace(".", ","), "Résultat": "—", "Pourcentage": "—"})
                percent_total, complete = total_percentages(calculation["category_ratios"])
                label = "TOTAL POURCENTAGES" if complete else "TOTAL POURCENTAGES (partiel)"
                result_rows.append({"Type": "TOTAL POURCENTAGES", "Libellé": label, "Quantité": "—", "Résultat": "—",
                                    "Pourcentage": f"{percent_total:.2f}".replace(".", ",") + " %" if percent_total is not None else "À vérifier"})
                st.caption("Résultat du calcul · les valeurs inconnues restent à vérifier")
                st.dataframe(pd.DataFrame(result_rows), hide_index=True, width="stretch")
                st.caption("Validez les corrections pour inclure ce calcul dans les fichiers téléchargés.")
            for warning_index, warning in enumerate(product["warnings"]):
                st.warning("Avertissement initial à vérifier : " + warning)
                if st.button("Marquer cet avertissement comme résolu", key=f"resolve_{product_id}_{warning_index}"):
                    product["warnings"].pop(warning_index)
                    st.session_state.pop("validated_data", None)
                    st.rerun()

            with st.expander("Gérer les catégories et le produit"):
                position = st.selectbox("Position de la nouvelle catégorie", range(1, len(product["categories"]) + 2),
                                        key=f"position_{product_id}")
                if st.button("Ajouter une catégorie", key=f"add_category_{product_id}"):
                    product["categories"].insert(position - 1, make_row(empty_row()))
                    product.pop("calculation", None)
                    product["revision"] += 1
                    product.pop("editor_base", None)
                    st.session_state.pop("validated_data", None)
                    st.rerun()
                if product["categories"]:
                    options = [f"{number} — {row['label'] or 'Catégorie sans libellé'}"
                               for number, row in enumerate(product["categories"], start=1)]
                    selection = st.selectbox("Catégorie à supprimer", options, key=f"category_{product_id}")
                    category_id = product["categories"][options.index(selection)]["id"]
                    if st.button("Supprimer la catégorie sélectionnée", key=f"delete_category_{product_id}"):
                        product["categories"] = [row for row in product["categories"] if row["id"] != category_id]
                        product.pop("calculation", None)
                        product["revision"] += 1
                        product.pop("editor_base", None)
                        st.session_state.pop("validated_data", None)
                        st.rerun()
                if st.button("Retirer la ligne PERTE" if product["loss"] else "Ajouter la ligne PERTE", key=f"loss_{product_id}"):
                    product["loss"] = None if product["loss"] else make_row(empty_row())
                    product.pop("calculation", None)
                    product["revision"] += 1
                    product.pop("editor_base", None)
                    st.session_state.pop("validated_data", None)
                    st.rerun()
                if st.button("Supprimer ce produit", key=f"delete_product_{product_id}"):
                    products.remove(product)
                    st.session_state.pop("validated_data", None)
                    st.rerun()

    if st.button("Ajouter un produit"):
        products.append(make_product({"product_name": None, "unit": None, "total": empty_row(),
                                      "categories": [], "loss": None, "warnings": []}))
        st.session_state.pop("validated_data", None)
        st.rerun()

    st.divider()
    st.subheader("Terminer la vérification")
    st.caption("Validez vos corrections pour préparer le téléchargement du JSON ou du CSV.")
    if st.button("Valider les corrections", type="primary"):
        try:
            st.session_state["validated_data"] = draft_result(draft)
        except ValueError as exc:
            st.session_state.pop("validated_data", None)
            st.error(f"Impossible de valider : {exc}")
        else:
            st.success("Corrections validées.")
    elif "validated_data" in st.session_state:
        st.success("Corrections validées.")

    if "validated_data" in st.session_state:
        json_data = json.dumps(st.session_state["validated_data"], ensure_ascii=False, indent=2, allow_nan=False)
        st.download_button(
            "Télécharger le JSON validé", data=json_data.encode("utf-8"),
            file_name="production_extraction_validee.json", mime="application/json",
        )
        st.download_button(
            "Télécharger le CSV validé", data=make_csv(st.session_state["validated_data"]),
            file_name="production_extraction_validee.csv", mime="text/csv; charset=utf-8",
        )

    with st.expander("Résultat JSON de l'extraction (vérification technique)"):
        st.json(extraction)
