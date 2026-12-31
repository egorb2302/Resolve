import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Icon, type CaseRow } from './ui'
import './inbox.css'

const tabs = [
  { page: 'inbox', label: 'Needs your attention' },
  { page: 'waiting', label: 'Waiting for replies' },
  { page: 'done', label: 'Done' },
] as const
const queues = ['New', 'Processing', 'Needs input', 'Approval', 'Failed', 'Done']
const avatarColors = ['lavender', 'peach', 'blue', 'green', 'pink']
const pageSize = 20
const day = 86_400_000

const blankFilters = { queue: '', team: '', deadline: '', owner: '', risk: '' }
type Filters = typeof blankFilters

function inPage(row: CaseRow, page: string) {
  if (page === 'contacts') return true
  if (page === 'approvals') return row.state === 'awaiting_approval'
  if (page === 'done') return row.queue === 'Done'
  if (page === 'waiting') return row.waiting && row.queue !== 'Done'
  return !row.waiting && row.queue !== 'Done' && row.state !== 'awaiting_approval'
}

function age(received: number, now: number) {
  const minutes = Math.max(0, Math.floor((now - received) / 60_000))
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return `${minutes} min`
  if (minutes < 1440) return `${Math.floor(minutes / 60)} hr`
  const days = Math.floor(minutes / 1440)
  return days === 1 ? '1 day' : `${days} days`
}

function matchesDeadline(value: string, filter: string, now: number) {
  if (!filter) return true
  const deadline = Date.parse(value)
  if (filter === 'none') return !Number.isFinite(deadline)
  if (!Number.isFinite(deadline)) return false
  if (filter === 'overdue') return deadline < now
  return deadline >= now && deadline < now + Number(filter) * day
}

function values(items: (string | null)[]) {
  return [...new Set(items.filter((value): value is string => Boolean(value)))].sort()
}

function titleCase(value: string) {
  return value.replace(/^./, first => first.toUpperCase())
}

function rowTask(row: CaseRow, contacts: boolean): [string, string] {
  if (contacts) return [row.team || 'Unassigned', 'crm']
  if (row.queue === 'Done') return [row.state === 'rejected' ? 'Rejected' : 'Resolved', 'check']
  if (row.waiting) return [`Waiting for ${row.sender.trim().split(/\s+/)[0] || 'a reply'}`, 'clock']
  if (row.state === 'awaiting_approval') return ['Ready for approval', 'approve']
  if (row.possible_duplicate) return [row.task, 'copy']
  if (/year|date|month/i.test(row.task)) return [row.task, 'calendar']
  if (/total|amount/i.test(row.task)) return [row.task, 'amount']
  if (/team/i.test(row.task)) return [row.task, 'crm']
  return [row.task, 'mail']
}

export function Inbox({ rows, page, open, newCase }: {
  rows: CaseRow[]
  page: string
  open: (id: string) => void
  newCase: () => void
}) {
  const [query, setQuery] = useState('')
  const [filters, setFilters] = useState<Filters>(blankFilters)
  const [filtersOpen, setFiltersOpen] = useState(false)
  const [pagination, setPagination] = useState({ page, index: 0 })
  const [now, setNow] = useState(Date.now)
  const modal = useRef<HTMLDialogElement>(null)
  const filterButton = useRef<HTMLButtonElement>(null)
  const search = useRef<HTMLInputElement>(null)

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 60_000)
    return () => window.clearInterval(timer)
  }, [])

  useEffect(() => {
    if (filtersOpen && !modal.current?.open) modal.current?.showModal()
  }, [filtersOpen])

  const contacts = page === 'contacts'
  const approvals = page === 'approvals'
  const inbox = !contacts && !approvals
  const activeQueue = inbox ? filters.queue : ''
  const term = query.trim().toLowerCase()
  const activeCount = [activeQueue, filters.team, filters.deadline, filters.owner, filters.risk]
    .filter(Boolean).length
  const matches = rows.filter(row =>
    (activeQueue ? activeQueue === 'all' || row.queue === activeQueue : inPage(row, page)) &&
    (!filters.team || (row.team ?? 'unassigned') === filters.team) &&
    (!filters.owner || (row.owner ?? 'unassigned') === filters.owner) &&
    (!filters.risk || row.risk === filters.risk) &&
    matchesDeadline(row.due_at, filters.deadline, now) &&
    [row.sender, row.title, row.task, row.number].join(' ').toLowerCase().includes(term),
  )
  const lastPage = Math.max(0, Math.ceil(matches.length / pageSize) - 1)
  const index = Math.min(pagination.page === page ? pagination.index : 0, lastPage)
  const shown = matches.slice(index * pageSize, (index + 1) * pageSize)
  const filtered = Boolean(activeCount || term)

  function applyFilters(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    setFilters({
      queue: String(form.get('queue') ?? filters.queue),
      team: String(form.get('team') ?? ''),
      deadline: String(form.get('deadline') ?? ''),
      owner: String(form.get('owner') ?? ''),
      risk: String(form.get('risk') ?? ''),
    })
    setPagination({ page, index: 0 })
    modal.current?.close()
  }

  function clearFilters() {
    setFilters(blankFilters)
    setQuery('')
    setPagination({ page, index: 0 })
    search.current?.focus()
  }

  return <section className="desk-inbox" aria-labelledby="inbox-title">
    <div className="title desk-inbox-title">
      <h1 id="inbox-title">{contacts ? 'Contacts' : approvals ? 'Approvals' : 'Your inbox'}</h1>
      <div className="tools">
        <label className="search">
          <Icon name="search" />
          <input ref={search} type="search" aria-label="Search by name or case"
            placeholder="Name or case" value={query} onChange={event => {
              setQuery(event.target.value)
              setPagination({ page, index: 0 })
            }} />
        </label>
        <button ref={filterButton} type="button" aria-haspopup="dialog"
          onClick={() => setFiltersOpen(true)}>
          <Icon name="filter" />Filter{activeCount > 0 && <span className="count">{activeCount}</span>}
        </button>
      </div>
      {inbox && <button className="desk-new-request" type="button" onClick={newCase}>New request</button>}
    </div>
    {inbox && <div className="tabs" role="navigation" aria-label="Inbox views">
      {tabs.map(tab => <a key={tab.page} className={page === tab.page && !activeQueue ? 'on' : undefined}
        aria-current={page === tab.page && !activeQueue ? 'page' : undefined} href={`#${tab.page}`}
        onClick={() => {
          setFilters(current => ({ ...current, queue: '' }))
          setPagination({ page: tab.page, index: 0 })
        }}>
        {tab.label}<span className="count">{rows.filter(row => inPage(row, tab.page)).length}</span>
      </a>)}
      {activeQueue && <span className="desk-queue-label">{activeQueue === 'all' ? 'All queues' : activeQueue}</span>}
    </div>}
    <div className="list">
      {shown.length > 0 ? <>
        <div className="grid labels" aria-hidden="true">
          <span>{contacts ? 'Contact' : 'Request'}</span>
          <span>{contacts ? 'Team' : page === 'inbox' || activeQueue ? 'What’s needed' : 'Status'}</span>
          <span>{contacts ? 'Case' : page === 'inbox' ? 'Waiting' : 'Age'}</span>
        </div>
        <ul className="desk-rows" key={page}>
          {shown.map((row, position) => {
            const featured = position === 0
            const [task, glyph] = rowTask(row, contacts)
            const sender = row.sender.trim()
            const initials = sender.split(/\s+/).slice(0, 2).map(word => word[0] ?? '').join('').toUpperCase()
            const number = Number(row.number.replace(/^R-/i, ''))
            const color = avatarColors[Number.isFinite(number) ? Math.abs(number - 101) % avatarColors.length : 0]
            const received = Date.parse(row.received_at)
            return <li key={row.id}><button className={`grid row${featured ? ' featured' : ''}`}
              type="button" onClick={() => open(row.id)}>
              <span className="who">
                <span className={`avatar desk-avatar-${color}`} aria-hidden="true">{initials || '?'}</span>
                <span><b>{contacts ? sender || 'Unknown sender' : row.title}</b>
                  <small>{contacts ? row.title : sender || 'Unknown sender'}</small></span>
              </span>
              <span className="desk-task">
                <span className="task"><Icon name={glyph} />{task}</span>
                {row.possible_duplicate && <small className="desk-duplicate">Possible duplicate</small>}
              </span>
              <span className="desk-row-meta">
                {contacts ? row.number : Number.isFinite(received)
                  ? <time dateTime={row.received_at} title={new Date(received).toLocaleString()}>{age(received, now)}</time>
                  : null}
              </span>
              <span className="next" aria-hidden="true">{featured
                ? <span className="btn primary">{inbox && page !== 'waiting' && page !== 'done' || approvals
                  ? 'Review' : 'Open'}<Icon name="arrow" /></span>
                : <Icon name="next" />}</span>
            </button></li>
          })}
        </ul>
      </> : <div className="empty">
        <h2>{filtered ? 'No matches' : contacts ? 'No contacts yet' : 'No requests here'}</h2>
        <p>{filtered ? 'Try a different search or clear the filters' : 'You’re all caught up'}</p>
        {filtered
          ? <button type="button" onClick={clearFilters}>Clear filters</button>
          : page === 'inbox'
            ? <button type="button" className="primary" onClick={newCase}>New request</button>
            : <a className="btn" href="#inbox">Back to inbox</a>}
      </div>}
    </div>
    {lastPage > 0 && <div className="desk-pagination">
      <span className="dim" aria-live="polite">Page {index + 1} of {lastPage + 1}</span>
      <button type="button" disabled={index === 0}
        onClick={() => setPagination({ page, index: index - 1 })}>Previous</button>
      <button type="button" disabled={index === lastPage}
        onClick={() => setPagination({ page, index: index + 1 })}>Next</button>
    </div>}
    <dialog ref={modal} className="desk-filter-dialog" aria-labelledby="filter-title" onClose={() => {
      setFiltersOpen(false)
      filterButton.current?.focus()
    }}>
      {filtersOpen && <form onSubmit={applyFilters}>
        <h2 id="filter-title">Filter requests</h2>
        <div className="desk-filter-fields">
          {inbox && <label>Queue
            <select name="queue" defaultValue={filters.queue}>
              <option value="">Current view</option>
              <option value="all">All queues</option>
              {queues.map(queue => <option key={queue}>{queue}</option>)}
            </select>
          </label>}
          <label>Team
            <select name="team" defaultValue={filters.team}>
              <option value="">All teams</option>
              {values([...rows.map(row => row.team), filters.team === 'unassigned' ? null : filters.team])
                .map(team => <option key={team}>{team}</option>)}
              <option value="unassigned">Unassigned</option>
            </select>
          </label>
          <label>Deadline
            <select name="deadline" defaultValue={filters.deadline}>
              <option value="">Any deadline</option>
              <option value="overdue">Overdue</option>
              <option value="1">Next 24 hours</option>
              <option value="7">Next 7 days</option>
              <option value="none">No deadline</option>
            </select>
          </label>
          <label>Owner
            <select name="owner" defaultValue={filters.owner}>
              <option value="">All owners</option>
              {values([...rows.map(row => row.owner), filters.owner === 'unassigned' ? null : filters.owner])
                .map(owner => <option key={owner}>{owner}</option>)}
              <option value="unassigned">Unassigned</option>
            </select>
          </label>
          <label>Risk
            <select name="risk" defaultValue={filters.risk}>
              <option value="">Any risk</option>
              {values([...rows.map(row => row.risk), filters.risk])
                .map(risk => <option key={risk} value={risk}>{titleCase(risk)}</option>)}
            </select>
          </label>
        </div>
        <div className="desk-filter-actions">
          <button type="submit" className="primary">Apply</button>
          <button type="button" onClick={() => modal.current?.close()}>Cancel</button>
        </div>
      </form>}
    </dialog>
  </section>
}
