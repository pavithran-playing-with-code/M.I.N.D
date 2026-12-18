// How loud Mind's own voice is (only Mind: music and other apps keep their volume).
// A small slider in the Conversation head; the same setting as Control Center > Voice and brain.
import { useEffect, useRef, useState } from 'react'
import Icon from './Icon.jsx'

const save = (value) => fetch('/api/settings', {
  method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ key: 'voice_volume', value }),
}).catch(() => {})

export default function VoiceVolume({ value }) {
  const [level, setLevel] = useState(Number(value ?? 100))
  const before = useRef(100)   // what it was before the speaker button muted it
  const timer = useRef(null)
  const touched = useRef(0)

  // The setting changed somewhere else (voice, phone, Control Center): follow it, but not mid-drag
  useEffect(() => {
    if (Date.now() - touched.current > 1500) setLevel(Number(value ?? 100))
  }, [value])

  function change(next) {
    touched.current = Date.now()
    setLevel(next)
    clearTimeout(timer.current)
    timer.current = setTimeout(() => save(next), 120)  // (not one request per pixel of the drag)
  }

  // (the head is also the handle that drags the card: touching the slider must not start a drag)
  const stay = (e) => e.stopPropagation()
  return (
    <span className="vv" onPointerDown={stay} onMouseDown={stay} onDoubleClick={stay} title="">
      <button aria-label={level ? "Mute Mind's voice" : "Unmute Mind's voice"}
        onClick={() => { if (level) { before.current = level; change(0) } else change(before.current || 100) }}>
        <Icon name={level ? 'volume' : 'mute'} size={14} />
      </button>
      <input type="range" min="0" max="100" step="5" value={level} aria-label="Mind's voice volume"
        onChange={(e) => change(Number(e.target.value))} />
      <b>{level}</b>
    </span>
  )
}
