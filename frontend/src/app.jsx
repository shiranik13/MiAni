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
  name_only: 'האזכורים עשויים להתייחס לאנשים שונים עם אותו שם. אפשר להוסיף ארגון או תחום עיסוק כדי לדייק.',
  weak_match: 'נמצאו אזכורי שם, אבל אף קטע לא כלל את כל הפרטים שהזנת. אפשר לבדוק את המקורות או לנסות איות אחר.',
  model_unavailable: 'מודל הסיכום אינו זמין כרגע. המקורות שנמצאו מופיעים למטה.',
  no_summary: 'לא היה מספיק מידע בקטעי המקור כדי ליצור סיכום.',
  summarized: 'הסיכום מציג קטעים שהמודל בחר מתוך המקורות, בשפת המקור.',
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

function Source({ source }) {
  return (
    <li className="source" id={`source-${source.id}`}>
      <a className="source-link" href={source.url} target="_blank" rel="noopener noreferrer" dir="auto">
        {source.title}
      </a>
      <p className="source-meta">
        <bdi>[{source.id}] {source.domain}</bdi>
        {source.matched_hints.length > 0 && ' · התאמה לפרטים שהוזנו'}
      </p>
      <p dir="auto">{source.snippet}</p>
    </li>
  );
}

function Report({ report, notice }) {
  return (
    <div className="report">
      <p className="notice">{notice}</p>
      {report.claims.length > 0 && (
        <div className="summary-block">
          <h3>מה נמצא במקורות</h3>
          <ul>
            {report.claims.map((claim) => (
              <li key={claim.source_ids.join('-')} dir="auto">
                {claim.text}
                {claim.source_ids.map((id) => (
                  <a key={id} className="citation" href={`#source-${id}`} aria-label={`מקור ${id}`}>
                    [{id}]
                  </a>
                ))}
              </li>
            ))}
          </ul>
        </div>
      )}
      <ol className="sources">
        {report.sources.map((source) => <Source key={source.id} source={source} />)}
      </ol>
    </div>
  );
}

function Results({ busy, feedback, report }) {
  const panel = useRef(null);
  const count = report?.sources.length;
  const countLabel = count === 1 ? 'מקור אחד' : `${count} מקורות`;
  const message = report ? statusMessages[report.status] : '';
  const notice = report?.name_only ? `${statusMessages.name_only} ${message}` : message;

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
        {report ? `${countLabel}. ${notice}` : `${feedback.title} ${feedback.description}`}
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
          description: 'אפשר לבדוק את האיות, להוסיף שם באנגלית או לנסות עם פחות פרטים.',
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
