"""Plain names for the industry codes (NAICS, first three digits) that occur in EPA's list."""

from __future__ import annotations

_NAMES = {
    "111": "Crop farming",
    "112": "Animal farming",
    "211": "Oil and gas extraction",
    "212": "Mining",
    "213": "Mining support",
    "221": "Power, gas and water utilities",
    "311": "Food",
    "312": "Drinks and tobacco",
    "313": "Textiles",
    "314": "Textile products",
    "316": "Leather",
    "321": "Wood products",
    "322": "Paper",
    "323": "Printing",
    "324": "Oil refining and coal products",
    "325": "Chemicals",
    "326": "Plastics and rubber",
    "327": "Cement, glass and minerals",
    "331": "Metals",
    "332": "Metal products",
    "333": "Machinery",
    "334": "Computers and electronics",
    "335": "Electrical equipment",
    "336": "Vehicles and aircraft",
    "337": "Furniture",
    "339": "Other manufacturing",
    "424": "Wholesale trade",
    "486": "Pipelines",
    "488": "Transport support",
    "493": "Warehousing",
    "531": "Property",
    "541": "Research and technical services",
    "562": "Waste management",
    "611": "Education",
    "622": "Hospitals",
    "921": "Government",
    "924": "Government",
    "927": "Space research",
    "928": "National security",
}


def industry(naics_code: str | None) -> tuple[str, str]:
    """(code to filter by, name to show)"""

    if not naics_code or len(naics_code) < 3:
        return "none", "Not stated"
    key = naics_code[:3]
    return key, _NAMES.get(key, f"Industry code {key}")
