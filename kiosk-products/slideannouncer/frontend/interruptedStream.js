// A stream or cast someone interrupted with the remote (docs/AIRSHOW.md,
// "Interrupting with the remote"). Interrupting restarts the browser, so asking
// once at load is enough to know; the Menu asks again whenever it opens.
import { ref } from 'vue'
import { api } from './api.js'

export const streamInterrupted = ref(false)

export async function loadInterrupted() {
  try {
    streamInterrupted.value = (await api.airshowStatus()).interrupted === true
  } catch {
    // Keep the last answer; asked again when the Menu opens.
  }
}

export async function returnToStream() {
  await api.airshowResume()
  streamInterrupted.value = false
}

// The stream comes back by itself after 5 minutes without a key press; tell the
// device about presses, at most every REPORT_MS.
const REPORT_MS = 10 * 1000
let lastReport = -Infinity
export async function noteKeyForStream() {
  if (!streamInterrupted.value || performance.now() - lastReport < REPORT_MS) return
  lastReport = performance.now()
  try {
    streamInterrupted.value = (await api.airshowActivity()).interrupted
  } catch {
    lastReport = -Infinity // try again on the next press
  }
}
