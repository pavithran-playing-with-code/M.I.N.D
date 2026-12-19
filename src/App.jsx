// The M.I.N.D HUD: not a page, a workspace. Everything on it is a widget you can drag anywhere on the grid, resize,
// send to an edge as a live icon or throw into the vortex, and it stays that way (the backend keeps the layout,
// workspace.py). No buttons on anything: only gestures. Tap the core once for the Control Center.
// It asks the Python backend what's happening 5 times a second.
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import Orb from './components/Orb.jsx'
import ChatLog from './components/ChatLog.jsx'
import { InternetCard, LaptopCard, LimitsCard, WeatherCard } from './components/InfoPanel.jsx'
import CommandBar from './components/CommandBar.jsx'
import VoiceVolume from './components/VoiceVolume.jsx'
import Showcase from './components/Showcase.jsx'
import CoreAura from './components/CoreAura.jsx'
import Vortex from './components/Vortex.jsx'
import { ScreenBody, WindowStrip } from './components/ScreenView.jsx'
import Controls from './components/Controls.jsx'
import Guide from './components/Guide.jsx'
import Tour from './components/Tour.jsx'
import Notes from './components/Notes.jsx'
import QuickBar from './components/QuickBar.jsx'
import Setup from './components/Setup.jsx'
import Icon, { BatteryIcon, Dial, WifiIcon } from './components/Icon.jsx'
import { DockIcon, Widget } from './components/Widget.jsx'
import { DialClock, WorldClock } from './components/WorldClock.jsx'
import { bestMatch, post, statusLabel, useInfo, useMind, useOpenWindows } from './mind.js'
import { useWeatherNow, weatherIcon } from './weather.js'
import './App.css'

// Colours for the "Colour" setting: [the colour, the same as r, g, b]
const THEMES = {
  cyan: ['#3ee0ff', '62, 224, 255'],
  gold: ['#ffc65c', '255, 198, 92'],
  green: ['#3dff9a', '61, 255, 154'],
  violet: ['#b58cff', '181, 140, 255'],
  white: ['#dcecf5', '220, 236, 245'],
}
const ZOOM = { small: 0.9, normal: 1, large: 1.12 }

const desktop = window.mindDesktop  // only in Jarvis mode (the desktop app): real windows can work inside the HUD
const DEFAULT_LOOK = { aura: true, motion: true, theme: 'cyan', text_size: 'normal', clock_24: false, clock_seconds: true, grid_size: '16', show_grid: true }

// Where everything starts, as shares of the screen. Your own moves are saved on top of these.
const START = {
  brand: { x: 0.012, y: 0.012, w: 0.17, h: 0.085 },
  clock: { x: 0.815, y: 0.012, w: 0.175, h: 0.09 },
  weather: { x: 0.012, y: 0.105, w: 0.185, h: 0.315 },
  internet: { x: 0.012, y: 0.43, w: 0.185, h: 0.24 },
  laptop: { x: 0.012, y: 0.68, w: 0.185, h: 0.19 },
  limits: { x: 0.012, y: 0.878, w: 0.185, h: 0.112 },
  chat: { x: 0.735, y: 0.11, w: 0.255, h: 0.46 },
  notes: { x: 0.735, y: 0.585, w: 0.255, h: 0.3 },  // (the corner below it stays free for the floating reactor)
  core: { x: 0.26, y: 0.11, w: 0.41, h: 0.8 },
  show: { x: 0.21, y: 0.1, w: 0.51, h: 0.7 },
  screen: { x: 0.205, y: 0.11, w: 0.52, h: 0.71 },
  screen2: { x: 0.385, y: 0.11, w: 0.34, h: 0.71 },
  windows: { x: 0.205, y: 0.83, w: 0.42, h: 0.16 },
}
if (desktop) START.core = { x: 0.26, y: 0.11, w: 0.41, h: 0.71 }  // (Jarvis mode: the windows strip is below it)
const PAIR = { screen: { x: 0.045, y: 0.11, w: 0.34, h: 0.71 }, screen2: { x: 0.39, y: 0.11, w: 0.34, h: 0.71 } }  // two windows side by side
const MIN_WINDOW = { w: 520, h: 340 }  // (px) Chrome can't get smaller than about this
const MOST_WINDOWS = 2
const CORE_ASIDE = { x: 0.635, y: 0.825, w: 0.09, h: 0.165 }  // the core steps aside while something big is showing
const SCALES = new Set(['weather', 'internet', 'laptop', 'limits', 'brand', 'clock'])  // these grow and shrink like a picture

// Always fully on the screen, wherever it was saved or dragged (the bottom strip once got lost below the screen)
function onScreen(spot) {
  const w = Math.min(spot.w, 1), h = Math.min(spot.h, 1)
  return { ...spot, w, h, x: Math.max(0, Math.min(1 - w, spot.x)), y: Math.max(0, Math.min(1 - h, spot.y)) }
}

// Your layout: mine right away, and saved. A change from the backend ("Mind, hide the weather") comes in by its number.
function useLayout(incoming) {
  const [layout, setLayout] = useState(null)
  if (incoming && (!layout || incoming.v > layout.v)) setLayout(incoming)
  const change = useCallback((make) => {
    setLayout((old) => {
      const next = make(old)
      post('/api/workspace', { layout: next }).then((r) => r.json()).then((r) => {
        setLayout((now) => (now && r.v ? { ...now, v: Math.max(now.v, r.v) } : now))
      }).catch(() => {})
      return next
    })
  }, [])
  return [layout, change]
}

export default function App() {
  const [mind, online] = useMind()
  const [layout, changeLayout] = useLayout(mind.workspace)
  const info = useInfo(online)
  const weatherNow = useWeatherNow(online)
  const look = mind.look || DEFAULT_LOOK
  const status = online ? mind.status : 'offline'
  const show = online ? mind.showcase : null  // pictures M.I.N.D is showing
  const grid = Number(look.grid_size) || 16

  const [deckOpen, setDeckOpen] = useState(false)
  const [tapNote, setTapNote] = useState('')  // what a tap on the core is doing, shown under it for a moment
  useEffect(() => {
    if (!tapNote) return undefined
    const timer = setTimeout(() => setTapNote(''), 4000)
    return () => clearTimeout(timer)
  }, [tapNote])

  // "Mind, open settings" (the number goes up each time), and Ctrl + , on the keyboard
  const asked = mind.controls_open
  const [lastAsked, setLastAsked] = useState(asked)
  if (asked !== lastAsked) {
    setLastAsked(asked)
    // (undefined: the page just loaded. An old ask doesn't count, but one made seconds ago does: "open settings" with the
    //  HUD closed opens the HUD first, and that fresh page used to skip the panel, so it took asking twice)
    if (lastAsked !== undefined || mind.controls_fresh) setDeckOpen(true)
  }
  // The Mind Guide: the ? button, F1, or "Mind, help" (the number goes up each time, like settings)
  const [guide, setGuide] = useState(null)  // null = closed, else { tab, find }
  const [tour, setTour] = useState(false)   // the step-by-step tour (first start, "Mind, give me a tour", the guide's button)
  const guideAsk = mind.guide
  const [lastGuide, setLastGuide] = useState(guideAsk?.n)
  if (guideAsk && guideAsk.n !== lastGuide) {
    setLastGuide(guideAsk.n)
    if (guideAsk.tab === 'close') { setGuide(null); setTour(false) }  // "Mind, hide the guide"
    else if (guideAsk.tab === 'tour') { if (lastGuide !== undefined || guideAsk.fresh) { setDeckOpen(false); setGuide(null); setTour(true) } }
    else if (lastGuide !== undefined || guideAsk.fresh) { setDeckOpen(false); setGuide({ tab: guideAsk.tab, find: guideAsk.find }) }
  }
  useEffect(() => {
    function key(e) {
      if (e.key === 'F1') {
        e.preventDefault()
        setGuide((g) => (g ? null : { tab: 'controls', find: '' }))
      }
      if (e.ctrlKey && e.key === ',') {
        e.preventDefault()
        setDeckOpen((open) => !open)
      }
      if (e.ctrlKey && !e.shiftKey && e.key.toLowerCase() === 'm') {  // the Mail panel
        e.preventDefault()
        post('/api/mail/panel', {})
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])

  // The chosen colour: the whole HUD's cyan comes from these two
  useEffect(() => {
    const [color, rgb] = THEMES[look.theme] || THEMES.cyan
    document.documentElement.style.setProperty('--cyan', color)
    document.documentElement.style.setProperty('--cyan-rgb', rgb)
  }, [look.theme])

  // ---------- Jarvis mode: the real window in the HUD ----------
  const [shown, setShown] = useState([])  // the windows inside the HUD: { handle, title, tab, slot }
  const [wide, setWide] = useState(0)     // the handle of the one filling the HUD
  const [resizing, setResizing] = useState(false)
  const [moveTick, setMoveTick] = useState(0)
  const windows = useOpenWindows(Boolean(desktop))
  const sendBack = useCallback((handle) => {
    setShown((list) => list.filter((one) => one.handle !== handle))
    setWide((now) => (now === handle ? 0 : now))
  }, [])
  // Click a window or tab in the strip: in. Click it again: back to the strip. Another tab of a window that's inside:
  // that window shows that tab (a Chrome window can only show one tab at a time).
  const choose = useCallback((window) => {
    setShown((list) => {
      const same = list.find((one) => one.handle === window.handle)
      if (same) {
        if (same.tab === window.tab) return list.filter((one) => one !== same)
        return list.map((one) => (one === same ? { ...one, ...window } : one))
      }
      const kept = list.length >= MOST_WINDOWS ? list.slice(1) : list
      const slot = kept.some((one) => one.slot === 0) ? 1 : 0
      return [...kept, { ...window, slot }]
    })
    changeLayout((old) => ({ ...old, order: (old.order || []).filter((o) => o !== 'screen' && o !== 'screen2') }))
  }, [changeLayout])
  const screenRequest = online ? mind.screen_view : null
  const requestId = screenRequest ? screenRequest.id : 0
  const [lastRequest, setLastRequest] = useState(0)
  if (desktop && requestId !== lastRequest) {
    // A voice request ("show my VS Code in the HUD" / "close the view"), or you took a window out yourself
    setLastRequest(requestId)
    if (screenRequest?.close) {
      setShown(screenRequest.close === true ? [] : shown.filter((one) => one.handle !== screenRequest.close))
      post('/api/screen_result', { id: requestId, shown: 'closed', open: [] })
    } else if (screenRequest) {
      const match = bestMatch(windows, screenRequest.name)
      if (match && !shown.some((one) => one.handle === match.handle && one.tab === match.tab)) choose(match)
      post('/api/screen_result', { id: requestId, shown: match ? match.title : '', open: windows.map((w) => w.title) })
    }
  }

  // A window was closed by itself: its view goes too
  if (shown.length && windows.length && shown.some((one) => !windows.some((w) => w.handle === one.handle))) {
    setShown(shown.filter((one) => windows.some((w) => w.handle === one.handle)))
  }

  // The window changed size (F11, for example): everything fits again, and windows inside the HUD follow
  useEffect(() => {
    const again = () => setMoveTick((t) => t + 1)
    window.addEventListener('resize', again)
    return () => window.removeEventListener('resize', again)
  }, [])

  // ---------- Moving things ----------
  const commit = useCallback((id, place) => {
    changeLayout((old) => ({ ...old, widgets: { ...old.widgets, [id]: place } }))
  }, [changeLayout])
  const front = useCallback((id) => {
    changeLayout((old) => (old.order?.[old.order.length - 1] === id ? old : { ...old, order: [...(old.order || []).filter((o) => o !== id), id] }))
  }, [changeLayout])
  // A window in the HUD follows its widget while it's dragged (about 20 times a second is enough)
  const lastFollow = useRef(0)
  const followMove = useCallback(() => {
    if (performance.now() - lastFollow.current < 50) return
    lastFollow.current = performance.now()
    setMoveTick((t) => t + 1)
  }, [])
  const openDocked = useCallback((id) => {
    changeLayout((old) => ({ ...old, widgets: { ...old.widgets, [id]: { ...old.widgets[id], mode: 'open' } } }))
  }, [changeLayout])
  const moveDocked = useCallback((id, spot) => {
    changeLayout((old) => ({ ...old, widgets: { ...old.widgets, [id]: { ...old.widgets[id], ...spot } } }))
  }, [changeLayout])

  // "Put it back where it was": the saved place is dropped, so the card starts where it was built to be
  const resetPlace = useCallback((id) => {
    changeLayout((old) => {
      const widgets = { ...old.widgets }
      delete widgets[id]
      return { ...old, widgets }
    })
  }, [changeLayout])

  const flipClock = useCallback((id) => {
    changeLayout((old) => ({ ...old, clocks: old.clocks.map((c) => (c.id === id ? { ...c, h24: !c.h24 } : c)) }))
  }, [changeLayout])
  const flipLocal = useCallback(() => post('/api/settings', { key: 'clock_24', value: !look.clock_24 }), [look.clock_24])

  const clocks = useMemo(() => layout?.clocks || [], [layout])
  const big = Boolean(show || shown.length)  // something big is showing
  // Where a window inside the HUD goes: your own spot, or side by side when there are two; never smaller than an app can be
  const screenId = (one) => (one.slot ? 'screen2' : 'screen')
  const screenPlace = (one) => {
    const id = screenId(one)
    const saved = layout?.widgets?.[id]
    const spot = saved && 'x' in saved ? saved : shown.length > 1 ? PAIR[id] : START[id]
    return onScreen({ ...spot, w: Math.max(spot.w, MIN_WINDOW.w / innerWidth), h: Math.max(spot.h, MIN_WINDOW.h / innerHeight) })
  }
  const place = (id) => {
    const saved = layout?.widgets?.[id] || {}
    let start = START[id]
    if (id === 'core') {
      // The core has its own place: it doesn't move. It only steps aside if something big is where it stands.
      if (!big) return START.core
      const others = show ? [{ ...START.show, ...layout?.widgets?.show }] : shown.map((one) => screenPlace(one))
      const mine = START.core
      const overlaps = others.some((o) => mine.x < o.x + o.w && o.x < mine.x + mine.w && mine.y < o.y + o.h && o.y < mine.y + mine.h)
      return overlaps ? CORE_ASIDE : START.core
    }
    if (!start) {  // a city clock: next to the local one
      const i = clocks.findIndex((c) => c.id === id)
      start = { x: Math.max(0.2, START.clock.x - (i + 1) * 0.15), y: 0.012, w: 0.145, h: 0.09 }
    }
    return onScreen({ ...start, ...saved })
  }
  const modeOf = (id) => (id === 'core' ? 'open' : layout?.widgets?.[id]?.mode || 'open')
  const zOf = (id) => {
    const i = (layout?.order || []).indexOf(id)
    if (i < 0) return id === 'screen' || id === 'show' ? 100 : 10  // (a window or picture panel comes in on top)
    return 10 + i + 1
  }

  const zoom = ZOOM[look.text_size] || 1
  const here = (id, extra = {}) => ({
    id, place: place(id), z: zOf(id), grid, onCommit: commit, onFront: front, onChange: shown.length ? followMove : undefined,
    scaleFrom: SCALES.has(id) && START[id] ? START[id].w * innerWidth * (id === 'brand' || id === 'clock' ? 1 : 1.09) : undefined,
    zoomExtra: id === 'core' || id === 'screen' ? 1 : zoom, ...extra,
  })

  // What the gear on a card offers: its own options first, then "put it back", and Widget adds edge/hide itself
  const menuFor = (id, extra) => {
    if (extra?.menu === null) return undefined   // the core and windows inside the HUD have no gear
    const rows = [...(extra?.menu || [])]
    if (layout?.widgets?.[id] && START[id]) rows.push({ icon: 'reset', name: 'Put it back', run: () => resetPlace(id) })
    rows.push({ icon: 'gear', name: 'All settings…', run: () => setDeckOpen(true) })
    return rows
  }
  const showWidget = (id, node, extra) => (modeOf(id) === 'open'
    ? <Widget key={id} {...here(id, extra)} menu={menuFor(id, extra)}>{node}</Widget> : null)
  const docked = [...Object.keys(START), ...clocks.map((c) => c.id)].filter((id) => modeOf(id) === 'dock')
  const label = tapNote || statusLabel(status)
  const layoutKey = `${JSON.stringify(layout?.widgets)}${JSON.stringify(layout?.order)}${moveTick}${wide}`

  // ---------- The live icons at the edges, and what they show when you hover them ----------
  const sys = info?.system
  const iconOf = (id, clock) => {
    if (id === 'weather') {
      return <Dial value={weatherNow ? weatherNow.temp / 50 : null}><Icon name={weatherIcon(weatherNow)} size={15} /><b>{weatherNow ? `${weatherNow.temp}°` : '—'}</b></Dial>
    }
    if (id === 'internet') {
      const mbps = info?.speed?.result?.down
      return <Dial value={info?.wifi ? info.wifi.signal / 100 : null}><WifiIcon signal={info?.wifi?.signal} size={15} /><b>{mbps != null ? Math.round(mbps) : '—'}</b></Dial>
    }
    if (id === 'laptop') {
      const low = sys && !sys.charging && sys.battery < 20
      return <Dial value={sys ? sys.battery / 100 : null} tone={low ? 'danger' : ''}><BatteryIcon level={sys?.battery} charging={sys?.charging} size={15} /><b>{sys ? `${sys.battery}%` : '—'}</b></Dial>
    }
    if (id === 'limits') {
      const top = info?.limits?.[0]
      const share = top?.limit ? top.left / top.limit : null
      return <Dial value={share} tone={share != null && share < 0.2 ? 'warn' : ''}><Icon name="gauge" size={15} /><b>{share != null ? `${Math.round(share * 100)}%` : '—'}</b></Dial>
    }
    if (id === 'chat') return <Dial><Icon name="chat" size={22} /></Dial>
    if (id === 'notes') return <Dial><Icon name="note" size={22} /></Dial>
    if (id === 'brand') return <Dial><Icon name="logo" size={22} /></Dial>
    if (id === 'windows') return <Dial><Icon name="windows" size={15} /><b>{windows.length}</b></Dial>
    return <DialClock city={clock?.city} tz={clock?.tz} />
  }
  const peekOf = (id, clock) => {
    if (id === 'weather') return <WeatherCard weather={weatherNow} />
    if (id === 'internet') return <InternetCard info={info} online={online} />
    if (id === 'laptop') return <LaptopCard info={info} />
    if (id === 'limits') return <LimitsCard info={info} />
    if (id === 'clock') return <WorldClock h24={look.clock_24} seconds={look.clock_seconds} />
    if (clock) return <WorldClock city={clock.city} tz={clock.tz} h24={clock.h24} seconds={look.clock_seconds} />
    if (id === 'chat') {
      const recent = (mind.messages || []).slice(-3)
      return (
        <div className="card peek-chat">
          <div className="card-head"><span>Conversation</span></div>
          {recent.length ? recent.map((m) => <p key={m.id} className={m.who}><b>{m.who === 'you' ? 'You' : 'M.I.N.D'}</b> {m.text}</p>) : <p className="small">Nothing said yet.</p>}
        </div>
      )
    }
    if (id === 'notes') return <div className="card"><div className="card-head"><span>Notes</span></div><p className="small">Click to open your notes</p></div>
    if (id === 'windows') return <div className="card"><div className="card-head"><span>Windows</span></div><p className="small">{windows.length} open</p></div>
    return <div className="card"><div className="card-head"><span>M.I.N.D</span></div><p className="small">{online ? 'Online' : 'Not running'}</p></div>
  }

  return (
    <div className={`hud ${look.motion ? '' : 'no-motion'} ${shown.length ? 'window-open' : ''} ${look.show_grid ? '' : 'no-grid'}`} style={{ '--grid': `${grid}px` }}>
      <div className="grid-glow" aria-hidden="true" />
      <div className="snap-ghost" aria-hidden="true" />
      <div className="dock-rail left" aria-hidden="true" /><div className="dock-rail right" aria-hidden="true" />
      <div className="dock-rail top" aria-hidden="true" /><div className="dock-rail bottom" aria-hidden="true" />
      <Vortex />

      {showWidget('brand', (
        <div className="brand">
          <h1>M.I.N.D</h1>
          <div className="link">
            <span className={`dot ${!online ? 'off' : mind.muted ? 'muted' : ''}`} />
            {!online ? 'Not running' : mind.muted ? 'Offline' : 'Online'}
          </div>
        </div>
      ), { bare: true, noVortex: true, onDouble: desktop ? () => desktop.minimize() : undefined })}

      {showWidget('clock', <WorldClock h24={look.clock_24} seconds={look.clock_seconds} onFlip={flipLocal} />, { bare: true, menu: [
        { icon: 'hours', name: look.clock_24 ? 'Show it as 12 hours' : 'Show it as 24 hours', run: flipLocal },
        { icon: 'seconds', name: look.clock_seconds ? 'Hide the seconds' : 'Show the seconds', run: () => post('/api/settings', { key: 'clock_seconds', value: !look.clock_seconds }) },
      ] })}
      {clocks.map((c) => showWidget(c.id, (
        <WorldClock city={c.city} tz={c.tz} h24={c.h24} seconds={look.clock_seconds} onFlip={() => flipClock(c.id)} />
      ), { bare: true, scaleFrom: 0.145 * innerWidth, menu: [
        { icon: 'hours', name: c.h24 ? 'Show it as 12 hours' : 'Show it as 24 hours', run: () => flipClock(c.id) },
      ] }))}

      {showWidget('weather', <WeatherCard weather={weatherNow} />)}
      {showWidget('internet', <InternetCard info={info} online={online} />)}
      {showWidget('laptop', <LaptopCard info={info} />)}
      {showWidget('limits', <LimitsCard info={info} />)}

      {show && <Widget key="show" {...here('show', { onVortex: () => post('/api/showcase/close'), onDouble: () => post('/api/showcase/close'), noDock: true })}>
        <Showcase show={show} />
      </Widget>}

      {desktop && shown.map((one) => (
        <Widget key={one.handle} {...here(screenId(one), {
          onVortex: () => sendBack(one.handle), onDouble: () => setWide(wide === one.handle ? 0 : one.handle), noDock: true, dropToStrip: true, onResizing: setResizing,
          place: wide === one.handle ? { x: 0.004, y: 0.005, w: 0.992, h: 0.99 } : screenPlace(one),
        })}>
          <div className="screen-view">
            <div className="screen-head"><span>{one.title}</span></div>
            <ScreenBody chosen={one} paused={deckOpen || resizing} layoutKey={layoutKey} onGone={sendBack}
              onTooSmall={(addW, addH) => {
                const now = screenPlace(one)
                commit(screenId(one), { ...now, w: now.w + (addW + 24) / innerWidth, h: now.h + (addH + 44) / innerHeight })
              }} />
          </div>
        </Widget>
      ))}
      {desktop && showWidget('windows', <WindowStrip windows={windows} shown={shown} onChoose={choose} />, { menu: null })}

      {showWidget('chat', (
        <section className="panel">
          <div className="panel-head">
            <span>Conversation</span>
            <VoiceVolume value={look.voice_volume} />
          </div>
          <ChatLog messages={mind.messages} />
          <CommandBar disabled={!online} onSend={(text) => post('/api/command', { text })} />
        </section>
      ))}

      {showWidget('notes', <Notes version={mind.notes_v} disabled={!online} />)}

      {showWidget('core', (
        <div className="core-box">
          <div className="core-wrap">
            {!big && look.aura && status !== 'muted' && <CoreAura status={status} />}
            <Orb
              status={status}
              // (owner's choice, 2026-11-14) 1 tap = Control Center, 2 = offline/online, 3 = Jarvis mode / stop talking
              onTap={() => setDeckOpen((open) => !open)}
              onDoubleTap={() => online && post('/api/mute')}
              onTripleTap={() => {
                if (!online) return
                // While it's talking or thinking, three taps stop that. Otherwise: Jarvis mode on, or back to the normal HUD.
                if (status === 'speaking' || status === 'thinking') { post('/api/orb'); return }
                if (status === 'muted') return
                post('/api/jarvis', { on: !desktop }).then((r) => r.json()).then((r) => { if (r.message) setTapNote(r.message) }).catch(() => {})
              }}
              onHoldOff={online ? () => post('/api/power_off') : null}
            />
          </div>
          {label && <p className={`status-label ${status}`}>{label}</p>}
        </div>
      ), { bare: true, noVortex: true, menu: null })}

      {docked.map((id) => {
        const clock = clocks.find((c) => c.id === id)
        return <DockIcon key={id} id={id} place={layout.widgets[id]} icon={iconOf(id, clock)} peek={peekOf(id, clock)}
          z={900} grid={grid} onOpen={openDocked} onMove={moveDocked} onHover={shown.length ? followMove : undefined} />
      })}

      <QuickBar look={look} muted={mind.muted} online={online} onSettings={() => setDeckOpen(true)} />
      {deckOpen && <Controls layout={layout} onLayout={changeLayout} onClose={() => setDeckOpen(false)} desktop={desktop} />}
      <button className="gd-btn" aria-label="Mind Guide (F1)" title="How to use Mind (F1)"
        onClick={() => setGuide((g) => (g ? null : { tab: 'controls', find: '' }))}>?</button>
      {guide && <Guide start={guide.tab} find={guide.find} onClose={() => setGuide(null)} onTour={() => { setGuide(null); setTour(true) }} />}
      {tour && <Tour onClose={() => setTour(false)} />}
      <Setup />
    </div>
  )
}
