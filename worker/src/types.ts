export interface Env {
  AI: Ai;
  SESSIONS: DurableObjectNamespace<import("./store").FrontrowStore>;
  FRONTROW_TOKEN?: string;
  GROQ_API_KEY?: string;
  FRONTROW_LANG?: string;
  FRONTROW_TZ?: string;
  FRONTROW_RETENTION_DAYS?: string;
}

export type SessionMeta = {
  id: string;
  title: string;
  started_at: number;
  ended_at: number | null;
};

export interface PhraseRow {
  t: number;
  f: number;
  x: string;
  m: string;
  h?: string;
  photo?: string;
}

export interface PhotoMeta {
  photo: string;
  t: number;
  bytes: number;
  note?: string;
}

export type SearchHit = {
  session_id: string;
  title: string;
  t: number;
  h: string;
  x: string;
};
