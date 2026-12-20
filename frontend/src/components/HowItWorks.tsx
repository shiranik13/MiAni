import React, { useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { Check } from 'lucide-react';
import { pipelineStages } from '../data/mianiContent';

const EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];

export function HowItWorks() {
  const [activeId, setActiveId] = useState(pipelineStages[0].id);
  const activeIndex = Math.max(
    0,
    pipelineStages.findIndex((stage) => stage.id === activeId),
  );
  const active = pipelineStages[activeIndex];

  return (
    <section
      id="how"
      aria-labelledby="how-heading"
      className="mx-auto w-full max-w-[920px] px-5 pb-20 md:px-6 md:pb-24"
    >
      <div className="overflow-hidden rounded-2xl border border-[var(--color-line)] bg-[var(--color-surface)] shadow-[0_10px_32px_-22px_rgba(26,27,30,0.16)]">
        <div className="border-b border-[var(--color-line)] px-6 py-5 md:px-8">
          <h2
            id="how-heading"
            className="font-display text-[1.65rem] font-bold leading-tight text-[var(--color-ink)]"
          >
            איך זה עובד
          </h2>
          <p className="mt-1 text-[0.9rem] text-[var(--color-ink-muted)]">
            לחצו על כל שלב כדי לראות איך החיפוש והאימות מתבצעים.
          </p>
        </div>

        <div className="grid md:grid-cols-12">
          {/* Numbered stage list */}
          <div
            role="tablist"
            aria-label="שלבי העבודה"
            className="flex flex-col border-b border-[var(--color-line)] md:col-span-5 md:border-b-0 md:border-l"
          >
            {pipelineStages.map((stage, index) => {
              const isActive = stage.id === activeId;
              return (
                <button
                  key={stage.id}
                  type="button"
                  role="tab"
                  aria-selected={isActive}
                  onClick={() => setActiveId(stage.id)}
                  className={`relative flex items-center gap-3 border-b border-[var(--color-line)] px-5 py-3.5 text-right text-[0.94rem] transition-colors last:border-b-0 md:px-6 ${
                    isActive
                      ? 'bg-[var(--color-paper)]/80 font-semibold text-[var(--color-ink)]'
                      : 'text-[var(--color-ink-muted)] hover:bg-[var(--color-paper)]/45 hover:text-[var(--color-ink)]'
                  }`}
                >
                  {isActive && (
                    <motion.span
                      layoutId="how-active-bar"
                      transition={{ duration: 0.24, ease: EASE }}
                      aria-hidden="true"
                      className="absolute inset-y-0 right-0 w-[2.5px] bg-[var(--color-lapis)]"
                    />
                  )}
                  <span
                    className={`flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[0.78rem] font-semibold ${
                      isActive
                        ? 'bg-[var(--color-lapis)] text-white'
                        : 'bg-[var(--color-paper)] text-[var(--color-ink-muted)]'
                    }`}
                  >
                    {index + 1}
                  </span>
                  <span>{stage.title}</span>
                </button>
              );
            })}
          </div>

          {/* Structured stage detail card */}
          <div className="flex flex-col justify-center bg-[var(--color-paper)]/45 p-6 md:col-span-7 md:p-8">
            <AnimatePresence mode="wait">
              <motion.div
                key={active.id}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.24, ease: EASE }}
              >
                <div className="text-[0.82rem] font-medium text-[var(--color-lapis)]">
                  שלב {activeIndex + 1} מתוך {pipelineStages.length}
                </div>

                <h3 className="font-display mt-2 text-[1.6rem] font-bold leading-snug text-[var(--color-ink)]">
                  {active.title}
                </h3>

                <p className="mt-3 text-[0.96rem] leading-[1.74] text-[var(--color-ink)]/88">
                  {active.description}
                </p>

                <ul className="mt-5 space-y-2 border-t border-[var(--color-line)] pt-4">
                  {active.points.map((point) => (
                    <li
                      key={point}
                      className="flex items-start gap-2 text-[0.9rem] leading-[1.55] text-[var(--color-ink)]"
                    >
                      <Check
                        className="mt-1 h-4 w-4 shrink-0 text-[var(--color-verified)]"
                        aria-hidden="true"
                      />
                      <span>{point}</span>
                    </li>
                  ))}
                </ul>
              </motion.div>
            </AnimatePresence>
          </div>
        </div>
      </div>
    </section>
  );
}
