// One explanation for every lock mark (a lock or a greyed setting), on any page that shows setting
// rows: what the setting needs first, Alpha Longitudinal or the Tesla CAN add-on cable. It sits in the top layer, like
// the dropdown menus, so page animations cannot move it.
import { navigate, route } from "./router.js"

const KINDS = {
  alpha: {
    title: "Alpha Long Required",
    text: page => "Alpha Longitudinal is off, so StarPilot is not controlling speed and " + (page ? "settings with a lock have" : "this has") +
      " no effect. Turn it on in Vehicle Settings to use " + (page ? "them" : "it") + ".",
    go: "Go to Alpha Longitudinal", target: "AlphaLongitudinalEnabled", advanced: true,
  },
  cable: {
    title: "CAN Cable Required",
    text: page => "The Tesla CAN add-on cable was not detected when the car last started, so " + (page ? "settings with a lock have" : "this has") +
      " no effect. The Vehicle page says what the cable does and how to fit it.",
    go: "Go to the cable", target: "heading:tesla_cable", advanced: false,
  },
}
let open = null

export function closeAlphaWhy(restoreFocus = true) {
  if (!open) return
  const { box, anchor, listeners } = open
  open = null
  for (const [target, type, fn, capture] of listeners) target.removeEventListener(type, fn, capture)
  box.hidePopover?.()
  box.remove()
  if (restoreFocus && anchor?.isConnected) anchor.focus({ preventScroll: true })
}

function button(text, tonal, onClick) {
  const element = document.createElement("button")
  element.type = "button"
  element.className = tonal ? "gx-btn gx-btn--tonal" : "gx-btn"
  element.textContent = text
  element.addEventListener("click", onClick)
  return element
}

export function showAlphaWhy(anchor, page = false, kind = "alpha") {
  const about = KINDS[kind] || KINDS.alpha
  closeAlphaWhy(false)
  const box = document.createElement("div")
  box.className = "gx-alpha-why"
  box.setAttribute("popover", "manual")
  box.setAttribute("role", "dialog")
  box.setAttribute("aria-modal", "false")
  box.setAttribute("aria-labelledby", "gx-alpha-why-title")
  box.setAttribute("aria-describedby", "gx-alpha-why-text")
  box.tabIndex = -1
  const title = document.createElement("strong")
  title.id = "gx-alpha-why-title"
  title.className = "gx-alpha-why__title"
  title.innerHTML = '<i class="bi bi-lock-fill" aria-hidden="true"></i>'
  title.append(about.title)
  const text = document.createElement("p")
  text.id = "gx-alpha-why-text"
  text.textContent = about.text(page)
  // In Simple, the switch is hidden: say that the button shows Advanced settings.
  if (about.advanced) import("./settings.js").then(settings => {
    if (!settings.advancedSettingsShown() && text.isConnected) text.textContent += " This will switch Galaxy to Advanced view."
  })
  const error = document.createElement("p")
  error.className = "gx-alpha-why__error"
  error.setAttribute("role", "alert")
  error.hidden = true
  const actions = document.createElement("div")
  actions.className = "gx-alpha-why__actions"
  const close = button("Close", true, () => closeAlphaWhy())
  const go = button(about.go, false, async () => {
    go.disabled = true
    if (about.advanced && !await (await import("./settings.js")).showAdvancedSettings()) {
      go.disabled = false
      error.textContent = "Could not switch Galaxy to Advanced, which shows this setting. Try again."
      error.hidden = false
      return
    }
    closeAlphaWhy(false)
    goTo(about.target)
  })
  actions.append(close, go)
  box.append(title, text, error, actions)
  document.body.append(box)

  const rect = anchor.getBoundingClientRect()
  const width = Math.min(340, window.innerWidth - 16)
  const left = Math.max(8, Math.min(page ? rect.right - width : rect.left, window.innerWidth - width - 8))
  const below = rect.bottom + 8
  box.style.width = width + "px"
  box.style.left = left + "px"
  if (below + 190 > window.innerHeight) box.style.bottom = (window.innerHeight - rect.top + 8) + "px"
  else box.style.top = below + "px"

  const outside = event => { if (!box.contains(event.target) && !anchor.contains(event.target)) closeAlphaWhy(false) }
  const dismiss = () => closeAlphaWhy(false)
  const keys = event => {
    if (event.key === "Escape") { event.stopPropagation(); event.preventDefault(); closeAlphaWhy() }
    else if (event.key === "Tab" && box.contains(document.activeElement)) {
      // Keep Tab inside the box while it is open.
      const first = close, last = go.disabled ? close : go
      if (event.shiftKey && (document.activeElement === first || document.activeElement === box)) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus() }
    }
  }
  const listeners = [[document, "pointerdown", outside, true], [window, "scroll", dismiss, true], [window, "resize", dismiss, false],
                     [document, "keydown", keys, true], [window, "hashchange", dismiss, false], [window, "popstate", dismiss, false]]
  for (const [target, type, fn, capture] of listeners) target.addEventListener(type, fn, capture)
  open = { box, anchor, listeners }
  box.showPopover?.()
  box.focus({ preventScroll: true })
}

// Open Vehicle Settings and bring the setting or card into view, focused and briefly highlighted. Switching to
// Advanced and opening the page both rebuild it, so the row can be replaced (or the page scrolled) after it was
// first reached: keep checking until it has stayed in view for a moment.
function goTo(target) {
  if (route.path !== "/settings/vehicle") navigate("/settings/vehicle")
  const started = performance.now()
  let landed = null, steady = 0, asked = 0
  // A page sliding out is inert (and has the leave class) until it is removed: skip its copy of the row.
  const leaving = ".gx-route-leave-active, .gx-panel-leave-active, .gx-route-enter-active, .gx-panel-enter-active"
  const shown = el => el.offsetParent !== null && el.getClientRects().length > 0 && !el.closest("[inert]") && !el.closest(leaving)
  const inView = el => { const r = el.getBoundingClientRect(); return r.bottom > 0 && r.top < window.innerHeight }
  const land = row => {
    row.scrollIntoView({ block: "center" })
    row.classList.remove("gx-row--found")
    void row.offsetWidth
    row.classList.add("gx-row--found")
    setTimeout(() => row.classList.remove("gx-row--found"), 2500)
    const control = row.querySelector("button:not(.gx-alpha-cover):not([disabled]), select:not([disabled]), input:not([disabled])")
    if (!control && !row.hasAttribute("tabindex")) row.setAttribute("tabindex", "-1")
    ;(control || row).focus({ preventScroll: true })
    landed = row
  }
  const check = () => {
    const row = [...document.querySelectorAll(`[data-setting="${target}"]`)].find(shown)
    // Already at Vehicle Settings with another tab showing: ask the page for its Vehicle tab.
    if (!row && route.path === "/settings/vehicle" && performance.now() - asked > 600) {
      asked = performance.now()
      import("./settings.js").then(settings => settings.showSettingsSection("vehicle"))
    }
    if (row && row === landed && inView(row)) { if (!document.querySelector(leaving)) steady++ }
    else if (row) { land(row); steady = 0 }
    if (steady < 4 && performance.now() - started < 6000) setTimeout(check, 150)
  }
  setTimeout(check, 50)
}
