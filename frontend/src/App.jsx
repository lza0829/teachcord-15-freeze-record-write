import React, { useCallback, useEffect, useMemo, useState } from 'react'

const PAGES = ["教索屏", "录点链", "回放轨", "急停栓", "围栏区", "关节态", "传感册", "教索核", "维护冻录"]
const FREEZE_PAGE = "维护冻录"
const LIST_MAP = {
  录点链: '录点链',
  回放轨: '回放轨',
  急停栓: '急停栓',
  围栏区: '围栏区',
  关节态: '关节态',
  传感册: '传感册',
  教索核: null,
  教索屏: null,
  维护冻录: null,
}

async function api(path, opts) {
  const r = await fetch(path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!r.ok) throw new Error(await r.text())
  return r.json()
}

function fmtCell(v) {
  if (v === null || v === undefined || v === '') return '—'
  if (typeof v === 'number' && v > 1e8) {
    try { return new Date(v * 1000).toLocaleTimeString('zh-CN', { hour12: false }) } catch { return String(v) }
  }
  return String(v)
}

function 冻结回执(path, r) {
  if (!r || typeof r !== 'object') return String(r)
  if (path.includes('/维护冻/下冻令')) {
    if (r.ok === false) return `下冻令未成：${r.错码 || '未知原因'}`
    return `冻结令已签发${r.幂等 ? '（该臂已有开令，幂等返回）' : ''}：${r.证号}｜${r.臂号}·冻结世代 ${r.世代}，冻录灯转红禁录。`
  }
  if (path.includes('/维护冻/解冻')) {
    if (r.ok === false) return `解冻未成：${r.错码 || '未知原因'}（${r.原因 || ''}）`
    return `解冻签放完成（${r.签放人 || '维护主管'}）：${r.证号}｜世代 ${r.世代}，冻录灯回绿，可录水位回翻。`
  }
  if (path.includes('/维护冻/点录')) {
    if (r.ok === false) return `点录被冻闸红拒：${r.错码 || '未知原因'}${r.原因 ? '｜' + r.原因 : ''}`
    return `点录成功：${r.点号}（${r.臂号}·序 ${r.序}），冻录灯绿。`
  }
  if (path.includes('/维护冻/核证')) {
    return r.有效
      ? `冻证可核：${r.证号}｜${r.臂号}·冻结世代 ${r.冻结世代}，票印有效。`
      : `冻证红拒：${r.错码 || ''}｜${r.原因 || ''}`
  }
  if (path.includes('/维护冻/导出账')) {
    if (r.ok === false) return `导出会话账未成：${r.错码 || '未知原因'}`
    return `维护会话账已导出（单放冻证验收目录）：${r.件}（会话 ${r.会话数}、冻令 ${r.冻令数}、写账 ${r.写账数}，核账${r.核账一致 ? '一致' : '冲突'}）。`
  }
  if (path.includes('/维护冻/清残')) {
    if (r.ok === false) return `清残未成：${r.错码 || '未知原因'}`
    return `半写清残完成：回退残点 ${(r.回退点 || []).length} 条、清除残证 ${(r.清除残证 || []).join('、') || '无'}；证据：${r.验收件 || '—'}`
  }
  if (path.includes('/维护冻/半写注入')) {
    if (r.ok === false) return `半写注入未成：${r.错码 || '未知原因'}`
    return `已拉起半写冻证 ${r.证号}（${r.臂号}）：残点 ${(r.注入残点 || []).join('、')}，活点 ${r.活点}。点“清残收口”可退回冻前。`
  }
  return null
}

function 回执文案(path, r) {
  const 冻 = 冻结回执(path, r)
  if (冻) return 冻
  if (!r || typeof r !== 'object') return String(r)
  if (r.ok === false) return `未成：${r.错码 || '未知原因'}`
  if (path.includes('清场归零')) return `已清场。急停${r.急停 || '松'}，围栏 ${r.围栏 ?? '—'} 区开着。`
  if (path.includes('灌一撮录点')) {
    if (r.ok === false) return `灌录点被冻闸红拒：${r.错码 || '未知原因'}`
    const rows = r.行 || []
    const list = rows.map((x) => `${x.点号}（序 ${x.序}）`).join('、')
    return `已灌录点 ${rows.length} 条${list ? '：' + list : '。'}`
  }
  if (path.includes('开回放')) return `已开回放。轨号 ${r.轨号 || '—'}，进度序 ${r.进度序 ?? '—'}。`
  if (path.includes('扳急停')) return `急停已扳。打断回放轨 ${r.打断轨 ?? 0} 条。`
  if (path.includes('松急停')) return `急停已松。`
  if (path.includes('半截录点')) return r.半截脏 ? '已打半截录点脏标，教索核会未齐。' : '半截录点已执行。'
  return '操作完成。'
}

function pageFromHash() {
  try {
    const h = decodeURIComponent((window.location.hash || '').replace(/^#\/?/, ''))
    return PAGES.includes(h) ? h : '教索屏'
  } catch {
    return '教索屏'
  }
}

function 冻录灯({ row, big }) {
  if (!row) return <span className={`lamp ${big ? 'lamp-big' : ''} lamp-unknown`}>冻况加载中…</span>
  const frozen = row.可录 === false || row.冻录灯 === '冻红'
  return (
    <span className={`lamp ${big ? 'lamp-big' : ''} ${frozen ? 'lamp-frozen' : 'lamp-ok'}`} role="status"
      title={frozen ? '冻结令有效：录点写口必须失败，禁止画可录' : '已解冻：录点可写（绿）'}>
      <i className="lamp-dot" />
      {frozen ? '冻录灯 · 冻结禁录' : '冻录灯 · 可录'}
    </span>
  )
}

function FreezeStrip({ 冻况, arm, onArm, onGoto, on点录 }) {
  const row = (冻况?.臂表 || []).find((r) => r.臂号 === arm) || null
  return (
    <div className="freeze-strip">
      <div className="freeze-strip-head">
        <span className="freeze-badge">维护冻录模块</span>
        <冻录灯 row={row} />
        <div className="arm-seg" role="tablist" aria-label="臂号">
          {['臂甲', '臂乙'].map((a) => (
            <button key={a} className={arm === a ? 'arm-on' : ''} onClick={() => onArm(a)}>{a}</button>
          ))}
        </div>
        <button className="link-btn" onClick={onGoto}>进维护冻录 →</button>
      </div>
      <div className="freeze-metrics">
        <div><span>臂号</span><b>{arm}</b></div>
        <div><span>冻结证</span><b className={row?.冻结证有无 === '有' ? 'mfz-text' : 'muted'}>{row ? row.冻结证有无 : '—'}</b></div>
        <div className="mfz-cell"><span>MFZ 证号（与臂同屏）</span><b className="mfz">{row?.证号 || '无冻证'}</b></div>
        <div><span>冻结世代</span><b>{row?.冻结世代 ?? '—'}</b></div>
        <div><span>活点数</span><b>{row?.活点数 ?? '—'}</b></div>
        <div className="strip-actions">
          <button className="btn-record" onClick={on点录}>点录（录点键）</button>
        </div>
      </div>
    </div>
  )
}

function DataTable({ rows, 列序, 标题 }) {
  const cols = 列序 || (rows[0] ? Object.keys(rows[0]) : [])
  if (!rows.length) return <p className="hint">{标题 || '暂无记录'}</p>
  return (
    <div className="table-scroll">
      <table>
        <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, i) => (
            <tr key={i}>{cols.map((c) => <td key={c}>{fmtCell(row[c])}</td>)}</tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function App() {
  const [page, setPage] = useState(pageFromHash)
  const [概, set概] = useState(null)
  const [rows, setRows] = useState([])
  const [核, set核] = useState(null)
  const [冻况, set冻况] = useState(null)
  const [证列表, set证列表] = useState([])
  const [账列表, set账列表] = useState([])
  const [写账, set写账] = useState([])
  const [读证, set读证] = useState(null)
  const [arm, setArm] = useState('臂甲')
  const [msg, setMsg] = useState('')

  const goto = useCallback((p) => {
    setPage(p)
    try { window.location.hash = '#/' + encodeURIComponent(p) } catch { /* ignore */ }
  }, [])

  useEffect(() => {
    const onHash = () => setPage(pageFromHash())
    window.addEventListener('hashchange', onHash)
    return () => window.removeEventListener('hashchange', onHash)
  }, [])

  const refresh = useCallback(async () => {
    const [g, f] = await Promise.all([
      api('/api/情概况').catch(() => null),
      api('/api/维护冻/况').catch(() => null),
    ])
    set概(g)
    set冻况(f)
    if (page === '教索核') {
      set核(await api('/api/教索核').catch(() => null))
      setRows([])
    } else if (LIST_MAP[page]) {
      setRows(await api('/api/列表/' + LIST_MAP[page]).catch(() => []))
      set核(null)
    } else if (page === FREEZE_PAGE) {
      const [证, 账, 写] = await Promise.all([
        api('/api/维护冻/证列表').catch(() => []),
        api('/api/维护冻/账列表').catch(() => []),
        api('/api/维护冻/写账').catch(() => []),
      ])
      set证列表(证 || [])
      set账列表(账 || [])
      set写账(写 || [])
      setRows([])
      set核(null)
    } else {
      setRows([])
      set核(null)
    }
  }, [page])

  useEffect(() => { refresh().catch((e) => setMsg(String(e))) }, [refresh])

  async function act(path, body) {
    setMsg('')
    try {
      const r = await api(path, { method: 'POST', body: body ? JSON.stringify(body) : undefined })
      setMsg(回执文案(path, r))
      if (path.includes('/维护冻/核证')) set读证(r)
      await refresh()
    } catch (e) {
      setMsg(`失败：${e.message || String(e)}`)
    }
  }

  const cols = rows[0] ? Object.keys(rows[0]) : []
  const 冻臂行 = useMemo(() => (冻况?.臂表 || []), [冻况])
  const 当前冻行 = 冻臂行.find((r) => r.臂号 === arm) || null
  const 急停旁听 = 概?.急停态 === '扳' ? '急停栓=扳（红·旁听）' : `急停栓=${概?.急停态 ?? '—'}（旁听）`
  const 回放旁听 = `回放轨=${概?.回放中 ?? '—'} 条放中（旁听）`

  return (
    <div className="shell">
      <header className="hero">
        <div>
          <p className="eyebrow">机器人示教控制 · 维护冻结录写闸</p>
          <h1>教索</h1>
          <p className="lede">录点成链，回放受急停与围栏约束；维护冻结令下，录点写口钉死必红。</p>
        </div>
        <div className="stats">
          <div><b>{概?.录点活 ?? '—'}</b><span>录点活</span></div>
          <div><b>{概?.回放中 ?? '—'}</b><span>回放中</span></div>
          <div className={概?.急停态 === '扳' ? 'danger' : ''}><b>{概?.急停态 ?? '—'}</b><span>急停（红钮独立）</span></div>
        </div>
      </header>

      <main className="panel">
        {page === '教索屏' && (
          <section>
            <h2>教索屏</h2>
            <div className="actions">
              <button onClick={() => act('/api/清场归零')}>清场归零</button>
              <button onClick={() => act('/api/灌一撮录点', { 条数: 3 })}>灌一撮录点</button>
              <button onClick={() => act('/api/开回放')}>开回放</button>
              <button className="warn" onClick={() => act('/api/扳急停')}>扳急停（红钮）</button>
              <button onClick={() => act('/api/松急停')}>松急停</button>
              <button onClick={() => act('/api/半截录点')}>半截录点</button>
            </div>
            <p className="hint">先清场灌点，再开回放；急停扳起后回放须停。维护冻结口径见下方冻录模块。</p>
            <FreezeStrip 冻况={冻况} arm={arm} onArm={setArm} onGoto={() => goto(FREEZE_PAGE)}
              on点录={() => act('/api/维护冻/点录', { 臂号: arm })} />
          </section>
        )}

        {page === '教索核' && 核 && (
          <section>
            <h2>教索核</h2>
            <p className={核.核对位 === '通过' ? 'ok' : 'bad'}>核对位：{核.核对位}</p>
            <table>
              <tbody>
                {Object.entries(核).filter(([k]) => k !== '冻录核').map(([k, v]) => (
                  <tr key={k}><th>{k}</th><td>{fmtCell(v)}</td></tr>
                ))}
              </tbody>
            </table>

            <h3 className="freeze-h">维护冻录核（臂号 · 冻结证有无 · 活点数 · 冻结世代）</h3>
            <div className="table-scroll">
              <table className="freeze-table">
                <thead>
                  <tr><th>臂号</th><th>冻结证有无</th><th>MFZ 证号（与臂同屏）</th><th>冻结世代</th><th>活点数</th><th>冻录灯</th><th>核账</th></tr>
                </thead>
                <tbody>
                  {冻臂行.map((r) => (
                    <tr key={r.臂号} className={r.可录 ? '' : 'row-frozen'}>
                      <td><b>{r.臂号}</b></td>
                      <td>{r.冻结证有无 === '有' ? <span className="tag tag-ticket">有证</span> : <span className="tag tag-none">无证</span>}</td>
                      <td className="mfz">{r.证号 || '—'}</td>
                      <td>{r.冻结世代}</td>
                      <td>{r.活点数}</td>
                      <td><冻录灯 row={r} /></td>
                      <td>{r.核账一致 ? <span className="ok">一致</span> : <span className="bad">冲突</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {冻况 && 冻况.核账一致 === false && (
              <p className="bad">核账发现混写双真相：{(冻况.冲突 || []).join('；')}</p>
            )}
          </section>
        )}

        {page === '录点链' && (
          <section>
            <h2>录点链 <span className="page-note">（主写；急停栓、回放轨旁听）</span></h2>
            <div className="observer-row">
              <span className="observer-chip">{急停旁听}</span>
              <span className="observer-chip">{回放旁听}</span>
            </div>
            <FreezeStrip 冻况={冻况} arm={arm} onArm={setArm} onGoto={() => goto(FREEZE_PAGE)}
              on点录={() => act('/api/维护冻/点录', { 臂号: arm })} />
            <div className="actions">
              <button className="btn-record" onClick={() => act('/api/维护冻/点录', { 臂号: arm })}>
                点录（录点键 · 过冻闸）
              </button>
              <button onClick={() => act('/api/灌一撮录点', { 条数: 3 })}>灌一撮录点（主链批量）</button>
            </div>
            <table>
              <thead><tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr></thead>
              <tbody>
                {rows.map((row, i) => (
                  <tr key={i}>{cols.map((c) => <td key={c}>{fmtCell(row[c])}</td>)}</tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        {page === FREEZE_PAGE && (
          <section className="freeze-page">
            <h2>维护冻录闸门 <span className="page-note">maint_freeze_gate · 口径：维护会话账持冻令世代</span></h2>
            <div className="freeze-top">
              <冻录灯 row={当前冻行} big />
              <span className={`核账-badge ${冻况?.核账一致 === false ? 'bad-badge' : 'ok-badge'}`}>
                会话账×冻令核账：{冻况 ? (冻况.核账一致 ? '一致' : '冲突（双真相）') : '加载中'}
              </span>
              <div className="arm-seg" role="tablist" aria-label="臂号">
                {['臂甲', '臂乙'].map((a) => (
                  <button key={a} className={arm === a ? 'arm-on' : ''} onClick={() => setArm(a)}>{a}</button>
                ))}
              </div>
            </div>

            <div className="freeze-metrics freeze-metrics-big">
              <div><span>臂号</span><b>{arm}</b></div>
              <div><span>冻结证有无</span><b>{当前冻行?.冻结证有无 ?? '—'}</b></div>
              <div className="mfz-cell"><span>证号 MFZ（与臂号同屏）</span><b className="mfz">{当前冻行?.证号 || '无冻证'}</b></div>
              <div><span>冻结世代</span><b>{当前冻行?.冻结世代 ?? '—'}</b></div>
              <div><span>活点数</span><b>{当前冻行?.活点数 ?? '—'}</b></div>
            </div>

            <div className="actions freeze-actions">
              <button className="btn-freeze" onClick={() => act('/api/维护冻/下冻令', { 臂号: arm })}>下冻令（签发冻结令）</button>
              <button className="btn-record" onClick={() => act('/api/维护冻/点录', { 臂号: arm })}>点录 · 录点键</button>
              <button className="btn-thaw" onClick={() => act('/api/维护冻/解冻', { 臂号: arm })}>解冻签放（解冻键·绿）</button>
              <button onClick={() => act('/api/维护冻/核证', { 证号: 当前冻行?.证号 || 'MFZ-臂甲-0001', 臂号: arm })}>读冻证 / 核票</button>
              <button onClick={() => act('/api/维护冻/导出账', {})}>导出会话账</button>
              <button className="btn-torn" onClick={() => act('/api/维护冻/半写注入', {})}>半写演练（注入 torn）</button>
              <button className="btn-clean" onClick={() => act('/api/维护冻/清残', {})}>半写清残收口</button>
            </div>
            <p className="hint">
              点验链：下冻令 → 点录红（MAINT_FREEZE_OPEN）→ 读冻证（MFZ/臂/世代）→ 半写演练+清残（活点退回冻前）
              → 邻臂切换核票（禁串）→ 解冻转绿 → 导出会话账。维护冻入口为冻蓝，急停红钮在急停栓/教索屏，二者分色。
            </p>

            {读证 && (
              <div className={`verify-card ${读证.有效 ? 'verify-ok' : 'verify-bad'}`}>
                <b>核证结果：{读证.有效 ? '有效' : '红拒'}（{读证.错码 || '无错码'}）</b>
                <span>{读证.原因}</span>
                {读证.证 && (
                  <pre>{JSON.stringify({ 证号: 读证.证.证号, 臂号: 读证.证.臂号, 世代: 读证.证.世代, 态: 读证.证.态, 票印: 读证.证.票印 }, null, 2)}</pre>
                )}
              </div>
            )}

            <h3 className="freeze-h">各臂冻况（教索核同构列）</h3>
            <DataTable rows={冻臂行} 列序={['臂号', '冻结证有无', '证号', '冻结世代', '活点数', '冻录灯', '可录', '核账一致']} />

            <h3 className="freeze-h">冻令（MFZ 冻结证）</h3>
            <DataTable rows={证列表} 列序={['证号', '臂号', '世代', '签发人', '态', '票印', '签发时', '解冻时']} />

            <h3 className="freeze-h">维护会话账（持冻令世代 · 单一真相）</h3>
            <DataTable rows={账列表} 列序={['会话号', '臂号', '冻证号', '持冻世代', '态', '开立时', '解冻时', '解冻签放人', '导出时']} />

            <h3 className="freeze-h">冻写账（写口留痕 / 旁听对账）</h3>
            <DataTable rows={写账} 列序={['臂号', '证号', '世代', '线程', '来源', '条数', '结果', '错码', '冻态', '尝试时']} />
          </section>
        )}

        {LIST_MAP[page] && page !== '录点链' && (
          <section>
            <h2>{page}</h2>
            <div className="actions">
              {page === '回放轨' && <button onClick={() => act('/api/开回放')}>开回放</button>}
              {page === '急停栓' && (
                <>
                  <button className="warn" onClick={() => act('/api/扳急停')}>扳急停（红钮）</button>
                  <button onClick={() => act('/api/松急停')}>松急停</button>
                </>
              )}
            </div>
            <table>
              <thead>
                <tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr>
              </thead>
              <tbody>
                {rows.map((row, i) => (
                  <tr key={i}>
                    {cols.map((c) => <td key={c}>{fmtCell(row[c])}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        )}

        {msg && <p className="msg">{msg}</p>}
      </main>

      <nav className="dock">
        {PAGES.map((p) => (
          <button key={p}
            className={`${page === p ? 'on' : ''} ${p === FREEZE_PAGE ? 'freeze-tab' : ''}`}
            onClick={() => goto(p)}>{p}</button>
        ))}
      </nav>
    </div>
  )
}
