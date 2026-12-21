# MiAni

אפליקציה לחיפוש עצמי במקורות פומביים, עם ממשק React בעברית ושרת FastAPI. התשובות מציגות אזכורים אפשריים ואת הקטע והקישור שמאחוריהם.

## הרצה מקומית

מתיקיית הפרויקט, ב־PowerShell:

```powershell
python -m venv .venv
& .\.venv\Scripts\python.exe -m pip install -r requirements.txt
& .\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8765 --no-access-log
```

FastAPI מגיש את הממשק הבנוי מתוך `frontend/dist`. בעותק חדש של המאגר יש לבנות את הממשק פעם אחת לפני שפותחים את [הממשק המקומי](http://127.0.0.1:8765).

לעריכת הממשק ובנייה מחדש צריך Node.js ו־npm. מתיקיית הפרויקט מריצים:

```powershell
npm --prefix frontend ci
npm --prefix frontend run build
```

לפיתוח עם רענון אוטומטי, מריצים `npm --prefix frontend run dev` כשהשרת של FastAPI פועל בפורט 8765. Vite מעביר את בקשות `/api` לשרת.

עבור התשובה, מריצים במסוף נוסף את [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) עם מודל [Qwen3-1.7B](https://huggingface.co/unsloth/Qwen3-1.7B-GGUF). אפשר להשתמש בקובץ GGUF מקומי או להורידו באמצעות הדגל `-hf`:

```powershell
llama-server -hf unsloth/Qwen3-1.7B-GGUF:Q4_K_M --host 127.0.0.1 --port 8011 --alias qwen-local -c 4096
```

`MODEL_URL` ו־`MODEL_NAME` מאפשרים להגדיר כתובת או מודל אחרים. הממשק ממשיך להציג מקורות וקישורים בזמן שמודל הסיכום אינו זמין.

### הפעלה עם Groq בענן

יוצרים מפתח ב[חשבון Groq](https://console.groq.com/keys) ומגדירים אותו כסוד בשם `GROQ_API_KEY` בסביבת שרת FastAPI. עם המשתנה הזה התשובות מופקות על ידי `openai/gpt-oss-120b` ב־Groq, והשרת שולח אליו את השם ואת קטעי המקורות שנבחרו. בלי המשתנה הזה האפליקציה משתמשת במודל המקומי.

לבדיקה ב־PowerShell 7, הריצו מתוך תיקיית הפרויקט:

```powershell
$env:GROQ_API_KEY = Read-Host 'Groq API key' -MaskInput
& .\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8765 --no-access-log
```

לתשובה בעברית ממקור באנגלית אפשר להגדיר `HEBREW_TRANSLATION_MODEL_DIR` לתיקייה מקומית עם [מודל OPUS English–Hebrew בפורמט CTranslate2](https://huggingface.co/Sams200/opus-mt-en-he), ולהתקין `ctranslate2` ו־`sentencepiece`. כשמודל הניסוח מחזיר משפט באנגלית, השרת מתרגם את הראיה שאומת שהיא מופיעה במקור.

## תהליך האחזור והסיכום

1. **שאילתות.** מחפשים שם עם ובלי מירכאות ועם הקשר. איות נוסף שהמשתמש הזין מסייע לחיפוש. בהיעדר איות אנגלי לשם בעברית, ניתן ניסיון תעתיק במודל; כשל אינו עוצר את החיפוש.
2. **אחזור.** החיפוש מתחיל ב־Yahoo דרך DDGS. כשיש פחות משלושה אתרים עם התאמת שם, מנסים גם את ספקי הרשת הזמינים Brave, Mojeek ו־Startpage לפני מיצוי התקציב; Wikipedia היא גיבוי כשאין התאמות ונשאר תקציב. עד 15 תוצאות לניסיון ועד שמונה ניסיונות בסך הכול. לא מתחילים ניסיון נוסף אחרי 20 שניות; כל ניסיון מוגדר עם timeout של חמש שניות. זה תקציב בין ניסיונות, לא ביטול קשיח של קריאה חיצונית שכבר התחילה. כתובות כפולות מאוחדות. דפי אינדקס שמחליפים שם בתבנית וטופסי ביקורות ריקים מסוננים; לא נחסמים אתרים שלמים לפי סוג המקור. Google אינו ספק פעיל בגרסת DDGS המקובעת בפרויקט, ואין לסמוך על בקשה אליו שמועברת בשקט למצב אוטומטי.
3. **דירוג וסינון.** טוקניזציה ו־BM25 משותפים לשתי שכבות הדירוג. IDF הוא `log(N/df)` לפי שיעור 4, שקופיות 24–25, עם `k1=1.2`, `b=0.75`. תוצאה ללא כל התאמת שם מוסרת. התאמת שם חלשה יכולה להופיע כהתאמה אפשרית, אך אינה ראיה מספקת לסיכום. אחרי הדירוג נשמרים לכל היותר שני דפים מכל אתר, בלי להקדים תוצאה חלשה רק כדי לגוון אתרים.
4. **קטעים.** עד עשרה עמודים נקראים במקביל לפני בחירת חמשת המקורות הסופיים. הקטעים שומרים משפטים שלמים, עד 150 מילים, עם משפט חפיפה כשהוא נכנס במגבלה. משפט ארוך במיוחד מחולק לחלונות חופפים. תקלה בחילוץ מחזירה את קטע החיפוש. פרטי קשר ממוסכים לפני שליחת הקטעים למודל.
5. **התאמה לסיכום.** מקטע חייב להזכיר שם מלא או וריאציה מוכרת ברצף, ואת כל פרטי ההקשר שהוזנו, כדי להישלח לסיכום. קטעים כפולים מאוחדים. נבחרים עד שמונה קטעים לפי BM25, עד שלושה מכל מקור. ציון אפס אינו פוסל התאמה: כשמונח מופיע בכל המסמכים, IDF לפי נוסחת הקורס הוא אפס. כללי השם, ההקשר, החפיפה והמכסות הם בחירות הנדסיות, לא ערכים שנלמדו או הסתברויות זיהוי.
6. **תשובה וראיות.** המודל מנסח טענות ומחזיר ציטוטים. נבדקת הופעת הציטוט בתוך המקטע עצמו. קריאת מודל נוספת בודקת אם כל פרטי הטענה נתמכים בציטוטים. טענות שנדחו אינן מוצגות; כשל בבדיקה מציג את המקורות ללא סיכום. בדיקת מודל היא מסנן נוסף ואינה הוכחה לאמת או לזהות האדם. הממשק שומר ומציג את הציטוט המדויק וקישורו לכל משפט; אזהרת התאמה חלשה אינה נעלמת כשקיים גם סיכום.

הפרטים נשלחים לשירות החיפוש; כשמופעל Groq, הפרטים, המקטעים והטענות נשלחים גם לשירות הסיכום והאימות. אין מסד נתונים או היסטוריה קבועה; תוצאות נשמרות זמנית בזיכרון כמפורט בהמשך. `miani.retrieval` מתעד ספירות וזמנים ללא השמות והשאלות עצמם.

הפניות לחומר הקורס: שיעור 1, שקופיות 47/54/63/64 (יחידות טקסט, טוקניזציה ונרמול); שיעור 2, שקופיות 7/35 (ספירה והתאמה); שיעור 4, שקופיות 24–25 (BM25), 79/85/91 (מערך הערכה, MRR ו־P@K); שיעור 7, שקופיות 21/26/29–31 (אחזור ברשת, כפילויות וחילוץ עמודים). הרחבת חיפוש אינה מימוש Rocchio או WordNet; אימות טענות והחלטות הממשק הם רכיבי הנדסה של הפרויקט.

לבדיקת איכות הדירוג, `python evaluate.py input.json` משווה דירוגים מול תוויות רלוונטיות ידניות באותה קבוצת מועמדים. אין להשתמש במדדים ממבחנים סינתטיים כהוכחה לדיוק על הרשת כולה.

## בדיקות

```powershell
& .\.venv\Scripts\python.exe -m unittest -v
```

## פריסה ב־Railway

מקשרים שירות למאגר GitHub. ה־Dockerfile בונה את React ומעתיק את התוצאה לשרת FastAPI. ברירת המחדל של הקונטיינר מאזינה לפורט `PORT` של Railway. בדיקת התקינות משתמשת ב־`/health`. מגדירים `GROQ_API_KEY` במשתני השירות ומייצרים דומיין ציבורי תחת **Settings → Networking**.

## Consistent person summaries

The default search backend is an explicit ordered set (Wikipedia, Brave and Yahoo) instead of randomized auto selection or a single provider that may block a cloud server. Successful retrieval/evidence snapshots and verified reports are kept in bounded process-local RAM for five minutes. Empty results and model failures are not cached, so recovery remains possible. A recent positive raw-search snapshot can bridge provider failures for up to thirty minutes; nothing is written to disk, and restarting clears snapshots. Set MIANI_CACHE_ENABLED=0 to disable this behavior. This improves repeatability within one server process; it cannot make the changing public web globally deterministic.

Up to twelve candidates are ranked initially and up to ten pages are read before the final five sources are chosen. BM25 is supplemented by name/context matches, biographical cues and small transparent authority bonuses. Clear non-human entities are rejected, and the answer model must explicitly confirm a human subject. Unknown identity remains uncertain. Context may carry across name-anchored passages from the same source. All these cues, thresholds and cache durations are application choices, not learned probabilities or values prescribed by the lectures.

The UI presents one paragraph with inline source references and expandable evidence. The first supported sentence introduces the supplied name and occupation; later sentences avoid repeating the name or the same fact. Gender is never inferred from the name alone. Exact/near duplicate facts are removed and the support review also rejects semantic repetitions.
