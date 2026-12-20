import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const initialFeedback = {
  title: 'החיפוש מתחיל בשם שלכם',
  description: 'כאן יופיעו האזכורים שנמצאו, עם קישורים לעמודים המקוריים.',
};

const loadingFeedback = {
  title: 'מחפשים ברשת…',
  description: 'מחפשים ברשת מקורות שמתאימים לפרטים שהזנתם.',
};

const answerCopy = {
  he: {
    direction: 'rtl',
    details: 'עוד מהחיפוש',
    original: 'הקטע המלא מופיע באתר המקור.',
    statuses: {
      name_only: 'חלק מהאזכורים עשויים להשתייך לאנשים אחרים עם אותו שם.',
      weak_match: 'המקורות לא מזכירים את כל הפרטים שהזנתם.',
      model_unavailable: 'הסיכום לא נטען הפעם. אפשר לפתוח את המקורות.',
      no_summary: 'מצאנו אזכורים, אבל אין בקטעים מספיק מידע כדי לסכם מה נאמר על האדם שחיפשתם.',
    },
  },
  en: {
    direction: 'ltr',
    details: 'More from your search',
    original: 'Read the full excerpt at the source.',
    statuses: {
      name_only: 'Some mentions may refer to other people with the same name.',
      weak_match: 'The sources do not mention all the details you entered.',
      model_unavailable: 'The summary did not load, but the sources are available.',
      no_summary: 'The excerpts do not give us enough to say more.',
    },
  },
};

const fields = [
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
    placeholder: 'שם הארגון או המוסד כפי שהוא מופיע ברשת',
  },
  {
    name: 'field',
    label: 'תחום עיסוק',
    inputLabel: 'תחום העיסוק',
    placeholder: 'למשל עיצוב, משפטים או מדעי המחשב',
  },
];

function OptionalField({ name, label, inputLabel, placeholder }) {
  const [enabled, setEnabled] = useState(false);

  return (
    <div className="option">
      <label>
        <input
          type="checkbox"
          checked={enabled}
          onChange={(event) => setEnabled(event.target.checked)}
          aria-controls={name}
        />
        {label}
      </label>
      <input
        id={name}
        name={name}
        type="text"
        aria-label={inputLabel}
        dir="auto"
        maxLength={80}
        placeholder={placeholder}
        hidden={!enabled}
        disabled={!enabled}
        required={enabled}
      />
    </div>
  );
}

function SearchForm({ busy, onSearch }) {
  function submit(event) {
    event.preventDefault();
    if (!busy) onSearch(Object.fromEntries(new FormData(event.currentTarget)));
  }

  return (
    <section className="panel search-panel" aria-labelledby="search-heading">
      <h2 id="search-heading">חיפוש לפי שם</h2>
      <form onSubmit={submit}>
        <label htmlFor="name">שם מלא</label>
        <input
          id="name"
          name="name"
          type="text"
          dir="auto"
          placeholder="שם פרטי ושם משפחה"
          minLength={3}
          maxLength={80}
          required
        />
        <fieldset>
          <legend>פרטים שיעזרו לדייק</legend>
          {fields.map((field) => <OptionalField key={field.name} {...field} />)}
        </fieldset>
        <button className="submit" type="submit" disabled={busy}>
          חיפוש ברשת <span className="lens" aria-hidden="true" />
        </button>
        <p className="form-note">
          השם והפרטים שתבחרו יישלחו לשירות החיפוש. האפליקציה לא שומרת היסטוריה.
        </p>
      </form>
    </section>
  );
}

function SourceLink({ source, label = source.title }) {
  return (
    <a className="source-link" href={source.url} target="_blank" rel="noopener noreferrer" title={source.title}>
      <bdi>{label}</bdi>
    </a>
  );
}

function Source({ source, language }) {
  const snippet = source.snippet;
  const preview = language === 'he'
    ? snippet.replace(/^[^·\p{Script=Hebrew}]{1,40} ·\s*/u, '')
    : snippet;
  const letters = preview.match(/\p{L}/gu) ?? [];
  const sameLanguage = language !== 'he'
    || letters.filter((letter) => /\p{Script=Hebrew}/u.test(letter)).length > letters.length / 2;

  return (
    <li className="source">
      <SourceLink source={source} />
      <p className="source-meta">
        <bdi>{source.domain}</bdi>
      </p>
      <p dir="auto">{sameLanguage ? preview : answerCopy[language].original}</p>
    </li>
  );
}

function Report({ report, notice }) {
  const { language } = report;
  const copy = answerCopy[language];
  const sourcesById = new Map(report.sources.map((source) => [source.id, source]));
  const findings = report.claims.map((claim) => ({
    parts: claim.text.split('[[source]]'),
    source: sourcesById.get(claim.source_ids[0]),
    label: claim.link_text,
  })).filter(({ parts, source, label }) => parts.length === 2 && source && label);

  return (
    <div className="report" lang={language} dir={copy.direction}>
      <div className="summary-block">
        {findings.map(({ parts, source, label }, index) => {
          const linkLabel = language === 'he' && label === source.domain && source.domain.endsWith('.wikipedia.org')
            ? 'ויקיפדיה'
            : label;
          return (
            <p key={source.id} className={index === 0 ? 'answer-lead' : undefined}>
              {parts[0]}<SourceLink source={source} label={linkLabel} />{parts[1]}
            </p>
          );
        })}
        {notice && <p className="answer-note">{notice}</p>}
      </div>
      <details className="source-details" open={!findings.length}>
        <summary>{copy.details}</summary>
        <ol className="sources">
          {report.sources.map((source) => (
            <Source key={source.id} source={source} language={language} />
          ))}
        </ol>
      </details>
    </div>
  );
}

function Results({ busy, feedback, report }) {
  const panel = useRef(null);
  const count = report?.sources.length;
  const countLabel = count === 1 ? 'מקור אחד' : `${count} מקורות`;
  const statuses = answerCopy[report?.language ?? 'he'].statuses;
  const notice = [
    report?.name_only && statuses.name_only,
    report && statuses[report.status],
  ].filter(Boolean).join(' ');

  useEffect(() => {
    if (!busy && (report || feedback !== initialFeedback) && matchMedia('(max-width: 720px)').matches) {
      panel.current?.scrollIntoView({ block: 'nearest' });
    }
  }, [busy, feedback, report]);

  return (
    <section
      ref={panel}
      className="panel results-panel"
      aria-labelledby="results-heading"
      aria-busy={busy}
    >
      <div className="results-top">
        <h2 id="results-heading">תוצאות החיפוש</h2>
        {report && <span className="result-count">{countLabel}</span>}
      </div>
      <p className="sr-only" role="status">
        {report ? countLabel : `${feedback.title} ${feedback.description}`}
      </p>
      {report ? (
        <Report report={report} notice={notice} />
      ) : (
        <div className="empty-view">
          <div className="paper-art" aria-hidden="true">
            <div className="paper-back" />
            <div className="paper-front"><i /><i /><i /></div>
            <span className="paper-lens" />
          </div>
          <h3>{feedback.title}</h3>
          <p>{feedback.description}</p>
        </div>
      )}
    </section>
  );
}

function App() {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(initialFeedback);
  const [report, setReport] = useState(null);

  async function search(request) {
    const language = /\p{Script=Hebrew}/u.test(request.name) ? 'he' : 'en';
    setBusy(true);
    setReport(null);
    setFeedback(loadingFeedback);
    try {
      const response = await fetch('/api/search', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(request),
      });
      const payload = await response.json();
      if (response.status === 422) {
        setFeedback({
          title: 'בדקו את הפרטים שהזנתם',
          description: 'יש להזין שם פרטי ושם משפחה, ולהשתמש בפרטים כלליים בשדות הנוספים.',
        });
      } else if (!response.ok) {
        throw new Error(typeof payload.detail === 'string' ? payload.detail : '');
      } else if (payload.sources.length) {
        setReport({ ...payload, language });
      } else {
        setFeedback({
          title: 'לא נמצאו אזכורים תואמים',
          description: 'בחיפוש הזה לא הופיעו מקורות עם השם שהזנתם.',
        });
      }
    } catch (error) {
      setFeedback({
        title: 'החיפוש נעצר',
        description: error.message || 'אפשר לנסות שוב בעוד רגע.',
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <header className="topbar">
        <div className="shell topbar-inner">
          <a className="brand" href="/" aria-label="MiAni, דף הבית">
            <span className="brand-mark" aria-hidden="true"><i /></span>
            <bdi>MiAni</bdi>
          </a>
          <span className="environment"><i aria-hidden="true" /> גרסה מקומית</span>
        </div>
      </header>
      <main className="shell">
        <section className="intro" aria-labelledby="headline">
          <h1 id="headline">מה מופיע עליכם <span>ברשת?</span></h1>
          <p>גלו איפה השם שלכם מופיע ברשת וקבלו תשובה עם קישורים למקורות.</p>
        </section>
        <div className="workspace">
          <SearchForm busy={busy} onSearch={search} />
          <Results busy={busy} feedback={feedback} report={report} />
        </div>
      </main>
    </>
  );
}

createRoot(document.getElementById('root')).render(<App />);
