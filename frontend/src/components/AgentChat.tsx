import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link } from 'react-router-dom'

import { sendAgentMessage } from '../services/agents'
import type { ChatTurn } from '../types/agents'
import { errorMessage } from '../utils/format'

interface Props {
  agent: 'search' | 'listing'
  title: string
  hint: string
}

export function AgentChat({ agent, title, hint }: Props) {
  const [turns, setTurns] = useState<ChatTurn[]>([])
  const [threadId, setThreadId] = useState<string | null>(null)
  const [text, setText] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function submit(event: FormEvent) {
    event.preventDefault()
    const message = text.trim()
    if (!message || busy) return
    setBusy(true)
    setError(null)
    try {
      const reply = await sendAgentMessage(agent, message, threadId)
      setThreadId(reply.thread_id)
      setTurns((all) => [
        ...all,
        { role: 'user', text: message },
        { role: 'assistant', text: reply.message, reply },
      ])
      setText('')
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  function reset() {
    setTurns([])
    setThreadId(null)
    setError(null)
  }

  return (
    <section className="page">
      <div className="page-header">
        <h1>{title}</h1>
        <button type="button" className="btn" onClick={reset} disabled={busy}>
          New conversation
        </button>
      </div>
      <p className="muted">{hint}</p>

      <div aria-live="polite">
        {turns.map((turn, i) => (
          <article key={i} className="notice" style={{ alignItems: 'flex-start', textAlign: 'left', marginBottom: '0.75rem' }}>
            <strong>{turn.role === 'user' ? 'You' : 'Assistant'}</strong>
            <p style={{ whiteSpace: 'pre-wrap', margin: 0 }}>{turn.text}</p>
            {turn.reply?.products?.map((p) => (
              <p key={p.id} style={{ margin: 0 }}>
                <Link to={`/products/${p.id}`}>{p.title}</Link> — {p.currency} {p.price} · {p.category} ·{' '}
                {p.listing_type === 'AUCTION' ? `auction ${p.auction_status}` : `stock ${p.stock}`}
              </p>
            ))}
            {turn.reply?.draft && <DraftPanel reply={turn.reply} />}
            {turn.reply?.sources.map((s) => (
              <span key={s.chunk_id} className="muted">
                Source: {s.title}
              </span>
            ))}
            {turn.reply?.warnings.map((w) => (
              <span key={w} className="muted">
                Note: {w}
              </span>
            ))}
          </article>
        ))}
      </div>

      {error && (
        <p className="field-error" role="alert">
          {error}
        </p>
      )}
      <form onSubmit={submit} style={{ display: 'flex', gap: '0.5rem' }}>
        <label htmlFor="agent-input" className="muted" style={{ display: 'none' }}>
          Message
        </label>
        <textarea
          id="agent-input"
          value={text}
          onChange={(e) => setText(e.target.value)}
          maxLength={1000}
          rows={2}
          style={{ flex: 1 }}
          placeholder="Type your message"
        />
        <button type="submit" className="btn btn-primary" disabled={busy || !text.trim()}>
          {busy ? 'Thinking…' : 'Send'}
        </button>
      </form>
    </section>
  )
}

function DraftPanel({ reply }: { reply: NonNullable<ChatTurn['reply']> }) {
  const draft = reply.draft!
  const rows = Object.entries({
    Title: draft.title,
    Category: draft.category_name,
    Type: draft.listing_type,
    Price: draft.price ?? draft.starting_price,
    Stock: draft.stock,
    Description: draft.description,
    ...draft.specifications,
  }).filter(([, v]) => v !== null && v !== undefined && v !== '')
  return (
    <div>
      <strong>Draft (not saved)</strong>
      <ul style={{ margin: '0.25rem 0' }}>
        {rows.map(([k, v]) => (
          <li key={k}>
            {k}: {String(v)}
          </li>
        ))}
      </ul>
      {reply.ready && (
        <Link to="/seller/products/new" className="btn btn-primary">
          Create it in the listing form
        </Link>
      )}
    </div>
  )
}
