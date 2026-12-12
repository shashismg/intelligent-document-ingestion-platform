interface Props {
  total: number
  limit: number
  offset: number
  onChange: (offset: number) => void
}

export function Pager({ total, limit, offset, onChange }: Props) {
  if (total <= limit && offset === 0) return null
  const last = Math.min(offset + limit, total)
  return (
    <div className="row">
      <button type="button" className="btn" disabled={offset === 0} onClick={() => onChange(Math.max(0, offset - limit))}>
        Previous
      </button>
      <span className="muted small">
        {total === 0 ? 0 : offset + 1}–{last} of {total}
      </span>
      <button type="button" className="btn" disabled={last >= total} onClick={() => onChange(offset + limit)}>
        Next
      </button>
    </div>
  )
}
