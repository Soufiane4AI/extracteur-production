"""Calculs d'un groupe après vérification des quantités par l'utilisateur."""

from decimal import Decimal, InvalidOperation, localcontext


class CalculationError(ValueError):
    """Calcul impossible avec les quantités fournies."""


def _quantity_value(row, name):
    """Retourne une valeur décimale ou None lorsque la quantité est inconnue."""
    if row is None:
        return None
    quantity = row["quantity"]
    if quantity["status"] != "readable" or quantity["value"] is None:
        return None
    value = quantity["value"]
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise CalculationError(f"La quantité {name} n'est pas un nombre valide.")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise CalculationError(f"La quantité {name} n'est pas un nombre valide.") from exc
    if not number.is_finite():
        raise CalculationError(f"La quantité {name} doit être un nombre fini.")
    return number


def calculate_product(product):
    """Calcule le brut et les ratios des catégories d'un produit corrigé.

    Les ratios suivent l'ordre des catégories ; None indique une quantité
    inconnue. Les valeurs restent des Decimal pour ne pas arrondir avant
    l'affichage ou l'export.
    """
    total = _quantity_value(product["total"], "TOTAL")
    loss = _quantity_value(product["loss"], "PERTE")
    if total is None or loss is None:
        raise CalculationError("Renseignez une quantité lisible pour TOTAL et PERTE avant le calcul.")
    if loss < 0:
        raise CalculationError("La quantité PERTE ne peut pas être négative.")
    with localcontext() as context:
        context.prec = 40
        gross = total - loss
        if gross <= 0:
            raise CalculationError("Le BRUT doit être supérieur à zéro ; vérifiez TOTAL et PERTE.")
        ratios = []
        for category in product["categories"]:
            quantity = _quantity_value(category, "de catégorie")
            ratios.append(None if quantity is None else quantity / gross)
    return {"gross": gross, "category_ratios": ratios}
