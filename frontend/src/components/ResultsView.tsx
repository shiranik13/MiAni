import { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import {
  AlertCircle,
  AlertTriangle,
  Check,
  ChevronDown,
  ExternalLink,
  RotateCcw,
} from 'lucide-react';
import { answerCopy, loadingSteps } from '../data/mianiContent';
import type { ClaimItem, FeedbackMessage, SearchReport, SourceItem } from '../types/miani';

type SourceFilter = 'all' | 'eligible' | 'possible';

interface ResultsViewProps {
  busy: boolean;
  feedback: FeedbackMessage | null;
  report: SearchReport | null;
  onReset: () => void;
}

const EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];

function LoadingState() {
  const [stepIndex, setStepIndex] = useState(0);

  useEffect(() => {
    const id = window.setInterval(() => {
      setStepIndex((prev) => (prev + 1) % loadingSteps.length);
    }, 1700);
    return () => window.clearInterval(id);
  }, []);

  return (
    <motion.div
      key="loading-state"
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      exit={{ opacity: 0, y: -8 }}
      transition={{ duration: 0.28, ease: EASE }}
      className="mt-10 border-t border-[var(--color-line)] pt-10"
    >
      <div className="mx-auto max-w-[420px] space-y-3">
        {loadingSteps.map((label, idx) => {
          const done = idx < stepIndex;
          const active = idx === stepIndex;
          return (
            <div
              key={label}
              className={`flex items-center justify-between gap-3 text-[0.94rem] transition-opacity duration-300 ${
                active
                  ? 'font-medium text-[var(--color-ink)] opacity-100'
                  : done
                    ? 'text-[var(--color-verified)] opacity-85'
                    : 'text-[var(--color-ink-muted)] opacity-45'
              }`}
            >
              <span>{label}</span>
              <span className="flex h-5 w-5 shrink-0 items-center justify-center">
                {done ? (
                  <Check className="h-4 w-4" aria-hidden="true" />
                ) : active ? (
                  <motion.span
                    animate={{ opacity: [0.35, 1, 0.35] }}
                    transition={{ repeat: Infinity, duration: 1.2, ease: 'easeInOut' }}
                    className="h-2 w-2 rounded-full bg-[var(--color-lapis)]"
                  />
                ) : null}
              </span>
            </div>
          );
        })}
      </div>
    </motion.div>
  );
}

function ClaimEntry({
  claim,
  index,
  sourcesById,
  language,
  onJumpToSource,
}: {
  claim: ClaimItem;
  index: number;
  sourcesById: Map<number, SourceItem>;
  language: 'he' | 'en';
  onJumpToSource: (sourceId: number) => void;
}) {
  const [expanded, setExpanded] = useState(index === 0);
  const evidence = claim.evidence ?? [];

  return (
    <motion.article
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.32, delay: index * 0.05, ease: EASE }}
      className="border-b border-[var(--color-line)] py-6 first:pt-2 last:border-b-0"
    >
      <p
        className={`${
          index === 0
            ? 'text-[1.16rem] font-medium leading-[1.78] md:text-[1.24rem]'
            : 'text-[1.05rem] leading-[1.78]'
        } max-w-[68ch] text-[var(--color-ink)]`}
      >
        {claim.text}
      </p>

      {evidence.length > 0 && (
        <div className="mt-3">
          <button
            type="button"
            onClick={() => setExpanded((prev) => !prev)}
            aria-expanded={expanded}
            className="inline-flex items-center gap-1.5 text-[0.84rem] font-medium text-[var(--color-lapis)] transition-opacity hover:opacity-80"
          >
            <span>
              {language === 'he'
                ? 'הקטעים שעליהם מבוסס המשפט'
                : 'Evidence for this sentence'}
            </span>
            <ChevronDown
              className={`h-3.5 w-3.5 transition-transform duration-200 ${
                expanded ? 'rotate-180' : ''
              }`}
              aria-hidden="true"
            />
          </button>

          <AnimatePresence initial={false}>
            {expanded && (
              <motion.div
                initial={{ opacity: 0, y: -4 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -4 }}
                transition={{ duration: 0.2, ease: EASE }}
                className="mt-3.5 space-y-3"
              >
                {evidence.map((item, i) => {
                  const source = sourcesById.get(item.source_id);
                  return (
                    <blockquote
                      key={`${item.passage_id}-${i}`}
                      dir="auto"
                      className="rounded-xl bg-[var(--color-paper)] px-4 py-3.5 text-[0.92rem] leading-[1.7] text-[var(--color-ink)]/90"
                    >
                      <p>״{item.quote}״</p>
                      {source && (
                        <button
                          type="button"
                          onClick={() => onJumpToSource(item.source_id)}
                          className="mt-2 text-[0.8rem] font-medium text-[var(--color-lapis)] hover:underline"
                        >
                          <bdi>{source.domain}</bdi>
                        </button>
                      )}
                    </blockquote>
                  );
                })}
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      )}
    </motion.article>
  );
}

export function ResultsView({
  busy,
  feedback,
  report,
  onReset,
}: ResultsViewProps) {
  const [filter, setFilter] = useState<SourceFilter>('all');
  const [highlightedId, setHighlightedId] = useState<number | null>(null);

  useEffect(() => {
    setFilter('all');
    setHighlightedId(null);
  }, [report]);

  function handleJumpToSource(sourceId: number) {
    setFilter('all');
    setHighlightedId(sourceId);
    window.setTimeout(() => {
      document.getElementById(`source-${sourceId}`)?.scrollIntoView({
        behavior: 'smooth',
        block: 'center',
      });
    }, 40);
    window.setTimeout(() => {
      setHighlightedId((prev) => (prev === sourceId ? null : prev));
    }, 1700);
  }

  if (!busy && !report && !feedback) {
    return null;
  }

  const language = report?.language ?? 'he';
  const copy = answerCopy[language];
  const statuses = copy.statuses;
  const notice = report
    ? [
        report.name_only && !report.weak_match && statuses.name_only,
        report.weak_match && report.status !== 'weak_match' && statuses.weak_match,
        report.status !== 'no_summary' && statuses[report.status as keyof typeof statuses],
        report.claims.length === 0 && report.status !== 'model_unavailable' && statuses.no_summary,
      ]
        .filter(Boolean)
        .join(' ')
    : '';

  const sources = report?.sources ?? [];
  const sourcesById = new Map<number, SourceItem>(sources.map((s) => [s.id, s]));
  const eligibleCount = sources.filter((s) => s.summary_eligible).length;
  const possibleCount = sources.length - eligibleCount;

  const filteredSources = sources.filter((source) => {
    if (filter === 'eligible') return source.summary_eligible;
    if (filter === 'possible') return !source.summary_eligible;
    return true;
  });

  return (
    <AnimatePresence mode="wait">
      {busy ? (
        <LoadingState />
      ) : report ? (
        <motion.section
          key={report.isPreview ? 'sample-report' : 'live-report'}
          initial={{ opacity: 0, y: 14 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -10 }}
          transition={{ duration: 0.32, ease: EASE }}
          lang={language}
          dir={copy.direction}
          aria-label="תוצאות החיפוש"
          className="mt-8 rounded-2xl border border-[var(--color-line)] bg-[var(--color-surface)] p-6 shadow-[0_10px_32px_-22px_rgba(26,27,30,0.16)] md:p-8"
        >
          {/* Quiet top action bar */}
          <div className="mb-4 flex items-center justify-between gap-4">
            <div className="text-[0.84rem] text-[var(--color-ink-muted)]">
              {report.isPreview ? 'תוצאה לדוגמה' : `${sources.length} מקורות נמצאו`}
            </div>
            <button
              type="button"
              onClick={onReset}
              className="inline-flex items-center gap-1.5 text-[0.84rem] font-medium text-[var(--color-ink-muted)] transition-colors hover:text-[var(--color-ink)]"
            >
              <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />
              <span>חיפוש חדש</span>
            </button>
          </div>

          {report.suggested_name && (
            <p className="mb-4 text-[0.88rem] text-[var(--color-ink-muted)]">
              {language === 'he' ? 'נבדק גם איות אפשרי נוסף: ' : 'Also searched a possible spelling: '}
              <bdi>{report.suggested_name}</bdi>
            </p>
          )}

          {/* A single readable paragraph; per-sentence evidence remains available. */}
          {report.age && sourcesById.has(report.age.source_id) && (
            <p className="mb-3 text-sm text-[var(--color-ink-muted)]">
              {language === 'he' ? 'גיל' : 'Age'} {report.age.value}
              {' · '}
              <button type="button" onClick={() => handleJumpToSource(report.age!.source_id)}
                className="text-[var(--color-lapis)] hover:underline">
                {language === 'he' ? 'מקור תאריך הלידה' : 'Birth date source'}
              </button>
            </p>
          )}
          {report.claims.length > 0 && (
            <div className="mb-6">
              {report.summary_mode === 'extractive' && (
                <p className="mb-2 text-sm text-[var(--color-ink-muted)]">
                  {language === 'he' ? 'קטעים ישירים מהמקור הביוגרפי' : 'Direct excerpts from the biographical source'}
                </p>
              )}
              {report.summary_mode === 'structured' && (
                <p className="mb-2 text-sm text-[var(--color-ink-muted)]">
                  {language === 'he' ? 'היכרות לפי הנתונים המובנים בוויקינתונים' : 'Introduction from structured Wikidata records'}
                </p>
              )}
              <p className="max-w-[68ch] text-[1.16rem] font-medium leading-[1.9] text-[var(--color-ink)] md:text-[1.24rem]">
                {report.claims.map((claim) => claim.text).join(' ')}
              </p>
              <details className="mt-4 text-[var(--color-ink-muted)]">
                <summary className="cursor-pointer text-[0.88rem] font-medium text-[var(--color-lapis)]">
                  {language === 'he' ? 'הראיות לפסקה' : 'Evidence for this paragraph'}
                </summary>
                {report.claims.map((claim, index) => (
                  <ClaimEntry key={`${index}-${claim.text}`} claim={claim} index={index}
                    sourcesById={sourcesById} language={language} onJumpToSource={handleJumpToSource} />
                ))}
              </details>
            </div>
          )}

          {/* Contextual match caution */}
          {notice && (
            <p className="mb-8 flex items-start gap-2 rounded-xl bg-[var(--color-ochre-soft)] px-4 py-3 text-[0.88rem] leading-[1.6] text-[var(--color-ochre)]">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <span>{notice}</span>
            </p>
          )}

          {!!report.news_source_ids?.length && (
            <section className="mb-7 border-t border-[var(--color-line)] pt-5">
              <h2 className="mb-3 text-lg font-semibold text-[var(--color-ink)]">
                {language === 'he' ? 'כותרות חדשות שנמצאו' : 'News headlines found'}
              </h2>
              <ul className="space-y-3">
                {report.news_source_ids.map((id) => {
                  const source = sourcesById.get(id);
                  if (!source) return null;
                  return (
                    <li key={id}>
                      <a href={source.url} target="_blank" rel="noopener noreferrer"
                        className="font-medium text-[var(--color-lapis)] hover:underline">
                        {source.title}
                      </a>
                      <div className="text-xs text-[var(--color-ink-muted)]">
                        <bdi>{source.domain}</bdi>
                        {source.published_at && <> · {new Date(source.published_at).toLocaleDateString(language === 'he' ? 'he-IL' : 'en-GB')}
                          {!source.date_verified && (language === 'he' ? ' (תאריך לפי מנוע החיפוש)' : ' (date from search index)')}</>}
                      </div>
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          {/* Sources list with clean underline tabs (zero box soup) */}
          <div className="border-t border-[var(--color-line)] pt-7">
            <div className="mb-5 flex flex-wrap items-center justify-between gap-4">
              <h2 className="font-display text-[1.45rem] font-bold text-[var(--color-ink)]">
                {copy.details}
              </h2>

              <div role="tablist" aria-label="סינון מקורות" className="flex items-center gap-5">
                {(
                  [
                    { id: 'all', label: `הכול (${sources.length})` },
                    { id: 'eligible', label: `תואמים (${eligibleCount})` },
                    { id: 'possible', label: `התאמה אפשרית (${possibleCount})` },
                  ] as const
                ).map((tab) => {
                  const active = filter === tab.id;
                  return (
                    <button
                      key={tab.id}
                      type="button"
                      role="tab"
                      aria-selected={active}
                      onClick={() => setFilter(tab.id)}
                      className={`relative shrink-0 whitespace-nowrap pb-1.5 text-[0.86rem] font-medium transition-colors ${
                        active
                          ? 'text-[var(--color-ink)]'
                          : 'text-[var(--color-ink-muted)] hover:text-[var(--color-ink)]'
                      }`}
                    >
                      <span>{tab.label}</span>
                      {active && (
                        <motion.span
                          layoutId="sources-tab-underline"
                          transition={{ duration: 0.22, ease: EASE }}
                          className="absolute inset-x-0 bottom-0 h-[1.5px] bg-[var(--color-lapis)]"
                        />
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            {filteredSources.length > 0 ? (
              <ol className="divide-y divide-[var(--color-line)]">
                {filteredSources.map((source) => {
                  const isHighlighted = highlightedId === source.id;
                  return (
                    <li
                      key={source.id}
                      id={`source-${source.id}`}
                      className={`-mx-3 rounded-xl px-3 py-5 transition-colors duration-300 ${
                        isHighlighted ? 'bg-[var(--color-lapis-soft)]' : ''
                      }`}
                    >
                      <a
                        href={source.url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="group inline-flex max-w-full items-center gap-1.5 text-[1.02rem] font-semibold text-[var(--color-ink)] underline decoration-transparent underline-offset-4 transition-colors hover:text-[var(--color-lapis)] hover:decoration-[var(--color-lapis)]"
                      >
                        <bdi className="truncate">{source.title}</bdi>
                        <ExternalLink
                          className="h-3.5 w-3.5 shrink-0 opacity-50 transition-opacity group-hover:opacity-100"
                          aria-hidden="true"
                        />
                      </a>

                      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[0.8rem] text-[var(--color-ink-muted)]">
                        <bdi>{source.domain}</bdi>
                        {source.published_at && (
                          <span>{!source.date_verified && (language === 'he' ? 'לפי מנוע החיפוש · ' : 'Search index · ')}
                            {new Date(source.published_at).toLocaleDateString(language === 'he' ? 'he-IL' : 'en-GB')}</span>
                        )}
                        {!source.summary_eligible && (
                          <>
                            <span aria-hidden="true">·</span>
                            <span className="font-medium text-[var(--color-ochre)]">
                              {language === 'he'
                                ? 'התאמה אפשרית — לא שימש לסיכום'
                                : 'Possible match — excluded from summary'}
                            </span>
                          </>
                        )}
                      </div>

                      <p
                        dir="auto"
                        className="mt-2 max-w-[70ch] text-[0.94rem] leading-[1.68] text-[var(--color-ink)]/86"
                      >
                        {source.snippet || copy.original}
                      </p>
                    </li>
                  );
                })}
              </ol>
            ) : (
              <p className="py-10 text-center text-[0.92rem] text-[var(--color-ink-muted)]">
                אין מקורות בקטגוריה שנבחרה.
              </p>
            )}
          </div>
        </motion.section>
      ) : feedback ? (
        <motion.div
          key={`feedback-${feedback.tone ?? 'notice'}`}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -8 }}
          transition={{ duration: 0.28, ease: EASE }}
          className="mt-10 flex flex-col items-center border-t border-[var(--color-line)] pt-12 text-center"
        >
          <AlertCircle className="mb-3 h-5 w-5 text-[var(--color-ochre)]" aria-hidden="true" />
          <h2 className="font-display text-[1.45rem] font-bold text-[var(--color-ink)]">
            {feedback.title}
          </h2>
          <p className="mt-2 max-w-[46ch] text-[0.94rem] leading-[1.68] text-[var(--color-ink-muted)]">
            {feedback.description}
          </p>
          <button
            type="button"
            onClick={onReset}
            className="mt-5 text-[0.88rem] font-medium text-[var(--color-lapis)] hover:underline"
          >
            חזרה
          </button>
        </motion.div>
      ) : null}
    </AnimatePresence>
  );
}
