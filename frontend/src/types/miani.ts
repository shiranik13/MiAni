export type ReportLanguage = 'he' | 'en';

export type ReportStatus =
  | 'unconfirmed_person'
  | 'empty'
  | 'summarized'
  | 'weak_match'
  | 'no_summary'
  | 'model_unavailable';

export interface SearchRequestPayload {
  name: string;
  spelling_confirmed?: boolean;
  alias?: string;
  affiliation?: string;
  field?: string;
}

export interface SourceItem {
  id: number;
  title: string;
  url: string;
  domain: string;
  snippet: string;
  matched_hints?: string[];
  name_match?: number;
  score?: number;
  summary_eligible: boolean;
  published_at?: string | null;
  is_news?: boolean;
  date_verified?: boolean;
}

export interface EvidenceItem {
  source_id: number;
  passage_id: number;
  quote: string;
}

export interface ClaimItem {
  text: string;
  source_ids: number[];
  evidence?: EvidenceItem[];
}

export interface SearchReport {
  age?: { value: number; source_id: number } | null;
  summary_mode?: 'generated' | 'extractive' | 'structured';
  news_source_ids?: number[];
  suggested_name?: string | null;
  summary?: string;
  status: ReportStatus;
  name_only?: boolean;
  weak_match?: boolean;
  search_limited?: boolean;
  sources: SourceItem[];
  claims: ClaimItem[];
  source_count?: number;
  domain_count?: number;
  language: ReportLanguage;
  isPreview?: boolean;
}

export interface FeedbackMessage {
  title: string;
  description: string;
  tone?: 'idle' | 'loading' | 'error' | 'empty';
}

export interface OptionalFieldConfig {
  name: 'alias' | 'affiliation' | 'field';
  label: string;
  inputLabel: string;
  placeholder: string;
}

export interface PipelineStage {
  id: string;
  title: string;
  description: string;
  points: string[];
}
