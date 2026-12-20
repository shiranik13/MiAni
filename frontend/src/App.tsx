/**
 * @license
 * SPDX-License-Identifier: Apache-2.0
 */

import React, { useRef, useState } from 'react';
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

export default function App() {
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState<FeedbackMessage | null>(null);
  const [report, setReport] = useState<SearchReport | null>(null);
  const nameInputRef = useRef<HTMLInputElement | null>(null);

  const isIdle = !busy && !report && !feedback;

  function showSample() {
    setBusy(false);
    setFeedback(null);
    setReport(samplePreviewReport);
  }

  function resetAll() {
    setBusy(false);
    setReport(null);
    setFeedback(null);
    window.setTimeout(() => {
      nameInputRef.current?.focus({ preventScroll: true });
    }, 80);
  }

  async function handleSearch(request: SearchRequestPayload) {
    const language = /\p{Script=Hebrew}/u.test(request.name) ? 'he' : 'en';
    setBusy(true);
    setReport(null);
    setFeedback(null);

    const controller = new AbortController();
    const timeout = window.setTimeout(() => controller.abort(), 100000);

    try {
      const response = await fetch('/api/search', {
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
            'הממשק מוכן לעבודה מול שרת FastAPI בנתיב /api/search. אפשר לטעון דוגמה משורת החיפוש כדי לראות את התצוגה המלאה.',
          tone: 'error',
        });
        return;
      }

      const payload = await response.json();

      if (response.status === 422) {
        setFeedback({
          title: 'בדקו את הפרטים שהזנתם',
          description:
            'יש להזין שם פרטי ושם משפחה, ולהשתמש בפרטים כלליים ללא מספרי טלפון או כתובות מייל.',
          tone: 'error',
        });
      } else if (!response.ok) {
        throw new Error(typeof payload.detail === 'string' ? payload.detail : '');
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
      setBusy(false);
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
              <motion.h1
                id="headline"
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.45, ease: EASE }}
                className={`font-display font-bold leading-[1.08] tracking-[-0.02em] text-[var(--color-ink)] transition-all duration-300 ${
                  isIdle
                    ? 'text-[clamp(2.5rem,5.4vw,3.9rem)]'
                    : 'text-[clamp(1.9rem,3.4vw,2.5rem)]'
                }`}
                style={{ textWrap: 'balance' }}
              >
                מה מופיע עליכם{' '}
                <span className="text-[var(--color-lapis)]">ברשת?</span>
              </motion.h1>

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
              />
            </motion.div>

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
            האפליקציה לא שומרת היסטוריית חיפושים. הפרטים שבחרתם נשלחים רק בזמן החיפוש.
          </div>
        </footer>
      </div>
    </MotionConfig>
  );
}
