"""Exact-name, human-only Wikidata fallback for missing biography passages."""
from datetime import date
import re

import httpx

from retrieval import tokens

API = "https://www.wikidata.org/w/api.php"
OCCUPATIONS = (
    "פוליטיקאי", "פוליטיקאית", "מדינאי", "מדינאית", "איש צבא", "אשת צבא",
    "גנרל", "מייג'ור גנרל", "קצין", "קצינה", "דיפלומט", "דיפלומטית",
    "חוקר", "חוקרת", "מדען", "מדענית", "פרופסור", "פרופסורית", "סופר", "סופרת",
    "משורר", "משוררת", "עיתונאי", "עיתונאית", "שחקן", "שחקנית", "זמר", "זמרת",
    "עורך דין", "עורכת דין", "רופא", "רופאה", "אמן", "אמנית", "מוזיקאי", "מוזיקאית",
    "יזם", "יזמית", "מהנדס", "מהנדסת", "אדריכל", "אדריכלית", "ספורטאי", "ספורטאית",
    "כדורגלן", "כדורגלנית", "במאי", "במאית", "מורה", "מרצה", "פילוסוף", "פילוסופית",
)


def values(entity, prop):
    return [c for c in entity.get("claims", {}).get(prop, [])
            if c.get("rank") != "deprecated" and c.get("mainsnak", {}).get("snaktype") == "value"]


def value(claim):
    return claim.get("mainsnak", {}).get("datavalue", {}).get("value", {})


def structured_profile(name):
    if not re.search(r"[א-ת]", name):
        return None
    try:
        with httpx.Client(timeout=5, headers={"User-Agent": "MiAniCourseProject/1.0"}) as client:
            def get(**params):
                response = client.get(API, params={"format": "json", **params})
                response.raise_for_status()
                return response.json()

            hits = get(action="wbsearchentities", search=name, language="he", limit=5).get("search", [])
            ids = [hit["id"] for hit in hits if re.fullmatch(r"Q\d+", hit.get("id", ""))]
            if not ids:
                return None
            entities = get(action="wbgetentities", ids="|".join(ids), props="labels|aliases|claims",
                           languages="he").get("entities", {})
            matches = []
            for entity_id in ids:
                entity = entities.get(entity_id, {})
                label = entity.get("labels", {}).get("he", {}).get("value", "")
                aliases = [a.get("value", "") for a in entity.get("aliases", {}).get("he", [])]
                human = any(value(c).get("id") == "Q5" for c in values(entity, "P31"))
                if human and any(tokens(n) == tokens(name) for n in [label, *aliases] if n):
                    matches.append((entity_id, entity, label))
            if len(matches) != 1:
                return None
            entity_id, entity, label = matches[0]
            occupations = [value(c).get("id") for c in values(entity, "P106")]
            positions = sorted(values(entity, "P39"), key=lambda c: c.get("rank") != "preferred")
            positions = [value(c).get("id") for c in positions]
            occupations = list(dict.fromkeys(q for q in occupations if q))[:12]
            positions = list(dict.fromkeys(q for q in positions if q))[:8]
            role_ids = list(dict.fromkeys(occupations + positions))
            if not role_ids:
                return None
            labels = get(action="wbgetentities", ids="|".join(role_ids), props="labels",
                         languages="he").get("entities", {})
            def role_label(q):
                return labels.get(q, {}).get("labels", {}).get("he", {}).get("value", "")
            # Open labels may contain vandalism or non-occupational descriptions.
            jobs = sorted({role_label(q) for q in occupations if role_label(q) in OCCUPATIONS},
                          key=OCCUPATIONS.index)[:3]
            roles = [role_label(q) for q in positions if len(role_label(q)) < 90 and
                     re.match(r"^(?:ראש|שר|שרת|סגן|סגנית|חבר|חברת|מפקד|מפקדת|שגריר|שגרירת)\b", role_label(q))][:3]
            if not jobs:
                return None
            born = None
            for c in values(entity, "P569"):
                raw = value(c)
                if raw.get("precision", 0) >= 11 and raw.get("calendarmodel", "").endswith("Q1985727"):
                    try:
                        born = date.fromisoformat(raw["time"][1:11])
                    except (ValueError, KeyError):
                        pass
                    break
            gender = next((value(c).get("id") for c in values(entity, "P21")), None)
            return {"id": entity_id, "name": label or name, "jobs": jobs, "roles": roles,
                    "born": born, "gender": gender}
    except (httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError):
        return None
