import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './style.css';

const initialFeedback = {
  title: 'החיפוש מתחיל בשם שלך',
  description: 'כאן יופיעו האזכורים שנמצאו, עם קישורים לעמודים המקוריים.',
};

const loadingFeedback = {
  title: 'מחפשים ברשת…',
  description: 'בודקים אזכורים פומביים ומדרגים את המקורות לפי ההתאמה לפרטים שלך.',
};

const statusMessages = {
  name_only: 'האזכורים יכולים להתייחס לאנשים שונים עם אותו שם.',
  weak_match: 'מצאתי את השם, אבל אף קטע לא כלל את כל הפרטים שהזנת.',
  model_unavailable: 'מצאתי מקורות, אבל הסיכום לא זמין כרגע.',
  no_summary: 'מצאתי אזכורים, אבל אין בהם מספיק מידע לסיכום.',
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
          השם והפרטים שתבחרי יישלחו לשירות החיפוש. האפליקציה לא שומרת היסטוריה.
        </p>
      </form>
    </section>
  );
}

function SourceLink({ source, inline = false }) {
  const label = inline && source.title.length > 64 ? source.domain : source.title;
  return (
    <a className="source-link" href={source.url} target="_blank" rel="noopener noreferrer" title={source.title}>
      <bdi>{label}</bdi>
    </a>
  );
}

function Source({ source }) {
  return (
    <li className="source">
      <SourceLink source={source} />
      <p className="source-meta">
        <bdi>{source.domain}</bdi>
        {source.matched_hints.length > 0 && ' · התאמה לפרטים שהוזנו'}
      </p>
      <p dir="auto">{source.snippet}</p>
    </li>
  );
}

function Report({ report, notice }) {
  const sourcesById = new Map(report.sources.map((source) => [source.id, source]));
  const findings = report.claims.map((claim) => ({
    text: claim.text,
    sources: claim.source_ids.map((id) => sourcesById.get(id)).filter(Boolean),
  })).filter((finding) => finding.sources.length);

  return (
    <div className="report">
      <div className="summary-block">
        <h3>{findings.length ? 'מה הרשת מצאה על השם שלך?' : 'מה מצאתי בחיפוש?'}</h3>
        {findings.map((finding) => (
          <p key={`${finding.sources.map((source) => source.id).join('-')}:${finding.text}`}>
            {'במקור '}
            {finding.sources.map((source, index) => (
              <React.Fragment key={source.id}>
                {index > 0 && ' וגם במקור '}
                <SourceLink source={source} inline />
              </React.Fragment>
            ))}
            {' מופיע האזכור '}
            <q><bdi>{finding.text}</bdi></q>
          </p>
        ))}
        {notice && <p className="answer-note">{notice}</p>}
      </div>
      <details className="source-details" open={!findings.length}>
        <summary>כל המקורות מהחיפוש</summary>
        <ol className="sources">
          {report.sources.map((source) => <Source key={source.id} source={source} />)}
        </ol>
      </details>
    </div>
  );
}

function Results({ busy, feedback, report }) {
  const panel = useRef(null);
  const count = report?.sources.length;
  const countLabel = count === 1 ? 'מקור אחד' : `${count} מקורות`;
  const notice = [
    report?.name_only && statusMessages.name_only,
    report && statusMessages[report.status],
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
        {report ? [countLabel, notice].filter(Boolean).join('. ') : `${feedback.title} ${feedback.description}`}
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
          title: 'בדקי את הפרטים שהזנת',
          description: 'יש להזין שם פרטי ושם משפחה, ולהשתמש בפרטים כלליים בשדות הנוספים.',
        });
      } else if (!response.ok) {
        throw new Error(typeof payload.detail === 'string' ? payload.detail : '');
      } else if (payload.sources.length) {
        setReport(payload);
      } else {
        setFeedback({
          title: 'לא נמצאו אזכורים תואמים',
          description: 'בחיפוש הזה לא הופיעו מקורות עם השם שהזנת.',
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
          <h1 id="headline">מה מופיע עליי <span>ברשת?</span></h1>
          <p>חפשי אזכורים פומביים של שמך וקבלי סיכום עם קישור לכל מקור.</p>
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
