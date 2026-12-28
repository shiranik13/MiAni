"""Conservative Hebrew name suggestions using edit distance and character grams.

The small seed vocabulary is incomplete. A suggestion is a search hypothesis,
not proof of identity. The original spelling is always retained in retrieval.
"""
import re

FIRST = set("""
אברהם אביגיל אביגדור אבישי אבנר אבשלום אדוה אדיר אהוד אורי אור אורית איל אייל איילת
איתן אלון אלי אליהו אליעזר אלכסנדר אמיר אמירם אסתר אפרת אריאל אריק אריה
בארי בנימין בר ברוך גבריאל גד גיא גיל גילי גל גלית גלעד דבורה דולב דניאל דנה דניאלה דוד
הדס הילה הלל זאב זיו חוה חן חיים חנה טל טליה יואב יובל יובלית יואל יונתן יוסף יוסי
יאיר יעל יעקב ירון ירמיהו ישראל ישי ישעיהו ליאור ליאת לירון לאה מאיר מאיה מיכאל מיכל
מיכאלה מירי מרים משה נועה נועם נורית נטע נתן סיון עומר עופר עידו עידן עמית עמיר
ענבר ענת עלי רון רונית רות רותם רחל רוני רועי רפאל שחר שי שירה שלמה שלום שמואל שרה
תום תמר תמרה
""".split())
LAST = set("""
אברהם אדלר אוחנה איילון אלון אליאס אלקיים אמסלם אפרת ארבל ארצי אשכנזי
בוזגלו בורשטיין ביטון בןדוד ברק ברקוביץ ברמן גבאי גולן גולדברג גולדמן גל גלילי
גרוס גרינברג דוידי דגן דהן דיין דנון דרור הראל הררי הרמן ויינר וייס זוהר זיו זלמן
חזן חורי חיימוביץ טל טלמור יוסף ישראלי כץ כהן לוי לוין לנדאו מאיר מזרחי מילר
מלכה מנשה מנדלסון נתניהו סגל סויסה סולומון סלאם סעד עזרא עמר פריד פרידמן פרץ צבי
צור קדם קליין קפלן קרן רז רבין רבינוביץ רוזן רוזנברג רון רפאלי שחר שטרן
שלום שמואל שמואלי שפירא שרון
""".split())


def normalized(text):
    return re.sub(r"[^א-ת]", "", text)


def damerau(a, b):
    """Optimal-string-alignment distance, including adjacent transpositions."""
    d = [list(range(len(b) + 1))]
    for i, x in enumerate(a, 1):
        row = [i] + [0] * len(b)
        for j, y in enumerate(b, 1):
            row[j] = min(d[i - 1][j] + 1, row[j - 1] + 1, d[i - 1][j - 1] + (x != y))
            if i > 1 and j > 1 and x == b[j - 2] and a[i - 2] == y:
                row[j] = min(row[j], d[i - 2][j - 2] + 1)
        d.append(row)
    return d[-1][-1]


def grams(word):
    padded = "^" + word + "$"
    return {padded[i:i + 2] for i in range(len(padded) - 1)}


def similarity(a, b):
    x, y = grams(a), grams(b)
    return len(x & y) / len(x | y) if x | y else 0


def suggest_name(name):
    """Return a conservative single candidate, or None when ambiguous.

    Supports a split first name, one misspelling in a known first/last name,
    and adjacent letter swaps. Does not guess names in other scripts.
    """
    parts = name.split()
    if not 2 <= len(parts) <= 4 or any(not re.fullmatch(r"[א-ת]+", p) for p in parts):
        return None
    proposals = {}
    for split in (1, 2):
        if split >= len(parts):
            continue
        first = "".join(parts[:split])
        last = " ".join(parts[split:])
        first_options = [(first, 0)] if first in FIRST else []
        if first not in FIRST:
            first_options = [(v, damerau(first, v)) for v in FIRST if abs(len(v) - len(first)) <= 2]
        for candidate, distance in first_options:
            if distance > 2 or (distance and similarity(first, candidate) < 0.35):
                continue
            last_options = [(last, 0)]
            if " " not in last and last not in LAST and candidate in FIRST and distance == 0 and split == 1:
                last_options += [(v, damerau(last, v)) for v in LAST
                                 if abs(len(v) - len(last)) <= 1 and damerau(last, v) <= 1
                                 and similarity(last, v) >= 0.5]
            for surname, surname_distance in last_options:
                if distance and surname_distance:
                    continue
                proposed = candidate + " " + surname
                if proposed == name or (split == 2 and len(parts) > 3):
                    continue
                cost = distance + surname_distance + (0.35 if split == 2 else 0)
                cost -= 0.25 * similarity(first, candidate)
                proposals[proposed] = min(cost, proposals.get(proposed, float("inf")))
    ordered = sorted(proposals.items(), key=lambda item: (item[1], item[0]))
    if not ordered or (len(ordered) > 1 and ordered[1][1] - ordered[0][1] < 0.45):
        return None
    return ordered[0][0]
