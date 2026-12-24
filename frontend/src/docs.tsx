import { type MouseEvent, type ReactNode, useEffect, useMemo, useRef, useState } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import rehypeHighlight from 'rehype-highlight'
import { ArrowLeft, ArrowRight, Check, Copy } from 'lucide-react'
import { api, type Document, documentSlug, documentUrl, headingSlug, headingText } from './shared'

const sectionName = (section: string) => { const name = section.match(/^\[([^\]]+)\]/)?.[1] ?? section; return (name[0]?.toUpperCase() ?? '') + name.slice(1).replaceAll('-', ' ') }

function outline(markdown: string) {
  let fenced = false
  return markdown.split('\n').flatMap(line => {
    if (/^\s*```/.test(line)) { fenced = !fenced; return [] }
    const match = fenced ? null : line.match(/^(##|###) (.+)$/)
    if (!match) return []
    const text = match[2].replace(/[`*]/g, '').replace(/\[([^\]]+)\]\([^)]*\)/g, '$1').trim()
    return [{ text, id: headingSlug(text), nested: match[1] === '###' }]
  })
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const block = useRef<HTMLPreElement>(null), [copied, setCopied] = useState(false)
  const copy = () => { navigator.clipboard?.writeText(block.current?.textContent ?? '').then(() => { setCopied(true); window.setTimeout(() => setCopied(false), 1800) }).catch(() => undefined) }
  return <div className="code-block"><pre ref={block}>{children}</pre><button onClick={copy} aria-label={copied ? 'Copied' : 'Copy code'} title={copied ? 'Copied' : 'Copy code'}>{copied ? <Check size={15} /> : <Copy size={15} />}</button></div>
}

export default function Docs({ requestedDocument, onNavigate, onLink }: { requestedDocument: string; onNavigate: (document: string, replace?: boolean) => void; onLink: (path: string) => void }) {
  const [documents, setDocuments] = useState<Document[]>([]), [page, setPage] = useState<{ path: string; markdown: string } | null>(null), [error, setError] = useState('')
  useEffect(() => { let cancelled = false; api<{ documents: Document[] }>('/api/docs', { cache: 'no-store' }).then(result => { if (!cancelled) setDocuments(result.documents) }).catch(err => { if (!cancelled) setError(err instanceof Error ? err.message : 'Could not load documentation.') }); return () => { cancelled = true } }, [])
  const index = Math.max(documents.findIndex(document => document.path === requestedDocument || documentSlug(document.path) === requestedDocument), 0)
  const selected = documents[index]?.path ?? ''
  useEffect(() => { if (selected && documentSlug(selected) !== requestedDocument) onNavigate(selected, true) }, [selected, requestedDocument])
  useEffect(() => {
    if (!selected) return
    let cancelled = false; setError('')
    api<{ markdown: string }>(`/api/docs/${selected}`, { cache: 'no-store' }).then(result => { if (!cancelled) setPage({ path: selected, markdown: result.markdown }) }).catch(err => { if (!cancelled) { setPage(null); setError(err instanceof Error ? err.message : 'Could not load this document.') } })
    return () => { cancelled = true }
  }, [selected])
  useEffect(() => { if (!page || !window.location.hash) return; const id = decodeURIComponent(window.location.hash.slice(1)); requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: 'start' })) }, [page])
  const headings = useMemo(() => outline(page?.markdown ?? ''), [page])
  const sections = useMemo(() => documents.reduce<{ name: string; documents: Document[] }[]>((groups, document) => { const name = sectionName(document.section), group = groups.find(item => item.name === name); if (group) group.documents.push(document); else groups.push({ name, documents: [document] }); return groups }, []), [documents])
  const directory = selected.includes('/') ? selected.slice(0, selected.lastIndexOf('/') + 1) : ''
  const resolve = (source: string) => { const resolved: string[] = []; for (const segment of `${directory}${source}`.split('/')) { if (!segment || segment === '.') continue; if (segment === '..') resolved.pop(); else resolved.push(segment) }; return resolved.join('/') }
  const assetUrl = (source?: string) => !source || /^(https?:|#|mailto:|\/)/.test(source) ? source : `/api/docs-assets/${resolve(source)}`
  const follow = (path: string) => (event: MouseEvent) => { if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return; event.preventDefault(); onLink(path) }
  const link = (document: Document, children: ReactNode, className?: string) => <a key={document.path} className={className} href={documentUrl(document.path)} aria-current={document.path === selected ? 'page' : undefined} onClick={follow(documentUrl(document.path))}>{children}</a>
  const components = useMemo(() => {
    const heading = (Tag: 'h1' | 'h2' | 'h3' | 'h4') => ({ children }: { children?: ReactNode }) => { const id = headingSlug(children); return <Tag id={id} className="markdown-heading">{children}{Tag !== 'h1' && <a href={`#${id}`} className="heading-link" aria-label={`Link to ${headingText(children)}`}>#</a>}</Tag> }
    return {
      h1: heading('h1'), h2: heading('h2'), h3: heading('h3'), h4: heading('h4'),
      pre: ({ children }: { children?: ReactNode }) => <CodeBlock>{children}</CodeBlock>,
      img: ({ src, alt }: { src?: unknown; alt?: string }) => <img src={typeof src === 'string' ? assetUrl(src) : undefined} alt={alt ?? ''} />,
      a: ({ href, children }: { href?: string; children?: ReactNode }) => {
        const target = href && !/^[a-z]+:/i.test(href) && /\.md$/.test(href) ? documentUrl(resolve(decodeURIComponent(href))) : href
        if (target?.startsWith('/') && !target.startsWith('/api/')) return <a href={target} onClick={follow(target)}>{children}</a>
        return <a href={assetUrl(target)} {...(target?.startsWith('http') ? { target: '_blank', rel: 'noreferrer' } : {})}>{children}</a>
      },
    }
  }, [selected])
  const previous = documents[index - 1], next = documents[index + 1]
  return <section className="page docs-page">
    {error && <p className="error" role="alert">{error}</p>}
    <div className="docs-layout">
      <nav className="docs-nav" aria-label="Documentation">{sections.map(section => <div key={section.name}><h2>{section.name}</h2>{section.documents.map(document => link(document, document.title))}</div>)}</nav>
      <div className="docs-main">
        <article className="markdown" key={page?.path}>{page ? <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]} components={components}>{page.markdown}</ReactMarkdown> : !error && <div className="detail-loading"><span className="skeleton" /><span className="skeleton tall" /></div>}</article>
        {page && (previous || next) && <div className="docs-pager">{previous && link(previous, <><ArrowLeft size={16} /><span>{previous.title}</span></>)}{next && link(next, <><span>{next.title}</span><ArrowRight size={16} /></>, 'next')}</div>}
      </div>
      {headings.length > 1 && <aside className="docs-outline" aria-label="On this page"><p>On this page</p>{headings.map((item, position) => <a key={position} href={`#${item.id}`} className={item.nested ? 'nested' : ''}>{item.text}</a>)}</aside>}
    </div>
  </section>
}
