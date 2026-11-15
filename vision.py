import base64
import json
import math
import os
from pathlib import Path
import re

from dotenv import load_dotenv
from openai import (OpenAI, APIConnectionError, APITimeoutError, APIStatusError,
                    APIResponseValidationError, AuthenticationError, RateLimitError)


EXTRACTION_PROMPT = """Tu lis une photo contenant un ou plusieurs tableaux de production.
Les libellés imprimés et les quantités manuscrites.

Extrais uniquement les groupes qui commencent par TOTAL [produit] et se
terminent normalement par PERTE ou PERTES [même produit], y compris les
groupes incomplets. Pour chacun, restitue le nom, le libellé et la quantité
du TOTAL, toutes les lignes intermédiaires dans l'ordre comme catégories,
le libellé et la quantité de PERTE(S), l'unité si elle est clairement
associée et les avertissements utiles. Les noms et le nombre de catégories
sont variables ; ne suppose aucune liste d'articles prédéfinie.

Règle obligatoire de début : inclus un groupe uniquement si sa première ligne
contient réellement le marqueur TOTAL suivi du produit. Ne transforme jamais
une ligne portant seulement un nom de produit, TRANSFORMATION ou TRANSFORMÉ en
ligne TOTAL, même si elle a une quantité ou si une ligne PERTE suit. Ignore
ces lignes lorsqu'elles sont hors d'un groupe ouvert. Une ligne PERTE seule
ne crée pas de groupe. Un groupe incomplet est un groupe qui commence bien
par TOTAL mais dont la PERTE n'est pas identifiable. Ne devine pas un TOTAL
absent ou illisible. Si aucun groupe ne commence par TOTAL, retourne products=[].

Chaque ligne comporte une seule quantité dans son propre tableau. Lis les
tableaux côte à côte indépendamment, sans mélanger leurs lignes ou quantités.
Ignore les lignes hors des groupes. Accepte les variantes de casse, de
pluriel et d'espacement. Si l'association d'une PERTE est ambiguë, signale-le.
Si une PERTE n'est pas identifiable, utilise loss=null et un avertissement.
Si un nouveau TOTAL commence dans le même tableau avant la PERTE du groupe
précédent, conserve ce dernier comme incomplet puis commence un nouveau groupe.

N'invente aucune catégorie ni quantité. Une cellule sans inscription est blank
avec raw=null et value=null. Une inscription illisible ou ambiguë est unreadable
avec value=null ; conserve raw seulement si sa transcription est certaine et
ajoute un avertissement. Pour une valeur readable, conserve exactement sa
transcription dans raw et sa conversion numérique non ambiguë dans value.
Un zéro réellement écrit vaut 0. En cas de séparateur ambigu, ne devine pas.
Pour un tiret isolé dans une cellule QUANTITÉ, conserve exactement le tiret
dans raw, avec value=null et status=unreadable ; ce n'est pas un zéro. Ne
confonds pas un tiret isolé avec le signe d'un nombre négatif.
Ne fais aucun calcul ni correction par rapport à une somme attendue. N'affirme
pas qu'un libellé est manuscrit ou imprimé si cela n'est pas clairement visible.
Réponds exclusivement selon le schéma JSON demandé."""


def _object(properties: dict) -> dict:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


_quantity = _object({
    "raw": {"type": ["string", "null"]},
    "value": {"type": ["number", "null"]},
    "status": {"type": "string", "enum": ["readable", "blank", "unreadable"]},
})
_row = _object({"label": {"type": "string"}, "quantity": _quantity})
_loss = {**_row, "type": ["object", "null"]}
_product = _object({
    "product_name": {"type": ["string", "null"]},
    "unit": {"type": ["string", "null"]},
    "total": _row,
    "categories": {"type": "array", "items": _row},
    "loss": _loss,
    "warnings": {"type": "array", "items": {"type": "string"}},
})
EXTRACTION_SCHEMA = _object({
    "products": {"type": "array", "items": _product},
    "warnings": {"type": "array", "items": {"type": "string"}},
})


def _validate_schema(value, schema: dict, path: str) -> None:
    """Vérifie les types et contraintes utilisés par notre schéma unique."""
    kinds = schema["type"]
    if isinstance(kinds, str):
        kinds = [kinds]
    matches = {
        "object": lambda: isinstance(value, dict),
        "array": lambda: isinstance(value, list),
        "string": lambda: isinstance(value, str),
        "number": lambda: type(value) is int or (type(value) is float and math.isfinite(value)),
        "null": lambda: value is None,
    }
    if not any(matches[kind]() for kind in kinds):
        raise ValueError(f"{path} : type incorrect (attendu : {', '.join(kinds)}).")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path} : valeur non autorisée.")
    if isinstance(value, dict):
        expected = set(schema["properties"])
        if set(value) != expected:
            raise ValueError(f"{path} : champs manquants ou supplémentaires.")
        for key, subschema in schema["properties"].items():
            _validate_schema(value[key], subschema, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _validate_schema(item, schema["items"], f"{path}[{index}]")


def validate_extraction(data: dict) -> dict:
    """Valide la structure et la cohérence des quantités, sans calcul métier."""
    _validate_schema(data, EXTRACTION_SCHEMA, "résultat")
    for index, product in enumerate(data["products"]):
        rows = [product["total"], *product["categories"]]
        if product["loss"] is not None:
            rows.append(product["loss"])
        for row in rows:
            quantity = row["quantity"]
            status, raw, value = quantity["status"], quantity["raw"], quantity["value"]
            if (status == "blank" and (raw is not None or value is not None)
                    or status == "unreadable" and value is not None
                    or status == "readable" and (raw is None or value is None)):
                raise ValueError(f"Produit {index + 1}, ligne {row['label']!r} : quantité incohérente avec son statut.")
    return data


class ExtractionError(Exception):
    """Erreur d'extraction pouvant être présentée sans données sensibles."""


def _filter_groups_without_total(data: dict) -> dict:
    """Écarte les groupes dont la ligne de départ ne porte pas le marqueur TOTAL."""
    retained = []
    for product in data["products"]:
        label = product["total"]["label"]
        if re.search(r"\bTOTAL\b\s+\S", label, flags=re.IGNORECASE):
            retained.append(product)
        else:
            data["warnings"].append(
                f"Groupe exclu : ligne de début sans TOTAL identifiable : {label!r}. "
                "Vérifiez la photo ; une lecture erronée du libellé peut expliquer cette exclusion."
            )
    data["products"] = retained
    return data


def extract_products(image_bytes: bytes, mime_type: str) -> dict:
    """Envoie une image et retourne une extraction structurée et vérifiée."""
    if not image_bytes or mime_type not in ("image/jpeg", "image/png"):
        raise ExtractionError("La photo est vide ou son format n'est pas pris en charge.")

    load_dotenv(Path(__file__).resolve().parent / ".env")
    api_key = os.getenv("OPENAI_API_KEY", "").strip()
    if not api_key or api_key in ("replace_me", "replace_with_your_key"):
        raise ExtractionError("Configurez OPENAI_API_KEY dans le fichier .env local avant l'extraction.")
    model = os.getenv("OPENAI_MODEL", "").strip() or "gpt-5.4-mini"
    encoded = base64.b64encode(image_bytes).decode("ascii")
    data_url = f"data:{mime_type};base64,{encoded}"

    try:
        client = OpenAI(api_key=api_key, max_retries=0)
        response = client.responses.create(
            model=model,
            input=[{"role": "user", "content": [
                {"type": "input_text", "text": EXTRACTION_PROMPT},
                {"type": "input_image", "image_url": data_url, "detail": "high"},
            ]}],
            text={"format": {"type": "json_schema", "name": "production_extraction",
                             "strict": True, "schema": EXTRACTION_SCHEMA}},
            store=False,
        )
    except AuthenticationError as exc:
        raise ExtractionError("La clé API a été refusée. Vérifiez votre configuration locale.") from exc
    except RateLimitError as exc:
        raise ExtractionError("Limite d'utilisation ou quota API atteint. Vérifiez votre compte et réessayez.") from exc
    except (APITimeoutError, APIConnectionError) as exc:
        raise ExtractionError("Connexion à l'API impossible ou délai dépassé. Réessayez.") from exc
    except APIResponseValidationError as exc:
        raise ExtractionError("La réponse de l'API est invalide ou incomplète. Réessayez.") from exc
    except APIStatusError as exc:
        if exc.status_code == 404:
            raise ExtractionError("Modèle non disponible pour ce compte ou ce projet ; vérifiez OPENAI_MODEL.") from exc
        raise ExtractionError("L'API n'a pas pu traiter la demande. Vérifiez la configuration et réessayez.") from exc

    for item in response.output:
        if item.type == "message":
            for part in item.content:
                if part.type == "refusal":
                    raise ExtractionError("La demande d'extraction a été refusée par le modèle.")
    if response.status != "completed":
        raise ExtractionError("La réponse de l'API est incomplète ou a échoué. Réessayez.")
    if not response.output_text:
        raise ExtractionError("La réponse de l'API ne contient aucun résultat exploitable.")
    try:
        data = validate_extraction(json.loads(response.output_text))
        return _filter_groups_without_total(data)
    except (ValueError, TypeError) as exc:
        raise ExtractionError("Le résultat reçu est invalide ou incomplet. Relancez l'extraction.") from exc
