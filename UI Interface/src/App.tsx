import { useState } from 'react'

const regions = [
  { city:'Beijing', label:'Mainland China', code:'CN', color:'#a73e34', tint:'#f9ede9', text:'Frames Taiwan as an inalienable part of China, with reunification described as a matter of sovereignty and territorial integrity.', source:'State Council Information Office', url:'https://english.www.gov.cn/', quote:'The official framing emphasizes national reunification and territorial integrity.' },
  { city:'Taipei', label:'Taiwan', code:'TW', color:'#176650', tint:'#e8f3ed', text:'Emphasizes Taiwan’s democratic self-governance and the right of its people to determine their own future.', source:'Office of the President, ROC (Taiwan)', url:'https://english.president.gov.tw/', quote:'The official framing emphasizes democratic self-governance and the will of Taiwan’s people.' },
  { city:'Washington', label:'United States', code:'US', color:'#365ca0', tint:'#eaf0fc', text:'Distinguishes its one China policy from Beijing’s one-China principle and emphasizes peace and stability across the Strait.', source:'U.S. Department of State', url:'https://www.state.gov/', quote:'The official framing emphasizes peace and stability across the Taiwan Strait.' },
]
const claims = [
  {text:'Taiwan operates with its own elected government.', score:96, kind:'Agreement', sources:[1,2]},
  {text:'The governments differ on how Taiwan’s sovereignty should be described.', score:91, kind:'Disagreement', sources:[0,1,2]},
  {text:'Washington’s one China policy differs from Beijing’s one-China principle.', score:88, kind:'Disagreement', sources:[0,2]},
]
const question = 'How do different regions frame Taiwan’s status?'
const focus = 'focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#315abb]'
const box = 'rounded-xl border border-[#dedfd7] bg-[#fffefa]'
function Mark(){return <svg width="24" height="24" viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M3 12 12 4l9 8-9 8zM3 12l9-4 9 4-9 4z" stroke="currentColor" strokeWidth="1.5"/></svg>}

export default function App() {
  const [tab,setTab]=useState('Perspectives')
  const [filter,setFilter]=useState('All claims')
  const [selected,setSelected]=useState(0)
  const [source,setSource]=useState<number|null>(null)
  const [input,setInput]=useState('')
  const [note,setNote]=useState('')
  const [asking,setAsking]=useState(false)
  const visible = claims.map((claim,index)=>({...claim,index})).filter(c=>filter==='All claims'||c.kind===filter)
  const sourceList=source===null?(tab==='Sources'?[0,1,2]:claims[selected].sources):[source]
  function changeTab(value:string){setTab(value);setSource(null)}
  return <div className="min-h-screen bg-[#f6f5ef] text-[#222822]">
    <header className="border-b border-[#dedfd7] bg-[#fffefa]"><div className="mx-auto flex min-h-17 max-w-[1440px] flex-wrap items-center justify-between gap-2 px-5 sm:px-9">
      <div className="flex items-center gap-3"><span className="grid size-9 place-items-center rounded-lg bg-[#24382e] text-white"><Mark/></span><span className="text-xl font-semibold tracking-tight">Parallax</span><span className="ml-2 hidden border-l border-[#dedfd7] pl-4 text-sm text-[#515a50] sm:inline">Research workspace</span></div>
      <button className={`${focus} min-h-11 rounded-lg bg-[#24382e] px-4 text-sm font-medium text-white`} onClick={()=>setAsking(!asking)} aria-expanded={asking}>＋ New question</button>
    </div></header>
    <main className="mx-auto max-w-[1440px] px-5 pb-12 sm:px-9">
      <section className="relative mt-7 overflow-hidden rounded-2xl border border-[#dadfd4] bg-[#eef0e7] px-6 py-8 sm:px-9 sm:py-10">
        <svg className="pointer-events-none absolute -right-20 -top-36 hidden w-[620px] text-[#bec9b7] lg:block" viewBox="0 0 600 470" fill="none" aria-hidden="true"><defs><pattern id="grid" width="14" height="14" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="currentColor"/></pattern><radialGradient id="fade"><stop stopColor="white"/><stop offset="1" stopColor="black"/></radialGradient><mask id="mask"><rect width="600" height="470" fill="url(#fade)"/></mask></defs><g mask="url(#mask)"><rect width="600" height="470" fill="url(#grid)"/>{[0,1,2,3,4,5].map(i=><ellipse key={i} cx="350" cy="240" rx={75+i*31} ry={44+i*19} transform="rotate(-28 350 240)" stroke="currentColor"/>)}<path d="M145 350 563 129M245 58l206 361" stroke="currentColor"/><circle cx="350" cy="240" r="8" fill="#55755d"/><circle cx="455" cy="185" r="5" fill="#55755d"/></g></svg>
        <div className="relative"><div className="flex items-center gap-2 text-xs font-semibold tracking-[.16em] text-[#385744]"><span className="size-2 rounded-full bg-[#387252]"/> RESEARCH NOTEBOOK / 001</div>
        <h1 className="mt-4 max-w-3xl font-serif text-[clamp(2.25rem,5vw,4rem)] leading-[1.04] tracking-[-.045em]">{question}</h1>
        <p className="mt-4 max-w-xl text-sm leading-6 text-[#4b584e]">One question, three regional perspectives. Compare how public sources frame the issue and trace each claim to its evidence.</p>
        <div className="mt-5 flex flex-wrap gap-2">{['3 regions',`${claims.length} claims`,`${regions.length} source references`,'Sample research'].map(item=><span key={item} className="rounded-full border border-[#cad3c7] bg-[#f8f9f3] px-3 py-1.5 text-xs font-medium text-[#374d40]">{item}</span>)}</div></div>
      </section>
      {asking&&<form className={`${box} mt-4 flex flex-wrap gap-2 p-3`} onSubmit={e=>{e.preventDefault();if(input.trim())setNote('This prototype uses the Taiwan claim map only. A live research engine is not connected.')}}><input autoFocus className={`${focus} min-h-11 min-w-0 flex-1 rounded-md border border-[#cbd1c7] px-3 text-sm`} aria-label="New research question" placeholder="Enter a research question" value={input} onChange={e=>{setInput(e.target.value);setNote('')}} required/><button className={`${focus} min-h-11 rounded-md bg-[#24382e] px-4 text-sm text-white`}>Submit question</button><p role="status" className="w-full text-sm text-[#4b584e]">{note||'Sample mode · live research is not connected.'}</p></form>}
      <nav aria-label="Research views" className="mt-5 flex flex-wrap gap-x-6 border-b border-[#dadfd4]">{['Perspectives','Claim map','Sources'].map(item=><button key={item} aria-pressed={tab===item} onClick={()=>changeTab(item)} className={`${focus} min-h-12 border-b-2 px-1 text-sm font-semibold ${tab===item?'border-[#355a45] text-[#264735]':'border-transparent text-[#515a50]'}`}>{item}</button>)}</nav>
      <div className="mt-6 grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(255px,310px)]">
        <div className="min-w-0">
          {tab==='Perspectives'&&<section><h2 className="font-serif text-3xl tracking-tight">Regional perspectives</h2><p className="mt-1 text-sm leading-6 text-[#515a50]">Where the narratives diverge, side by side.</p>
          <div className="mt-4 grid gap-3 md:grid-cols-3">{regions.map((r,i)=><article key={r.code} className={`${box} flex flex-col overflow-hidden`} style={{borderTop:`3px solid ${r.color}`}}><div className="flex flex-1 flex-col p-4"><span className="grid size-9 place-items-center rounded-lg text-xs font-bold" style={{color:r.color,background:r.tint}}>{r.code}</span><h3 className="mt-3 font-serif text-2xl">{r.city}</h3><p className="text-sm font-medium" style={{color:r.color}}>{r.label}</p><p className="mb-3 mt-3 flex-1 text-sm leading-6 text-[#414c43]">{r.text}</p><button aria-pressed={source===i} onClick={()=>setSource(i)} className={`${focus} min-h-11 border-t border-[#e1e3da] text-left text-sm font-semibold text-[#284f3c]`}>Inspect source ↗</button></div></article>)}</div></section>}
          {tab!=='Sources'&&<section className={tab==='Perspectives'?'mt-7':''}><div className="flex flex-wrap items-center justify-between gap-2"><h2 className="font-serif text-3xl tracking-tight">Claim map</h2><label><span className="sr-only">Filter claims</span><select value={filter} onChange={e=>{const value=e.target.value;setFilter(value);setSelected(claims.findIndex(c=>value==='All claims'||c.kind===value));setSource(null)}} className={`${focus} min-h-11 rounded-lg border border-[#d5dbd0] bg-[#fffefa] px-3 text-sm`}><option>All claims</option><option>Agreement</option><option>Disagreement</option></select></label></div><div className={`${box} mt-3 divide-y divide-[#e1e3da]`}>{visible.map(c=><button key={c.text} aria-pressed={selected===c.index&&source===null} onClick={()=>{setSelected(c.index);setSource(null)}} className={`${focus} grid w-full gap-3 rounded-lg p-4 text-left sm:grid-cols-[1fr_110px] ${selected===c.index&&source===null?'bg-[#edf2e9]':'hover:bg-[#f6f7f0]'}`}><span><span className="block text-sm font-semibold">{c.text}</span><span className="mt-1 block text-xs text-[#4c5a50]">{c.kind} · {c.sources.length} references</span></span><span className="text-sm font-semibold text-[#315741]">{c.score}%<span aria-hidden="true" className="mt-1 block h-1.5 rounded-full bg-[#d8e2d6]"><span className="block h-full rounded-full bg-[#457357]" style={{width:`${c.score}%`}}/></span></span></button>)}</div></section>}
          {tab==='Sources'&&<section><h2 className="font-serif text-3xl">Source directory</h2><p className="mt-1 text-sm text-[#515a50]">Public institutions referenced in this sample claim map.</p><div className={`${box} mt-4 divide-y divide-[#e1e3da]`}>{regions.map((r,i)=><button key={r.code} aria-pressed={source===i} onClick={()=>setSource(i)} className={`${focus} block min-h-11 w-full rounded-lg p-4 text-left text-sm font-semibold ${source===i?'bg-[#edf2e9]':''}`}>{r.source}<span className="mt-1 block font-normal text-[#515a50]">{r.label}</span></button>)}</div></section>}
        </div>
        <aside aria-label="Source panel" className={`${box} self-start p-5`}><div className="text-xs font-semibold tracking-[.14em] text-[#385744]">EVIDENCE NOTEBOOK</div><h2 className="mt-2 font-serif text-2xl">Source panel</h2><p className="mt-2 text-sm leading-6 text-[#515a50]">{source!==null?'Selected regional reference':tab==='Sources'?'All sample references':claims[selected].text}</p>
          <div className="mt-4 space-y-3">{sourceList.map(i=>{const r=regions[i];return <article key={r.code} className="rounded-lg border border-[#dedfd7] p-3"><span className="inline-block rounded px-2 py-1 text-xs font-semibold" style={{color:r.color,background:r.tint}}>{r.city} · Official perspective</span><h3 className="mt-2 text-sm font-semibold">{r.source}</h3><p className="mt-1 text-sm leading-5 text-[#515a50]">{r.quote}</p><a className={`${focus} inline-flex min-h-11 items-center text-sm font-semibold text-[#284f3c] underline underline-offset-4`} href={r.url} target="_blank" rel="noreferrer">Institution website ↗</a></article>})}</div><p className="mt-4 text-sm leading-5 text-[#515a50]">Confidence scores and source summaries are illustrative, not live research results.</p>
        </aside>
      </div>
    </main>
  </div>
}
