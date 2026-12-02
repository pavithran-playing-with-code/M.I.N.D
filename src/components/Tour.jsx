// The Mind Tour: a step-by-step walk through the HUD for someone new. Each step dims the screen, lights up
// ONE thing and says in a line or two what it is and what to do with it. Next / Back / Skip, arrow keys, Esc.
// Opens by itself on the first start after setup, from the guide ("Take the tour"), or "Mind, give me a tour".
import { useEffect, useLayoutEffect, useState } from 'react'
import { post } from '../mind.js'

// `at` = what to light up (one or more things on the HUD; none = the card sits in the middle)
const STEPS = [
  { title: "Hi, I'm Mind 👋",
    lines: ['Your own assistant: it listens, answers and does things on this computer.',
            'This tour takes about a minute. I’ll point at each thing.'] },
  { title: 'Just talk to me',
    lines: ['Say “Mind,” and then what you want, in your own words.',
            '“Mind, play some music” · “Mind, what’s the weather?” · “Mind, open the calculator”'] },
  { at: ['[data-widget="core"]'], title: 'This is my core',
    lines: ['It glows while I listen, think and speak.',
            'Tap it once for all my settings. Tap twice to switch my mic off or on. Hold it for 2 seconds to turn me off.'] },
  { at: ['[data-widget="chat"]'], title: 'Our conversation',
    lines: ['Everything you say and everything I answer shows up here.'] },
  { at: ['[data-widget="chat"] textarea', '[data-widget="chat"] form'], title: 'Or type instead',
    lines: ['Don’t feel like talking? Type here and press Enter.', 'Shift + Enter makes a new line.'] },
  { at: ['[data-widget="notes"]'], title: 'Your notes',
    lines: ['Type a note, or say “Mind, note that I have to pay rent”.',
            'Put a time in it (“call Mom at 6”) and I’ll remind you.'] },
  { at: ['[data-widget="weather"]', '[data-widget="internet"]', '[data-widget="laptop"]'],
    title: 'Live cards',
    lines: ['The weather, your internet and your laptop, always up to date.',
            'Drag any card to move it. Double-click its title to tuck it away at the edge.'] },
  { title: 'The little glowing circle',
    lines: ['When this screen is closed, a small glowing circle stays on your desktop. That’s me.',
            'Click it to type to me. Double-click it to bring this screen back. Drag it anywhere.'] },
  { at: ['.gd-btn'], title: 'Stuck? Ask for help',
    lines: ['This ? button (or F1, or “Mind, help”) opens the guide: every click, and everything you can ask.',
            'Say “Mind, give me a tour” to see this tour again.'] },
  { title: 'Your turn',
    lines: ['Try one now. Tap it, or say it with “Mind,” in front.'],
    tries: ["what's the weather?", 'play a song', 'remind me in 10 minutes to drink water', 'what can you do?'] },
]

const GAP = 14      // space between the lit-up thing and the card
const CARD = 380    // the card's width

function spotOf(step) {
  // The box around everything this step points at (null = nothing on screen to point at)
  let box = null
  for (const pick of step.at || []) {
    const thing = document.querySelector(pick)
    if (!thing) continue
    const r = thing.getBoundingClientRect()
    if (r.width < 4 || r.height < 4) continue
    box = box
      ? { left: Math.min(box.left, r.left), top: Math.min(box.top, r.top), right: Math.max(box.right, r.right), bottom: Math.max(box.bottom, r.bottom) }
      : { left: r.left, top: r.top, right: r.right, bottom: r.bottom }
    if (pick.includes('textarea') || pick.includes('form')) break  // (the first one found is enough)
  }
  if (!box) return null
  const pad = 8
  return { left: Math.max(4, box.left - pad), top: Math.max(4, box.top - pad),
           right: Math.min(innerWidth - 4, box.right + pad), bottom: Math.min(innerHeight - 4, box.bottom + pad) }
}

function cardPlace(spot, height) {
  // Beside the lit-up thing where there's the most room; in the middle when nothing is lit
  if (!spot) return { left: (innerWidth - CARD) / 2, top: Math.max(20, (innerHeight - height) / 2) }
  const room = { right: innerWidth - spot.right, left: spot.left, below: innerHeight - spot.bottom, above: spot.top }
  const keepIn = (v, most) => Math.max(12, Math.min(most, v))
  const midY = keepIn((spot.top + spot.bottom) / 2 - height / 2, innerHeight - height - 12)
  const midX = keepIn((spot.left + spot.right) / 2 - CARD / 2, innerWidth - CARD - 12)
  if (room.right >= CARD + GAP + 12) return { left: spot.right + GAP, top: midY }
  if (room.left >= CARD + GAP + 12) return { left: spot.left - GAP - CARD, top: midY }
  if (room.below >= height + GAP + 12) return { left: midX, top: spot.bottom + GAP }
  if (room.above >= height + GAP + 12) return { left: midX, top: spot.top - GAP - height }
  return { left: midX, top: keepIn(innerHeight - height - 20, innerHeight - height - 12) }  // (a huge thing: over its bottom)
}

export default function Tour({ onClose }) {
  const [n, setN] = useState(0)
  const [spot, setSpot] = useState(null)
  const [height, setHeight] = useState(240)
  const [tried, setTried] = useState('')
  const step = STEPS[n]
  const last = n === STEPS.length - 1

  // Where the lit-up thing is (looked at again a few times: cards may still be gliding into place)
  useLayoutEffect(() => {
    const look = () => setSpot(spotOf(STEPS[n]))
    look()
    const again = [setTimeout(look, 150), setTimeout(look, 500)]
    addEventListener('resize', look)
    return () => { again.forEach(clearTimeout); removeEventListener('resize', look) }
  }, [n])

  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); onClose() }
      if (e.key === 'ArrowRight' || e.key === 'Enter') { e.preventDefault(); if (n === STEPS.length - 1) onClose(); else setN(n + 1) }
      if (e.key === 'ArrowLeft' && n > 0) { e.preventDefault(); setN(n - 1) }
    }
    addEventListener('keydown', onKey, true)
    return () => removeEventListener('keydown', onKey, true)
  }, [n, onClose])

  const place = cardPlace(spot, height)
  const tryIt = (words) => { setTried(words); post('/api/command', { text: words }) }

  return (
    <div className="tr-layer" role="dialog" aria-label="Mind tour">
      {/* the dark sheet with a hole: everything dims except the thing this step is about */}
      {spot
        ? <div className="tr-spot" style={{ left: spot.left, top: spot.top, width: spot.right - spot.left, height: spot.bottom - spot.top }} />
        : <div className="tr-dim" />}
      <div className="tr-card" style={{ left: place.left, top: place.top, width: CARD }}
        ref={(card) => { if (card && Math.abs(card.offsetHeight - height) > 2) setHeight(card.offsetHeight) }}>
        <p className="tr-count">Step {n + 1} of {STEPS.length}</p>
        <h3 className="tr-title">{step.title}</h3>
        {step.lines.map((line) => <p className="tr-line" key={line}>{line}</p>)}
        {step.tries && (
          <div className="tr-tries">
            {step.tries.map((t) => <button key={t} className="tr-try" onClick={() => tryIt(t)}>“{t}”</button>)}
            {tried && <p className="tr-doing" role="status">Doing: “{tried}”</p>}
          </div>
        )}
        <div className="tr-bar"><span style={{ width: `${((n + 1) / STEPS.length) * 100}%` }} /></div>
        <div className="tr-buttons">
          {!last && <button className="tr-skip" onClick={onClose}>Skip tour</button>}
          <span className="tr-gap" />
          {n > 0 && <button className="tr-back" onClick={() => setN(n - 1)}>Back</button>}
          <button className="tr-next" autoFocus onClick={() => (last ? onClose() : setN(n + 1))}>{last ? 'Finish' : 'Next'}</button>
        </div>
      </div>
    </div>
  )
}
