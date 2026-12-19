// The quick strip: how the HUD looks and sounds, without opening the Control Center.
// A small pill at the top middle; click it and it opens into rows (colour, text, clock, orbits, animations, grid,
// the floating reactor's size, Mind's voice, the mic). Everything here is the SAME setting as the Control Center
// (POST /api/settings), so a change by voice or from the phone shows here too.
// Its own class prefix is qc- (the HUD's other styles must never reach it).
import { useEffect, useRef, useState } from 'react'
import Icon from './Icon.jsx'
import { post } from '../mind.js'

const COLOURS = { cyan: '#3ee0ff', gold: '#ffc65c', green: '#3dff9a', violet: '#b58cff', white: '#dcecf5' }
const SIZES = ['small', 'normal', 'large']

const save = (key, value) => post('/api/settings', { key, value })

// One row: its name on the left, its control on the right
function Row({ icon, name, children }) {
  return (
    <div className="qc-row">
      <span className="qc-name"><Icon name={icon} size={14} />{name}</span>
      <span className="qc-ctl">{children}</span>
    </div>
  )
}

function Switch({ on, onFlip, label }) {
  return <button className={`qc-switch ${on ? 'on' : ''}`} aria-label={label} aria-pressed={on} onClick={onFlip}><i /></button>
}

export default function QuickBar({ look, muted, online, onSettings }) {
  const [open, setOpen] = useState(false)
  const box = useRef(null)
  const [voice, setVoice] = useState(Number(look.voice_volume ?? 100))
  const touched = useRef(0)
  const waiting = useRef(null)

  // the setting changed somewhere else (voice, phone, Control Center): follow it, but not while you drag the slider
  useEffect(() => {
    if (Date.now() - touched.current > 1500) setVoice(Number(look.voice_volume ?? 100))
  }, [look.voice_volume])

  // click anywhere else, or Esc, closes it
  useEffect(() => {
    if (!open) return undefined
    const away = (e) => { if (!box.current?.contains(e.target)) setOpen(false) }
    const key = (e) => { if (e.key === 'Escape') setOpen(false) }
    addEventListener('pointerdown', away)
    addEventListener('keydown', key)
    return () => { removeEventListener('pointerdown', away); removeEventListener('keydown', key) }
  }, [open])

  function changeVoice(next) {
    touched.current = Date.now()
    setVoice(next)
    clearTimeout(waiting.current)
    waiting.current = setTimeout(() => save('voice_volume', next), 120)  // (not one request per pixel of the drag)
  }

  const size = Number(look.reactor_size ?? 100)
  const step = (by) => save('reactor_size', Math.max(50, Math.min(200, size + by)))
  const textAt = SIZES.indexOf(look.text_size || 'normal')

  return (
    <div className={`qc ${open ? 'open' : ''}`} ref={box}>
      <button className="qc-tab" aria-label="Quick look and sound settings" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <Icon name="palette" size={14} />
        <span>Look</span>
        {Object.keys(COLOURS).map((name) => (
          <i key={name} className={`qc-seed ${look.theme === name ? 'now' : ''}`} style={{ background: COLOURS[name] }} />
        ))}
      </button>

      {open && (
        <div className="qc-pop">
          <Row icon="palette" name="Colour">
            {Object.keys(COLOURS).map((name) => (
              <button key={name} className={`qc-dot ${look.theme === name ? 'now' : ''}`} style={{ background: COLOURS[name] }}
                aria-label={name} onClick={() => save('theme', name)} />
            ))}
          </Row>

          <Row icon="text" name="Text size">
            <button className="qc-step" aria-label="Smaller text" disabled={textAt <= 0}
              onClick={() => save('text_size', SIZES[textAt - 1])}>A</button>
            <b className="qc-value">{look.text_size || 'normal'}</b>
            <button className="qc-step big" aria-label="Bigger text" disabled={textAt >= SIZES.length - 1}
              onClick={() => save('text_size', SIZES[textAt + 1])}>A</button>
          </Row>

          <Row icon="hours" name="Clock">
            <button className={`qc-pill ${!look.clock_24 ? 'now' : ''}`} onClick={() => save('clock_24', false)}>12 h</button>
            <button className={`qc-pill ${look.clock_24 ? 'now' : ''}`} onClick={() => save('clock_24', true)}>24 h</button>
            <button className={`qc-pill ${look.clock_seconds ? 'now' : ''}`} onClick={() => save('clock_seconds', !look.clock_seconds)}>seconds</button>
          </Row>

          <Row icon="orbit" name="Orbits round the core">
            <Switch on={!!look.aura} label="Orbits" onFlip={() => save('aura', !look.aura)} />
          </Row>
          <Row icon="sparkles" name="Animations">
            <Switch on={!!look.motion} label="Animations" onFlip={() => save('motion', !look.motion)} />
          </Row>
          <Row icon="gridlines" name="Grid lines">
            <Switch on={!!look.show_grid} label="Grid lines" onFlip={() => save('show_grid', !look.show_grid)} />
          </Row>

          <Row icon="reactor" name="Floating circle">
            <button className="qc-step" aria-label="Smaller circle" onClick={() => step(-10)}>−</button>
            <b className="qc-value">{size}%</b>
            <button className="qc-step" aria-label="Bigger circle" onClick={() => step(10)}>+</button>
          </Row>

          <Row icon="voice" name="Mind's voice">
            <button className="qc-step" aria-label={voice ? "Mute Mind's voice" : "Unmute Mind's voice"}
              onClick={() => changeVoice(voice ? 0 : 100)}><Icon name={voice ? 'volume' : 'mute'} size={13} /></button>
            <input type="range" min="0" max="100" step="5" value={voice} aria-label="Mind's voice volume"
              onChange={(e) => changeVoice(Number(e.target.value))} />
            <b className="qc-value">{voice}</b>
          </Row>

          <Row icon="mic" name="My microphone">
            <Switch on={online && !muted} label="Microphone" onFlip={() => online && post('/api/mute')} />
          </Row>

          <button className="qc-more" onClick={() => { setOpen(false); onSettings() }}>All settings…</button>
        </div>
      )}
    </div>
  )
}
