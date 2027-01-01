/**
 * @license
 * SPDX-License-Identifier: Apache-2.0
 */

import React, { useEffect, useRef, useState } from 'react';
import { MotionConfig, motion } from 'framer-motion';
import { Navbar } from './components/Navbar';
import { SearchBar } from './components/SearchBar';
import { ResultsView } from './components/ResultsView';
import { HowItWorks } from './components/HowItWorks';
import { samplePreviewReport } from './data/mianiContent';
import type {
  FeedbackMessage,
  SearchReport,
  SearchRequestPayload,
} from './types/miani';

const EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];
const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/+$/, '');

export default function App() {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<FeedbackMessage | null>(null);
  const [report, setReport] = useState<SearchReport | null>(null);
  const [suggestion, setSuggestion] = useState<{ name: string; request: SearchRequestPayload } | null>(null);
  const [confirmedName, setConfirmedName] = useState('');
  const nameInputRef = useRef<HTMLInputElement | null>(null);
  const activeSearch = useRef<AbortController | null>(null);
  useEffect(() => () => activeSearch.current?.abort(), []);

  const isIdle = !busy && !report && !feedback;

  function showSample() {
    activeSearch.current?.abort();
    activeSearch.current = null;
    setBusy(false);
    setFeedback(null);
    setSuggestion(null);
    setReport(samplePreviewReport);
  }

  function resetAll() {
    activeSearch.current?.abort();
    activeSearch.current = null;
    setBusy(false);
    setReport(null);
    setFeedback(null);
    setSuggestion(null);
    window.setTimeout(() => {
      nameInputRef.current?.focus({ preventScroll: true });
    }, 80);
  }

  async function handleSearch(request: SearchRequestPayload) {
    activeSearch.current?.abort();
    const language = /\p{Script=Hebrew}/u.test(request.name) ? 'he' : 'en';
    setBusy(true);
    setReport(null);
    setFeedback(null);
    setSuggestion(null);

    const controller = new AbortController();
    activeSearch.current = controller;
    const timeout = window.setTimeout(() => controller.abort(), 180000);

    try {
      const response = await fetch(`${API_BASE}/api/search`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(request),
        signal: controller.signal,
      });

      const contentType = response.headers.get('content-type') || '';
      if (!contentType.includes('application/json')) {
        setFeedback({
          title: 'שרת החיפוש לא מחובר כאן',
          description:
            'שירות החיפוש לא זמין כרגע. אפשר לנסות שוב בעוד רגע.',
          tone: 'error',
        });
        return;
      }

      const payload = await response.json();
      if (controller.signal.aborted || activeSearch.current !== controller) return;

      if (response.status === 422) {
        setFeedback({
          title: 'בדקו את הפרטים שהזנתם',
          description:
            'יש להזין שם פרטי ושם משפחה, ולהשתמש בפרטים כלליים ללא מספרי טלפון או כתובות מייל.',
          tone: 'error',
        });
      } else if (!response.ok) {
        throw new Error(typeof payload.detail === 'string' ? payload.detail : '');
      } else if (payload.status === 'name_suggestion' && typeof payload.suggested_name === 'string') {
        setConfirmedName('');
        setSuggestion({ name: payload.suggested_name, request });
      } else if (payload.status === 'unconfirmed_person') {
        setFeedback({
          title: 'לא נמצאו מקורות מזוהים על אדם',
          description: 'המקורות שנמצאו אינם מבססים מידע על אדם מסוים. ייתכן שהם עוסקים במקום, בעסק או בנושא אחר. נסו שם מלא והוסיפו פרט שיעזור לדייק.',
          tone: 'empty',
        });
      } else if (Array.isArray(payload.sources) && payload.sources.length > 0) {
        setReport({ ...payload, language });
      } else {
        setFeedback({
          title: 'לא נמצאו אזכורים תואמים',
          description: 'בחיפוש הזה לא הופיעו מקורות עם השם שהזנתם.',
          tone: 'empty',
        });
      }
    } catch (error) {
      if (activeSearch.current !== controller) return;
      const err = error as Error;
      setFeedback({
        title: 'החיפוש נעצר',
        description:
          err.name === 'AbortError'
            ? 'החיפוש ארך יותר מהצפוי. נסו שוב או הוסיפו פרט שיעזור לדייק.'
            : err.message || 'אפשר לנסות שוב בעוד רגע.',
        tone: 'error',
      });
    } finally {
      window.clearTimeout(timeout);
      if (activeSearch.current === controller) {
        activeSearch.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <MotionConfig reducedMotion="user">
      <div className="flex min-h-screen flex-col bg-[var(--color-paper)] text-[var(--color-ink)]">
        <Navbar />

        <main id="top" className="flex-1">
          <section
            aria-labelledby="headline"
            className={`mx-auto w-full max-w-[920px] px-5 transition-[padding] duration-300 md:px-6 ${
              isIdle ? 'pt-14 pb-16 md:pt-20 md:pb-20' : 'pt-10 pb-14 md:pt-12 md:pb-16'
            }`}
          >
            <div className="mx-auto max-w-[640px] text-center">
              <h1
                id="headline"
                className={`font-display font-bold leading-[1.08] tracking-[-0.02em] text-[var(--color-ink)] transition-[font-size] duration-200 ${
                  isIdle
                    ? 'text-[clamp(2.5rem,5.4vw,3.9rem)]'
                    : 'text-[clamp(1.9rem,3.4vw,2.5rem)]'
                }`}
                style={{ textWrap: 'balance' }}
              >
                מה מופיע עליכם{' '}
                <span className="text-[var(--color-lapis)]">ברשת?</span>
              </h1>

              {isIdle && (
                <motion.p
                  initial={{ opacity: 0, y: 8 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.45, delay: 0.06, ease: EASE }}
                  className="mx-auto mt-4 max-w-[46ch] text-[1.05rem] leading-[1.68] text-[var(--color-ink-muted)]"
                >
                  חפשו שם וקבלו תשובה שמראה את הקטעים והקישורים שעליהם היא מבוססת.
                </motion.p>
              )}
            </div>

            <motion.div
              initial={{ opacity: 0, y: 14 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.5, delay: 0.1, ease: EASE }}
              className={`mx-auto w-full max-w-[760px] ${isIdle ? 'mt-9' : 'mt-7'}`}
            >
              <SearchBar
                busy={busy}
                nameInputRef={nameInputRef}
                onSearch={handleSearch}
                onShowSample={showSample}
                showSampleHint={isIdle}
                confirmedName={confirmedName}
              />
            </motion.div>

            {suggestion && (
              <div dir="rtl" className="mx-auto mt-4 max-w-[760px] rounded-xl border border-[var(--color-line)] bg-[var(--color-surface)] p-4">
                <p className="font-medium">האם התכוונת ל־<bdi>{suggestion.name}</bdi>?</p>
                <div className="mt-3 flex flex-wrap gap-3 text-sm">
                  <button type="button" className="rounded-lg bg-[var(--color-lapis)] px-4 py-2 text-white"
                    onClick={() => {
                      setConfirmedName(suggestion.name);
                      void handleSearch({ ...suggestion.request, name: suggestion.name, spelling_confirmed: true });
                    }}>כן, חיפוש בשם הזה</button>
                  <button type="button" className="rounded-lg border border-[var(--color-line)] px-4 py-2"
                    onClick={() => void handleSearch({ ...suggestion.request, spelling_confirmed: true })}>
                    חיפוש כפי שהקלדתי
                  </button>
                </div>
              </div>
            )}

            <ResultsView
              busy={busy}
              feedback={feedback}
              report={report}
              onReset={resetAll}
            />
          </section>

          <HowItWorks />
        </main>

        <footer className="border-t border-[var(--color-line)]/80">
          <div className="mx-auto w-full max-w-[920px] px-5 py-6 text-center text-[0.8rem] text-[var(--color-ink-muted)] md:px-6">
            אין היסטוריית חיפושים קבועה. תוצאות נשמרות בזיכרון לזמן קצר כדי לייצב חיפושים חוזרים. הפרטים וקטעי המקורות נשלחים לשירותי החיפוש והסיכום בזמן החיפוש.
          </div>
        </footer>
      </div>
    </MotionConfig>
  );
}
