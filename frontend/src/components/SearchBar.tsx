import React, { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { BookOpen, Loader2, Search, SlidersHorizontal, X } from 'lucide-react';
import { optionalFields } from '../data/mianiContent';
import type { SearchRequestPayload } from '../types/miani';

interface SearchBarProps {
  busy: boolean;
  nameInputRef: React.RefObject<HTMLInputElement | null>;
  onSearch: (payload: SearchRequestPayload) => void;
  onShowSample?: () => void;
  showSampleHint: boolean;
  confirmedName?: string;
}

const EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];

export function SearchBar({
  busy,
  nameInputRef,
  onSearch,
  onShowSample,
  showSampleHint,
  confirmedName,
}: SearchBarProps) {
  const [name, setName] = useState('');
  useEffect(() => {
    if (confirmedName) setName(confirmedName);
  }, [confirmedName]);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [extraValues, setExtraValues] = useState<Record<string, string>>({
    alias: '',
    affiliation: '',
    field: '',
  });

  const activeFilterCount = Object.values(extraValues).filter((v) => v.trim().length > 0).length;

  function handleSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || name.trim().length < 3) return;

    const payload: SearchRequestPayload = { name: name.trim() };
    if (extraValues.alias.trim()) payload.alias = extraValues.alias.trim();
    if (extraValues.affiliation.trim()) payload.affiliation = extraValues.affiliation.trim();
    if (extraValues.field.trim()) payload.field = extraValues.field.trim();

    onSearch(payload);
  }

  function clearFilters() {
    setExtraValues({ alias: '', affiliation: '', field: '' });
  }

  return (
    <div className="w-full">
      <form
        onSubmit={handleSubmit}
        className="overflow-hidden rounded-2xl border border-[var(--color-line-strong)]/80 bg-[var(--color-surface)] shadow-[0_12px_36px_-22px_rgba(27,59,111,0.22)] transition-shadow duration-200 focus-within:border-[var(--color-lapis)]/70 focus-within:shadow-[0_16px_44px_-22px_rgba(27,59,111,0.28)]"
      >
        {/* Primary search row */}
        <div className="flex flex-col gap-2 p-2 sm:flex-row sm:items-center sm:gap-2">
          <div className="relative flex-1">
            <label htmlFor="name" className="sr-only">
              שם מלא
            </label>
            <input
              ref={nameInputRef}
              id="name"
              name="name"
              type="text"
              value={name}
              onChange={(event) => setName(event.target.value)}
              dir={name ? 'auto' : 'rtl'}
              placeholder="שם מלא, לדוגמה: דנה כהן"
              minLength={3}
              maxLength={80}
              required
              className="min-h-[50px] w-full rounded-xl bg-transparent px-4 py-2.5 text-right text-[1.04rem] text-[var(--color-ink)] placeholder:text-right placeholder:text-[var(--color-ink-muted)]/75 focus:outline-none"
            />
          </div>

          <div className="flex items-center justify-end gap-1.5 px-1 pb-1 sm:px-0 sm:pb-0">
            <button
              type="button"
              onClick={() => setFiltersOpen((prev) => !prev)}
              aria-expanded={filtersOpen}
              className={`inline-flex min-h-[44px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-3.5 text-[0.88rem] font-medium transition-colors ${
                filtersOpen || activeFilterCount > 0
                  ? 'bg-[var(--color-lapis-soft)] text-[var(--color-lapis)]'
                  : 'text-[var(--color-ink-muted)] hover:bg-[var(--color-paper)] hover:text-[var(--color-ink)]'
              }`}
            >
              <SlidersHorizontal className="h-3.5 w-3.5" aria-hidden="true" />
              <span>דיוק{activeFilterCount > 0 ? ` (${activeFilterCount})` : ''}</span>
            </button>

            <button
              type="submit"
              disabled={busy}
              className="inline-flex min-h-[44px] shrink-0 items-center justify-center gap-2 whitespace-nowrap rounded-xl bg-[var(--color-lapis)] px-5 text-[0.94rem] font-semibold text-white transition-all duration-150 hover:bg-[var(--color-lapis-dark)] active:scale-[0.98] disabled:cursor-wait disabled:opacity-75"
            >
              {busy ? (
                <>
                  <Loader2 className="h-4 w-4 animate-spin" aria-hidden="true" />
                  <span>מחפשים</span>
                </>
              ) : (
                <>
                  <Search className="h-4 w-4" aria-hidden="true" />
                  <span>חיפוש</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Expandable disambiguation drawer */}
        <AnimatePresence initial={false}>
          {filtersOpen && (
            <motion.div
              initial={{ opacity: 0, height: 0 }}
              animate={{ opacity: 1, height: 'auto' }}
              exit={{ opacity: 0, height: 0 }}
              transition={{ duration: 0.24, ease: EASE }}
              className="overflow-hidden border-t border-[var(--color-line)] bg-[var(--color-paper)]/55"
            >
              <div className="grid gap-3 p-4 sm:grid-cols-3">
                {optionalFields.map((field) => {
                  const val = extraValues[field.name] ?? '';
                  return (
                    <div key={field.name}>
                      <label
                        htmlFor={field.name}
                        className="mb-1.5 block text-[0.8rem] font-medium text-[var(--color-ink-muted)]"
                      >
                        {field.label}
                      </label>
                      <input
                        id={field.name}
                        name={field.name}
                        type="text"
                        value={val}
                        onChange={(e) =>
                          setExtraValues((prev) => ({
                            ...prev,
                            [field.name]: e.target.value,
                          }))
                        }
                        dir={val ? 'auto' : 'rtl'}
                        maxLength={80}
                        placeholder={field.placeholder}
                        className="min-h-[40px] w-full rounded-lg border border-[var(--color-line-strong)]/80 bg-[var(--color-surface)] px-3 text-right text-[0.88rem] text-[var(--color-ink)] placeholder:text-right placeholder:text-[var(--color-ink-muted)]/65 focus:border-[var(--color-lapis)] focus:outline-none"
                      />
                    </div>
                  );
                })}
              </div>

              {activeFilterCount > 0 && (
                <div className="flex justify-end px-4 pb-3">
                  <button
                    type="button"
                    onClick={clearFilters}
                    className="inline-flex items-center gap-1 text-[0.78rem] font-medium text-[var(--color-ink-muted)] transition-colors hover:text-[var(--color-ink)]"
                  >
                    <X className="h-3 w-3" aria-hidden="true" />
                    <span>ניקוי פרטים</span>
                  </button>
                </div>
              )}
            </motion.div>
          )}
        </AnimatePresence>
      </form>

      {/* Single clear button to inspect a full sample report */}
      {showSampleHint && onShowSample && (
        <div className="mt-5 flex justify-center">
          <button
            type="button"
            onClick={onShowSample}
            className="inline-flex min-h-[42px] items-center gap-2 rounded-xl border border-[var(--color-line-strong)] bg-[var(--color-surface)] px-5 py-2 text-[0.9rem] font-medium text-[var(--color-ink)] shadow-[0_6px_18px_-14px_rgba(26,27,30,0.2)] transition-all duration-150 hover:-translate-y-0.5 hover:border-[var(--color-lapis)] hover:text-[var(--color-lapis)] active:translate-y-0"
          >
            <BookOpen className="h-4 w-4" aria-hidden="true" />
            <span>צפייה בדו״ח לדוגמה</span>
          </button>
        </div>
      )}
    </div>
  );
}
