"""Conservative entity cues, applied around the queried name, not the whole web page.

Heuristics reject clear places/products/businesses; unknown is not proof of a
person. The answer model must independently confirm a human subject.
"""
import re
from retrieval import tokens, name_quality, STRONG_NAME

PERSON_CUE = re.compile(
    r'\b[הובלמשכ]?(?:born|died|writer|author|researcher|scientist|professor|lecturer|architect|'
    r'actor|actress|singer|politician|journalist|lawyer|engineer|physician|athlete|'
    r'biography|biographical|teaches|taught|studied|graduated|founder|ceo|director|'
    r'נולד|נולדה|נפטר|נפטרה|חוקר|חוקרת|מרצה|פרופסור|פרופ|סופר|סופרת|'
    r'עיתונאי|עיתונאית|שחקן|שחקנית|זמר|זמרת|מדען|מדענית|אדריכל|אדריכלית|'
    r'מייסד|מייסדת|מהנדס|מהנדסת|מלמד|מלמדת|חוקרת|למד|למדה|יליד|ילידת|'
    r'בוגר|בוגרת|יוצר|יוצרת|במאי|במאית|אנימטור|אנימטורית|מדריך|מדריכה|'
    r'עורך דין|עורכת דין|מנהלת|מנהל|ראש הממשלה|ראש ממשלת|יו[״" ]?ר האופוזיציה|'
    r'שר|שרה|חבר הכנסת|חברת הכנסת|הוא|היא)\b', re.I)
NON_PERSON = re.compile(
    r'\b(?:restaurant|hotel|museum|neighborhood|neighbourhood|municipality|city|village|'
    r'park|street|river|mountain|forest|shopping|shoes|store|software|platform|product|corporation|company|brand|band|team|'
    r'מסעדה|מסעדת|מלון|מוזיאון|שכונה|שכונת|עיר|עיירה|כפר|פארק|רחוב|'
    r'חנות|נעליים|תוכנה|מוצר|פלטפורמה|תאגיד|חברה|חברת|מותג|להקה|קבוצה|נחל|נהר|יער|הר)\b', re.I)
DIRECT_ENTITY = re.compile(
    r'^\s*(?:[-–—:|,(]\s*)?(?:(?:is|was)\s+(?:an?\s+)?|(?:הוא|היא|הינו|הינה)\s+)'
    r'(?:a\s+)?(?:city|village|restaurant|hotel|museum|park|street|company|brand|'
    r'product|software|platform|band|team|university|college|institution|river|forest|'
    r'עיר|כפר|מסעדה|מלון|מוזיאון|פארק|רחוב|חברה|מותג|מוצר|תוכנה|להקה|קבוצה|מכללה|אוניברסיטה|מוסד|נחל|נהר|יער)\b', re.I)


def generic_people_index(title, text, url=''):
    """Exclude name-substituted search landing pages, not individual records.

    These templates establish neither an event nor an identified biography.
    Do not exclude an entire genealogy site: actual records may be useful.
    """
    from urllib.parse import urlsplit
    parsed = urlsplit(url)
    # The same name-index template is localized into many languages. Match
    # its route rather than trying to enumerate every translation or blocking
    # individual historical records from the service.
    if re.fullmatch(r'(?:www\.)?myheritage\.[a-z.]+', parsed.hostname or '') and parsed.path.startswith('/names/'):
        return True
    if title.startswith('חוות דעת על ') and re.search(r'עוד אין כאן חוות דעת|הוספת חוות דעת|הציון ייפתח|הציון של .* ייפתח', text):
        return True
    return bool(re.search(
        r'\bsearch\s+.{0,100}\s+obituaries\s+and\s+funeral\s+services\b|'
        r'\bfamily\s+history\s+(?:&|and)\s+historical\s+records\b|'
        r'\bhistoire\s+familiale\s+et\s+donn[ée]es\s+historiques\s+sur\b',
        title, re.I) or re.search(
        r'\baccess\s+our\s+collection\s+of\s+historical\s+records\b|'
        r'\bacc[ée]dez\s+[àa]\s+notre\s+collection\s+de\s+donn[ée]es\s+historiques\b',
        text, re.I))


def person_signal(title, text, names):
    normalized = ' '.join(tokens(text))
    title_words = tokens(title)
    windows = []
    for name in names:
        name_words = tokens(name)
        for candidate in (name_words, list(reversed(name_words))):
            phrase = ' '.join(candidate)
            if not phrase:
                continue
            prefix = r'[הובלמשכ]?' if re.search(r'[א-ת]', phrase) else ''
            for match in re.finditer(r'(?<!\w)' + prefix + re.escape(phrase) + r'(?!\w)', normalized):
                tail = normalized[match.end():]
                compound_role = re.match(r'^\s*(?:is|was)\s+(?:an?\s+)?(?:software\s+(?:engineer|developer)|product\s+(?:designer|manager)|city\s+planner)\b', tail)
                # Hebrew "חברה באקדמיה" means a female member, not a company.
                membership = re.match(r'^\s*(?:היא|הינה)\s+חברה\s+ב\S+', tail)
                already_human = any(PERSON_CUE.search(window) for window in windows)
                if DIRECT_ENTITY.search(tail) and not (compound_role or membership or already_human):
                    return -1
                windows.append(normalized[max(0, match.start()-80):match.end()+180])
    # A title about a restaurant/street/product is not a biography simply because
    # its footer names an author. A biographical title may still mention a place.
    title_person = bool(PERSON_CUE.search(' '.join(title_words)))
    if NON_PERSON.search(' '.join(title_words)) and not title_person:
        return -1
    if any(PERSON_CUE.search(window) for window in windows):
        return 1
    return 0


def authority_bonus(url):
    from urllib.parse import urlsplit
    host = (urlsplit(url).hostname or '').casefold()
    if host.endswith('.wikipedia.org') or host == 'wikipedia.org':
        return 1.0
    if host.endswith(('.edu', '.ac.il', '.gov.il', '.gov', '.ac.uk')):
        return 0.75
    return 0.0
