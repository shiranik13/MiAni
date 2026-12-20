import type {
  OptionalFieldConfig,
  PipelineStage,
  SearchReport,
} from '../types/miani';

export const loadingSteps = [
  'מחפשים מקורות שמתאימים לשם',
  'מדרגים את התוצאות לפי רלוונטיות',
  'קוראים את הקטעים הרלוונטיים בעמודים',
  'מאמתים שכל משפט מבוסס על ציטוט',
];

export const answerCopy = {
  he: {
    direction: 'rtl' as const,
    details: 'מקורות',
    original: 'הקטע המלא מופיע באתר המקור.',
    statuses: {
      name_only: 'ייתכנו אזכורים של אנשים עם אותו שם.',
      weak_match:
        'חלק מהאזכורים עשויים להתייחס לאנשים אחרים. הסיכום כולל רק קטעים שהתאימו לפרטים שהזנתם.',
      model_unavailable: 'הסיכום לא נטען הפעם. אפשר לפתוח את המקורות.',
      no_summary:
        'מצאנו אזכורים, אבל אין בקטעים מספיק מידע כדי לסכם מה נאמר על האדם שחיפשתם.',
    },
  },
  en: {
    direction: 'ltr' as const,
    details: 'Sources',
    original: 'Read the full excerpt at the source.',
    statuses: {
      name_only: 'Some mentions may refer to other people with the same name.',
      weak_match:
        'Some mentions may refer to other people. The summary uses only passages matching your details.',
      model_unavailable: 'The summary did not load, but the sources are available.',
      no_summary: 'The excerpts do not give us enough to say more.',
    },
  },
};

export const optionalFields: OptionalFieldConfig[] = [
  {
    name: 'alias',
    label: 'שם באיות נוסף',
    inputLabel: 'שם מלא באיות נוסף',
    placeholder: 'למשל שם באנגלית',
  },
  {
    name: 'affiliation',
    label: 'ארגון או מוסד לימודים',
    inputLabel: 'שם הארגון או מוסד הלימודים',
    placeholder: 'למשל אוניברסיטת חיפה',
  },
  {
    name: 'field',
    label: 'תחום עיסוק',
    inputLabel: 'תחום העיסוק',
    placeholder: 'למשל מדעי המחשב',
  },
];

export const pipelineStages: PipelineStage[] = [
  {
    id: 'queries',
    title: 'הרחבת שאילתות',
    description:
      'המערכת מחפשת את השם עם ובלי מירכאות, משלבת את פרטי הדיוק שבחרתם, וכשהשם הוזן בעברית מוסיפה ניסיון תעתיק לאנגלית.',
    points: [
      'מניעת שאילתות כפולות לפני השליחה',
      'תמיכה בחיפוש בעברית ובאנגלית',
      'כשל בתעתיק אינו עוצר את החיפוש',
    ],
  },
  {
    id: 'retrieval',
    title: 'איסוף ואיחוד כפילויות',
    description:
      'נשלחות כמה שאילתות מבוקרות למנוע החיפוש. כתובות כפולות או כתובות עם פרמטרי מעקב מאוחדות לקישור נקי אחד.',
    points: [
      'הסרת פרמטרי מעקב מהכתובות',
      'שמירת כל המועמדים עד שלב הדירוג',
      'הרחבת חיפוש רק כשנמצאו מעט אתרים',
    ],
  },
  {
    id: 'ranking',
    title: 'דירוג וסינון',
    description:
      'התוצאות מדורגות באמצעות BM25 לפי רלוונטיות והתאמת שם. תוצאות ללא התאמת שם מוסרות, והתאמות חלקיות מסומנות בנפרד.',
    points: [
      'התאמה לשם המלא ולפרטי ההקשר',
      'עד שני עמודים מאותו אתר לגיוון',
      'תוצאה חלשה לא מקדימה תוצאה חזקה',
    ],
  },
  {
    id: 'passages',
    title: 'חילוץ קטעים ומיסוך',
    description:
      'המערכת קוראת עד חמישה עמודים מובילים ומחלקת אותם למשפטים שלמים. כתובות מייל ומספרי טלפון ממוסכים לפני שלב הסיכום.',
    points: [
      'קריאה מקבילית של העמודים המובילים',
      'חזרה לתקציר החיפוש אם העמוד חסום',
      'מיסוך פרטי קשר רגישים',
    ],
  },
  {
    id: 'recheck',
    title: 'אימות הקשר בקטע',
    description:
      'רק קטע שמזכיר את השם המלא ואת כל פרטי הדיוק שהוזנו נשלח לסיכום, כדי למנוע ערבוב בין אנשים עם אותו שם.',
    points: [
      'איחוד קטעים כפולים מאותו עמוד',
      'בחירת עד שמונה קטעים רלוונטיים',
      'הפרדה בין התאמה מלאה לחלקית',
    ],
  },
  {
    id: 'verify',
    title: 'בדיקת ציטוטים',
    description:
      'כל משפט נבדק מול הציטוט שהחזיר המודל. משפט שהציטוט שלו לא מופיע במקור או אינו תומך בו לא מוצג.',
    points: [
      'פתיחת הציטוט המדויק מתחת לכל משפט',
      'קישור ישיר לכל אתר מקור',
      'המקורות מוצגים גם בלי סיכום',
    ],
  },
];

export const samplePreviewReport: SearchReport = {
  language: 'he',
  status: 'summarized',
  weak_match: true,
  isPreview: true,
  source_count: 4,
  domain_count: 4,
  claims: [
    {
      text: 'נועה לוי הציגה מחקר בתחום אחזור המידע ועיבוד השפה העברית בכנס השנתי למדעי הנתונים בחיפה.',
      source_ids: [1, 2],
      evidence: [
        {
          source_id: 1,
          passage_id: 101,
          quote:
            'בהרצאתה המרכזית הציגה נועה לוי השוואה בין מודלי BM25 לשיטות דירוג סמנטיות עבור שאילתות קצרות בעברית.',
        },
        {
          source_id: 2,
          passage_id: 102,
          quote:
            'תוכניית הכנס כוללת את עבודת המחקר של נועה לוי מהפקולטה למדעי המידע באוניברסיטת חיפה.',
        },
      ],
    },
    {
      text: 'העבודה התמקדה בשיפור דיוק הציטוטים והפחתת טענות שאינן נתמכות בטקסט המקור.',
      source_ids: [3],
      evidence: [
        {
          source_id: 3,
          passage_id: 103,
          quote:
            'הצוות הדגיש כי בדיקה מדויקת של כל ציטוט מצמצמת משמעותית מקרים של ייחוס שגוי.',
        },
      ],
    },
  ],
  sources: [
    {
      id: 1,
      title: 'סיכום כנס מדעי הנתונים ואחזור המידע',
      url: 'https://example.org/conference',
      domain: 'conference.example.org',
      snippet:
        'בהרצאתה המרכזית הציגה נועה לוי השוואה בין מודלי BM25 לשיטות דירוג סמנטיות עבור שאילתות קצרות בעברית, תוך התמקדות בחילוץ משפטים שלמים ובקרת איכות על ציטוטים.',
      summary_eligible: true,
    },
    {
      id: 2,
      title: 'תוכניית המושב — הפקולטה למדעי המידע',
      url: 'https://example.edu/program',
      domain: 'info.example.edu',
      snippet:
        'תוכניית הכנס כוללת את עבודת המחקר של נועה לוי מהפקולטה למדעי המידע באוניברסיטת חיפה, העוסקת בזיהוי אזכורים אישיים במקורות פתוחים.',
      summary_eligible: true,
    },
    {
      id: 3,
      title: 'ראיון: איך בונים סיכום שאפשר לסמוך עליו',
      url: 'https://example.news/interview',
      domain: 'techreview.example.news',
      snippet:
        'הצוות הדגיש כי בדיקה מדויקת של כל ציטוט מצמצמת משמעותית מקרים של ייחוס שגוי, ומאפשרת לבדוק כל טענה ישירות באתר המקור.',
      summary_eligible: true,
    },
    {
      id: 4,
      title: 'פרופיל עמוד ספורט — נועה לוי',
      url: 'https://example.com/archive-profile',
      domain: 'archive.example.com',
      snippet:
        'עמוד אזכור קצר הכולל את השם בלבד ללא התאמה למוסד הלימודים או לתחום העיסוק שהוזנו, ולכן לא נכלל בסיכום.',
      summary_eligible: false,
    },
  ],
};
