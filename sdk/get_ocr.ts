/**
 * GET OCR client for a server (Deno, Supabase Edge Functions, Node 18+, Bun).
 * One file, no dependencies: it uses fetch and Web Crypto.
 *
 *     import { GetOcr } from "./get_ocr.ts";
 *     const ocr = new GetOcr("https://ocr.getcdn.link", OCR_KEY);
 *     const { text } = await ocr.read(bytes, { filename: "receipt.jpg" });
 *     const bill = await ocr.extract(bytes, { type: "utility_bill" });
 *     if (bill.checks_passed !== true || bill.not_found_in_text.length) { ... } // have a person look
 *     const job = await ocr.queue(pdfBytes, { type: "bank_statement", externalRef: "acc-42" });
 *     const done = await ocr.wait(job.id);
 *     // one call for an upload slot: what the picture is, whether it is the paper asked for, and its fields
 *     const a = await ocr.analyse(photo, { expect: ["driving_licence"] });
 *     if (a.identify.matches_expected === false) { ... }       // it says it is another paper: a.identify.label
 *     else if (a.extract?.status === "done") { ... }           // a.extract.fields; matches_expected null: not confirmed
 *     // signs that a picture was altered (shadow mode first): suspicious -> resubmit, inconclusive -> review or retry
 *     const auth = await ocr.authenticityCheck(photo, { documentType: "driving_licence", side: "front" });
 *
 * The reading happens on the GET OCR server, not in the app. Call it from your
 * server only: the API key must never be in a mobile or web app. A phone sends
 * its photo to your server (an edge function), and that function calls this.
 */

export type OcrFile = Uint8Array | ArrayBuffer | Blob;

export type OcrEngine = "standard" | "detect" | "jawi" | "arabic" | "tamil" | "thai" | "glm" | "vision";

export interface OcrOptions {
  /** The file's name, with its ending (.jpg, .heic, .pdf, .docx, .xlsx). Only used as a label. */
  filename?: string;
  /** PDF pages to read, like "1-3,7". Default: all. */
  pages?: string;
  /** "detect" finds Jawi, Arabic, Tamil or Thai by itself; "glm" and "vision" (GET.ocr Vision) are vision models for handwriting and hard photos. */
  engine?: OcrEngine;
  /** With a vision engine: "text" (default), "table", "formula", and with "vision" also "seal" and "chart". */
  task?: "text" | "table" | "formula" | "seal" | "chart";
  /** The password of a locked PDF. Used once to open it; the server keeps it nowhere. */
  pdfPassword?: string;
  /** Read a PDF's pages as pictures even when it carries text. */
  forceOcr?: boolean;
  /** Also report tick boxes, stamp ink and signatures on every page. */
  marks?: boolean;
  /** Your own reference, returned with a queued job and its webhook. */
  externalRef?: string;
  /** "never": the language model is not asked in this call. A form (MyKad, a licence ...) is still read by position
   *  (read_by "labels"); a document only the model could read is refused by extract() with 422 "needs_model", and
   *  analyse() answers extract.status "failed", error "needs_model". Not with a vision engine. Default "auto". */
  model?: "auto" | "never";
  /** Give up after this many milliseconds. Default 90 000: Cloudflare ends a request at 100 s. */
  timeoutMs?: number;
}

export interface ExtractOptions extends OcrOptions {
  /** What the document is: "invoice", "receipt", "bank_statement", "order", ... Default "auto". See types(). */
  type?: string;
  /** With type "custom": the values to find, as names or { name: "string|number|date" }. */
  fields?: string[] | Record<string, unknown>;
  /** Several documents in one file: each is returned on its own. */
  split?: boolean;
  /** Also return the plain text that was read. */
  includeText?: boolean;
}

export interface AnalyseOptions extends OcrOptions {
  /** The kinds the document should be, as types() lists them: ["driving_licence"], at most 10. Left out: nothing is
   *  expected and matches_expected is null. A kind whose identified_by in types() is empty can never be confirmed. */
  expect?: string[];
  /** What to answer with besides what the document is: "read" (its text and lines), "extract" (its fields).
   *  Default: ["extract"]. */
  want?: ("identify" | "read" | "extract")[];
  /** With want "read": "text" leaves the lines out. */
  detail?: "lines" | "text";
  /** With want "read": also list each page's QR codes and barcodes with the page. They are in `codes` either way. */
  codes?: boolean;
}

export interface OcrLine {
  text: string;
  /** null for a line taken from a PDF's own text. */
  confidence: number | null;
  /** Four corners, clockwise from the top left: in page pixels, or in points for a PDF read from its own text. */
  box: [number, number][];
  /** The line is part of a picture on a PDF page and was read by the standard reader, not taken from the stored text. */
  added?: boolean;
  /** "jawi", "arabic", "tamil" or "thai" when that reader read the line. */
  script?: string;
  /** A pen stroke crosses this line's quantity (an order slip). */
  struck?: boolean;
}

export interface OcrPage {
  page: number;
  width: number;
  height: number;
  /** "ocr" (a picture was read), "text_layer" (a PDF's own text), "document" (Word, Excel), "glm", "vision". */
  source: string;
  text: string;
  confidence: number | null;
  /** How far the page was turned clockwise to stand upright; a decimal for a tilted page. */
  rotated?: number;
  lines?: OcrLine[];
  /** Lines the reader left out and the standard reader supplied; they are already in `text`. */
  added_lines?: { text: string; confidence: number; box: [number, number][] }[];
  /** With task "table": what stands on the page outside the table. Not in `text`. */
  other_lines?: { text: string; confidence: number; box: [number, number][] }[];
  quality?: { sharpness: number; brightness: number; issues: string[] };
  [more: string]: unknown;
}

export interface OcrResult {
  /** What kind of document this is, when the reading itself shows it (the form it is, or its heading); null when it
   *  was not recognised. Absent in results stored before the server gave names. */
  document_type?: string | null;
  /** The document's kind as people say it, e.g. "Driving licence"; null when it was not recognised. */
  document_label?: string | null;
  /** Which version or layout of that kind it is, where the page shows one (see `layouts` in types()); else null. */
  document_layout?: string | null;
  document_layout_label?: string | null;
  engine: string;
  /** "image", "pdf", "docx" or "xlsx". */
  kind: string;
  page_count: number;
  pages: OcrPage[];
  text: string;
  duration_ms: number;
  [more: string]: unknown;
}

export interface OcrCheck {
  name: string;
  /** true: it adds up. false: it does not. null: the document prints nothing to check it by. */
  passed: boolean | null;
  detail: string;
}

/** How long each step of a reading took, in whole milliseconds. */
export interface Timings {
  /** Reading the picture: recognising it, its text and the checks on it. */
  picture_ms: number;
  /** Reading the fields from that text, the model's part included. */
  fields_ms: number;
  /** Time with the language model, the wait for its turn included. 0 when it was not asked (read_by "labels"). */
  model_ms: number;
  total_ms: number;
}

export interface ExtractResult {
  /** The kind the fields were read as. With type "custom", "table" or "table_grid" it is that word, and "other"
   *  where the model found none of the sales kinds: see identified_type. */
  document_type: string;
  /** Present when the document's name is not document_type: a way of reading (custom, table), "other", or a form
   *  that was read as something else. What the document itself was found to be; null when it was not recognised. */
  identified_type?: string | null;
  /** The document's kind as people say it, e.g. "Driving licence"; null when it was not recognised. */
  document_label?: string | null;
  /** Which version or layout of that kind it is, where the page shows one (see `layouts` in types()); else null. */
  document_layout?: string | null;
  document_layout_label?: string | null;
  fields: Record<string, unknown>;
  checks: OcrCheck[];
  /** true only when every check that could be made passed. */
  checks_passed: boolean | null;
  /** Values the model gave that are not printed in the text: treat as made up. */
  not_found_in_text: string[];
  evidence?: Record<string, string>;
  sources?: Record<string, unknown>;
  text?: string;
  /** "labels" (a form read by position, no model), "table", or "model" (only where no reader by position could). */
  read_by?: string;
  model_calls?: number;
  duration_ms?: number;
  timings?: Timings;
  [more: string]: unknown;
}

/** What a document was found to be, from its pages alone: the same with the model running or not. */
export interface Identified {
  /** The kind, as types() lists it; null when the pages do not say what they are. */
  type: string | null;
  label: string | null;
  /** Which version or layout of the kind, where the page shows one. */
  layout: string | null;
  layout_label: string | null;
  /** How the name is known, strongest first: "form" (the page shows that form's layout: this says nothing about the
   *  paper being genuine), "heading" (its title), "words" (the text uses that kind's words, or the page is known by
   *  what it prints, such as its own number; nothing else was checked). */
  named_by: "form" | "heading" | "words" | null;
  /** The page that named the document. */
  page: number | null;
  /** Without a name: "no_text" (nothing could be read: ask for a better picture) or "not_recognised". */
  reason: "no_text" | "not_recognised" | null;
  expected: string[] | null;
  /** true: it is one of the kinds expected. false: its first page says, by its form or its heading, that it is
   *  another paper (`type`), and that leaves none of the expected kinds open. null: it does not say what it is, what
   *  it says does not settle it, or nothing was expected. Take null as "not confirmed", never as "wrong". */
  matches_expected: boolean | null;
  /** What else the first three pages are, for a file that holds more than one paper. */
  also: { page: number; type: string; label: string }[];
}

/** The fields of an analysed document: read, not read, or not to be had this time. */
export type ExtractPart =
  | ({ status: "done"; /** The kind the fields were read as. Only `identify` says what the document is. */ read_as: string;
       read_by?: string; fields: Record<string, unknown>; checks: OcrCheck[]; checks_passed: boolean | null;
       not_found_in_text: string[]; evidence?: Record<string, string>; sources?: Record<string, unknown>;
       model_calls?: number } & Record<string, unknown>)
  | { status: "skipped"; /** "not_expected": the document says it is another kind. "cannot_tell_which": several kinds
       were expected and nothing shows which this is. */ reason: "not_expected" | "cannot_tell_which" }
  | { status: "failed"; error: string; message: string; /** The same request may work later (the model was busy or down). */ retryable: boolean };

export interface AnalyseResult {
  want: string[];
  identify: Identified;
  /** Present when the fields were asked for (they are by default). */
  extract?: ExtractPart;
  /** Present with want "read". */
  read?: { text: string; pages: OcrPage[] };
  engine: string;
  kind: string;
  page_count: number;
  /** A file longer than the server reads at once is read on its first pages. */
  pages_read: number;
  pages: { page: number; width: number; height: number; source: string; confidence: number | null; [more: string]: unknown }[];
  codes: Record<string, unknown>[];
  /** When this key first sent the same file, if it has. */
  duplicate_file_first_seen: string | null;
  duration_ms: number;
  timings: Timings;
  [more: string]: unknown;
}

export interface OcrJob {
  id: string;
  status: "queued" | "processing" | "completed" | "failed";
  external_ref: string | null;
  pages: number | null;
  error: string | null;
  error_message: string | null;
  created_at: string;
  completed_at: string | null;
  result_available: boolean;
  /** Once completed: what the document was found to be, as in its result. */
  document_type?: string | null;
  identified_type?: string | null;
  document_label?: string | null;
  document_layout?: string | null;
  document_layout_label?: string | null;
  result?: OcrResult | ExtractResult | null;
}

/** One line of the record of documents read: its kind by name, never its content. */
export interface DocumentRecord {
  /** The line's own handle, for removeDocument(). */
  id: string;
  at: string;
  /** "sync" (read in the call) or "job". */
  how: string;
  job_id: string | null;
  external_ref: string | null;
  /** null when the document was not recognised. */
  document_type: string | null;
  /** e.g. "Driving licence", or "Not recognised". */
  document_label: string;
  pages: number;
}

/** What the picture should be, for POST /v1/authenticity/check. Any other value is refused (422). */
export type AuthenticityDocumentType =
  | "mykad" | "passport" | "driving_licence" | "vocational_licence" | "vehicle_registration" | "road_tax"
  | "motor_insurance" | "driver_permit" | "driver_card" | "vehicle_inspection" | "ssm_certificate" | "bank_letter"
  | "authorisation_letter" | "certificate" | "vehicle_photo" | "other";

/** Which side or page the picture is. */
export type AuthenticitySide =
  | "front" | "back" | `page-${number}` | "photo-front" | "photo-back" | "photo-left" | "photo-right";

export type AuthenticityReasonCode =
  | "ai_generated" | "ai_edited" | "splice" | "text_altered" | "copy_move" | "screen_capture"
  | "recompressed_regions" | "metadata_inconsistent" | "low_quality" | "unsupported_file";

export interface AuthenticityOptions {
  documentType?: AuthenticityDocumentType;
  side?: AuthenticitySide;
  /** Only used as a label. */
  filename?: string;
  /** Give up waiting after this many milliseconds (default 90 000). */
  timeoutMs?: number;
}

export interface AuthenticityResult {
  schema_version: "1";
  check_id: string;
  /** Hex SHA-256 of exactly the bytes sent: compare it with your own. */
  input_sha256: string;
  /** "clear" means nothing was found, never that the document is genuine. */
  status: "clear" | "suspicious" | "inconclusive";
  recommended_action: "continue" | "resubmit" | "review" | "retry";
  reasons: { code: AuthenticityReasonCode; severity: "low" | "medium" | "high"; page: number }[];
  /** Every check, for every page checked. ai_generated, ai_edited and text_altered are "skip" for now. */
  checks: { name: string; result: "pass" | "flag" | "skip"; score: number; page: number }[];
  model_versions: Record<string, string>;
  policy_version: string;
}

/** A call the server refused or could not serve. `code` is machine readable ("pdf_protected", "too_large", ...). */
export class OcrError extends Error {
  status: number;
  code: string;
  constructor(status: number, code: string, message: string) {
    super(`${code}: ${message}`);
    this.name = "OcrError";
    this.status = status;
    this.code = code;
  }
  /** Worth trying again later: the server was busy, starting, or the request ran out of time. */
  get retryable(): boolean {
    return this.status === 429 || this.status >= 500 || this.code === "timeout" || this.code === "network";
  }
}

export class GetOcr {
  readonly base: string;
  private readonly key: string;
  private readonly fetcher: typeof fetch;

  constructor(base: string, key: string, fetcher: typeof fetch = fetch) {
    this.key = key;
    this.fetcher = fetcher;
    this.base = base.replace(/\/+$/, "");
    if (!/^https?:\/\//.test(this.base)) throw new Error("GetOcr: the address must start with https://");
    if (!key) throw new Error("GetOcr: an API key is needed");
  }

  /** The text of an image, PDF, Word or Excel file, with every line's position. Answers in the same call. */
  read(file: OcrFile, options: OcrOptions = {}): Promise<OcrResult> {
    return this.post("/v1/ocr", file, options) as Promise<OcrResult>;
  }

  /** A document as fields, with the checks that say whether it adds up. Needs the server's language model. */
  extract(file: OcrFile, options: ExtractOptions = {}): Promise<ExtractResult> {
    return this.post("/v1/extract", file, options) as Promise<ExtractResult>;
  }

  /**
   * One call for a slot that takes one kind of paper: what the document is, whether it is what you asked your user
   * for (`expect`), and its fields. The fields of a document that says it is another kind are not read. A part that
   * cannot be had (the model busy or down) does not fail the call: `extract.status` is then "failed", with
   * `retryable`, and `identify` is whole all the same.
   */
  analyse(file: OcrFile, options: AnalyseOptions = {}): Promise<AnalyseResult> {
    return this.post("/v1/analyse", file, options, {
      expect: options.expect?.join(","), want: options.want?.join(","), detail: options.detail, codes: options.codes,
    }) as Promise<AnalyseResult>;
  }

  /**
   * Classical image forensics on a document picture, vehicle photo or PDF: a region copied within the picture, a
   * patch from another JPEG, a photo of a screen, an editor's name in the metadata, a picture too poor to judge.
   * Send the bytes exactly as uploaded. An answer with another schema_version than "1" throws (code
   * "unknown_schema"), so that it can never be taken for a pass.
   */
  async authenticityCheck(file: OcrFile, options: AuthenticityOptions = {}): Promise<AuthenticityResult> {
    const r = (await this.post("/v1/authenticity/check", file, { filename: options.filename, timeoutMs: options.timeoutMs }, {
      document_type: options.documentType, side: options.side,
    })) as AuthenticityResult;
    if (!r || r.schema_version !== "1") {
      throw new OcrError(502, "unknown_schema", "the authenticity answer has a schema_version this client does not know");
    }
    return r;
  }

  /** For a long document: answers at once with a job. The result comes by webhook, or by wait() or job(). */
  queue(file: OcrFile, options: ExtractOptions = {}): Promise<OcrJob> {
    return this.post("/v1/jobs", file, options) as Promise<OcrJob>;
  }

  job(id: string): Promise<OcrJob> {
    return this.call("GET", `/v1/jobs/${encodeURIComponent(id)}`) as Promise<OcrJob>;
  }

  /** Ask every few seconds until the job is completed or failed. A failed job throws. */
  async wait(id: string, timeoutMs = 600_000, everyMs = 3_000): Promise<OcrJob> {
    const until = Date.now() + timeoutMs;
    for (;;) {
      const job = await this.job(id);
      if (job.status === "completed") return job;
      if (job.status === "failed") throw new OcrError(422, job.error ?? "failed", job.error_message ?? "the job failed");
      if (Date.now() + everyMs > until) throw new OcrError(504, "timeout", "the job was not finished in time");
      await new Promise((r) => setTimeout(r, everyMs));
    }
  }

  /** The documents this key had read, newest first, each named by its kind. `type: "none"` lists those not recognised. */
  async documents(filter: { type?: string; externalRef?: string; limit?: number } = {}): Promise<DocumentRecord[]> {
    const q = new URLSearchParams();
    if (filter.type) q.set("document_type", filter.type);
    if (filter.externalRef) q.set("external_ref", filter.externalRef);
    if (filter.limit) q.set("limit", String(filter.limit));
    const query = q.toString();
    const r = (await this.call("GET", "/v1/documents" + (query ? "?" + query : ""))) as { documents: DocumentRecord[] };
    return r.documents;
  }

  /** Remove one line of this key's record of documents read. A job's lines also go when the job is deleted. */
  async removeDocument(id: string): Promise<void> {
    await this.call("DELETE", `/v1/documents/${encodeURIComponent(id)}`);
  }

  /** The kinds of document extract() knows, each with its fields and checks. */
  types(): Promise<Record<string, unknown>> {
    return this.call("GET", "/v1/types") as Promise<Record<string, unknown>>;
  }

  /** Is the server up, and which readers are ready? */
  health(): Promise<Record<string, unknown>> {
    return this.call("GET", "/health") as Promise<Record<string, unknown>>;
  }

  private post(path: string, file: OcrFile, o: ExtractOptions, more: Record<string, unknown> = {}): Promise<unknown> {
    const form = new FormData();
    const blob = file instanceof Blob ? file : new Blob([file as BlobPart]);
    form.append("file", blob, o.filename ?? "document");
    const set = (name: string, value: unknown) => {
      if (value !== undefined && value !== null && value !== false && value !== "") form.append(name, String(value));
    };
    set("pages", o.pages);
    set("engine", o.engine === "standard" ? undefined : o.engine);
    set("task", o.task === "text" ? undefined : o.task);
    set("pdf_password", o.pdfPassword);
    set("force_ocr", o.forceOcr);
    set("marks", o.marks);
    set("external_ref", o.externalRef);
    set("model", o.model === "auto" ? undefined : o.model);
    set("type", o.type);
    set("split", o.split);
    set("include_text", o.includeText);
    if (o.fields !== undefined) set("fields", Array.isArray(o.fields) ? o.fields.join(",") : JSON.stringify(o.fields));
    for (const [name, value] of Object.entries(more)) set(name, value);
    return this.call("POST", path, form, o.timeoutMs);
  }

  private async call(method: string, path: string, body?: FormData, timeoutMs = 90_000): Promise<unknown> {
    const stop = new AbortController();
    const timer = setTimeout(() => stop.abort(), timeoutMs);
    let response: Response;
    try {
      response = await this.fetcher(this.base + path, { method, body, headers: { "X-API-Key": this.key }, signal: stop.signal });
    } catch (e) {
      const timedOut = stop.signal.aborted;
      throw new OcrError(timedOut ? 504 : 503, timedOut ? "timeout" : "network",
        timedOut ? "GET OCR did not answer in time; for a long document use queue()" : `GET OCR could not be reached: ${(e as Error).message}`);
    } finally {
      clearTimeout(timer);
    }
    const text = await response.text();
    let data: unknown = null;
    try { data = text ? JSON.parse(text) : null; } catch { /* not JSON: an error page from a proxy */ }
    if (!response.ok) {
      const d = (data ?? {}) as { error?: string; message?: string };
      throw new OcrError(response.status, d.error ?? `http_${response.status}`, d.message ?? (text.slice(0, 200) || response.statusText));
    }
    return data;
  }
}

/**
 * Is this webhook really from GET OCR? It signs "timestamp.body" with the secret the console showed
 * once for your API client: X-OCR-Signature: sha256=<hex>, X-OCR-Timestamp: <unix seconds>.
 * Pass the body exactly as received (text, not re-serialised JSON). A webhook older than
 * `toleranceSeconds` is refused, so a recorded one cannot be sent again later.
 */
export async function webhookIsGenuine(
  secret: string, rawBody: string, timestamp: string | null, signature: string | null,
  toleranceSeconds = 300, now: number = Date.now() / 1000,
): Promise<boolean> {
  if (!secret || !timestamp || !signature || !/^\d+$/.test(timestamp)) return false;
  if (Math.abs(now - Number(timestamp)) > toleranceSeconds) return false;
  const enc = new TextEncoder();
  const key = await crypto.subtle.importKey("raw", enc.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const mac = new Uint8Array(await crypto.subtle.sign("HMAC", key, enc.encode(`${timestamp}.${rawBody}`)));
  const want = "sha256=" + Array.from(mac, (b) => b.toString(16).padStart(2, "0")).join("");
  if (want.length !== signature.length) return false;
  let diff = 0; // compared in full, so the time taken says nothing about where they differ
  for (let i = 0; i < want.length; i++) diff |= want.charCodeAt(i) ^ signature.charCodeAt(i);
  return diff === 0;
}
