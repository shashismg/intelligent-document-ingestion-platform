import type { DocumentDetail, ExtractionWarning } from '../api/types'
import { Field } from './Field'

const POLICY_LABELS: Record<string, string> = {
  table_rows: 'Groups of table rows',
  slide: 'By slide',
  layout_ocr: 'By page region (recognised text)',
  section: 'By section',
  recursive_text: 'By paragraph and sentence',
}

const ELEMENT_LABELS: Record<string, string> = {
  heading: 'headings',
  paragraph: 'paragraphs',
  list_item: 'list items',
  table: 'tables',
  code: 'code blocks',
  caption: 'captions',
  slide_notes: 'speaker notes',
  ocr_text: 'recognised text regions',
}

const notYet = <span className="muted">Not available yet</span>

function place(w: ExtractionWarning): string {
  if (w.page) return ` (page ${w.page})`
  if (w.slide) return ` (slide ${w.slide})`
  return w.sheet ? ` (sheet ${w.sheet})` : ''
}

export function ProcessingSummary({ doc }: { doc: DocumentDetail }) {
  const x = doc.extraction_summary
  const decision = doc.chunking_decision
  const size = x?.page_count
    ? `${x.page_count} pages`
    : x?.slide_count
      ? `${x.slide_count} slides`
      : x?.sheet_count
        ? `${x.sheet_count} sheets`
        : null
  return (
    <section className="card" aria-labelledby="summary-heading">
      <h3 id="summary-heading">Processing summary</h3>
      <dl className="fields">
        <Field label="Extractor">
          {doc.extractor_name ? `${doc.extractor_name} ${doc.extractor_version ?? ''}` : notYet}
        </Field>
        {x && (
          <>
            <Field label="Content">
              {[size, `${x.char_count.toLocaleString()} characters`].filter(Boolean).join(' · ')}
            </Field>
            <Field label="Found">
              {Object.entries(x.elements_by_type)
                .map(([type, n]) => `${n} ${ELEMENT_LABELS[type] ?? type}`)
                .join(', ')}
            </Field>
            {(x.ocr_pages?.length ?? 0) > 0 && (
              <Field label="Text recognition">
                Used on {x.ocr_pages?.length} page(s)
                {x.ocr_confidence !== undefined && `, confidence ${Math.round(x.ocr_confidence * 100)}%`}
              </Field>
            )}
          </>
        )}
        <Field label="Chunking">
          {decision ? (
            <>
              {POLICY_LABELS[decision.policy] ?? decision.policy}{' '}
              <span className="muted small">
                {decision.policy}, policy version {doc.chunking_policy_version}
              </span>
              <div className="muted small">{decision.reason}</div>
            </>
          ) : (
            notYet
          )}
        </Field>
        <Field label="Chunks">{doc.chunk_count ?? notYet}</Field>
        <Field label="Embedding model">
          {doc.embedding_model ? `${doc.embedding_model} (${doc.embedding_provider})` : notYet}
        </Field>
      </dl>
      {x && x.warning_count > 0 && (
        <div className="alert alert-info">
          <strong>Please note</strong>
          <ul className="warnings" aria-label="Extraction notes">
            {x.warnings.map((w, i) => (
              <li key={i}>
                {w.message}
                {place(w)}
              </li>
            ))}
          </ul>
          {x.warning_count > x.warnings.length && (
            <p className="small">and {x.warning_count - x.warnings.length} more</p>
          )}
        </div>
      )}
    </section>
  )
}
